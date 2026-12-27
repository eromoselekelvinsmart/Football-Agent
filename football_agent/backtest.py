"""Walk-forward backtest: replay a past season week by week.

Before each week we fit the model only on matches already played, bet at the
pre-match odds, then settle with the real results and Pinnacle's closing odds.
No peeking at the future, which is the most common way backtests lie.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config, data, ledger, markets, model


def run(div: str, season: str, market_weight: float = config.MARKET_WEIGHT,
        min_edge: float = config.MIN_EDGE, warmup_matches: int = 30,
        con=None, verbose: bool = True) -> dict:
    book = f"backtest:{div}:{season}:w{market_weight:g}:e{min_edge:g}"
    own_con = con is None
    con = con or ledger.connect()
    con.execute("DELETE FROM bets WHERE book=?", (book,))
    con.commit()

    seasons = [config.previous_season(config.previous_season(season)), config.previous_season(season), season]
    hist = data.load_history(div, seasons)
    target = hist[hist["season"] == season]
    weeks = target["date"].dt.to_period("W-MON").drop_duplicates().sort_values()

    ll = {"model": [], "market": [], "blend": []}
    for wk in weeks:
        start = wk.start_time
        games = target[target["date"].dt.to_period("W-MON") == wk]
        if (target["date"] < start).sum() < warmup_matches and len(hist[hist["date"] < start]) < 200:
            continue
        ratings = model.fit(hist, as_of=start)
        br = ledger.bankroll(con, book)
        for _, g in games.iterrows():
            pred = ratings.predict(g["home"], g["away"])
            _score_calibration(ll, pred, g, market_weight)
            for c in markets.evaluate(g, pred, br, market_weight, min_edge):
                if not c["value"]:
                    continue
                stake = markets.stake_for(c["p"], c["odds"], ledger.bankroll(con, book))
                if stake <= 0:
                    continue
                ledger.place(con, book=book, match_date=g["date"], div=div, home=g["home"],
                             away=g["away"], market=c["market"], selection=c["selection"],
                             odds=c["odds"], stake=stake, p_model=c["p_model"],
                             p_market=c["p_market"], p=c["p"], ev=c["ev"],
                             closing_odds=c["closing_odds"], placed_at=str(start.date()))
        ledger.settle_from_results(con, games, book)

    s = ledger.summary(con, book)
    s["log_loss"] = {k: round(float(np.mean(v)), 4) for k, v in ll.items() if v}
    s["matches_predicted"] = len(ll["model"])
    if own_con:
        con.close()
    if verbose:
        print(format_summary(s))
    return s


def _score_calibration(ll: dict, pred: dict, g: pd.Series, w: float) -> None:
    fair = markets.fair_probs([g["odds_h"], g["odds_d"], g["odds_a"]])
    if fair is None:
        return
    res = 0 if g["hg"] > g["ag"] else 1 if g["hg"] == g["ag"] else 2
    pm = [pred["p_home"], pred["p_draw"], pred["p_away"]]
    pb = [(1 - w) * a + w * b for a, b in zip(pm, fair)]
    ll["model"].append(-np.log(pm[res]))
    ll["market"].append(-np.log(fair[res]))
    ll["blend"].append(-np.log(pb[res]))


def format_summary(s: dict) -> str:
    lines = [f"== {s['book']} ==",
             f"bets: {s['bets_settled']} settled, hit rate {s['hit_rate']}, avg odds {s['avg_odds']}",
             f"staked {s['staked']}  P&L {s['pnl']:+}  ROI {s['roi']:+.1%}" if s["roi"] is not None else "no bets",
             f"bankroll {s['starting_bankroll']} -> {s['bankroll']}",
             f"avg CLV {s['avg_clv']}  beat closing line {s['beat_close_rate']}"]
    if "log_loss" in s:
        lines.append(f"1X2 log loss (lower is better): {s['log_loss']}")
    return "\n".join(lines)
