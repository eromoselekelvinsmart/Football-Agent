"""Walk-forward backtest: replay a past season week by week.

Before each week we fit the model only on matches already played, bet at the
pre-match odds, then settle with the real results and Pinnacle's closing odds.
No peeking at the future, which is the most common way backtests lie.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import config, data, ledger, lineups, markets, matchdata, model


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


def lineup_table(div: str, seasons: list[str], lineup_data: dict | None = None, stale_days: int = 0) -> pd.DataFrame:
    """One row per match: the team model's expected goals, and what the XIs would have changed.

    Uses the same model as the live scan, refitted weekly on the past. stale_days checks what
    happens when the players' records are that much out of date.
    """
    hist = data.load_history(div, [config.previous_season(config.previous_season(seasons[0])),
                                   config.previous_season(seasons[0]), *seasons])
    _, rows = lineups.replay(lineup_data or matchdata.load(div))
    sides = {(r.date, r.team): r for r in rows[rows["attack"].notna()].itertuples()}
    out = []
    games = hist[hist["season"].isin(seasons)]
    for week, played in games.groupby(games["date"].dt.to_period("W-MON")):
        past = hist[(hist["date"] < week.start_time) & (hist["date"] > week.start_time - pd.Timedelta(days=1100))]
        if len(past) < 100:
            continue
        ratings = model.fit(past, as_of=week.start_time)
        effects = lineups.player_effects(rows, week.start_time - pd.Timedelta(days=stale_days))
        for g in played.itertuples():
            h, a = sides.get((g.date, g.home)), sides.get((g.date, g.away))
            if h is None or a is None:
                continue
            h, a = ({"attack": s.attack, "missing": s.missing, "back_line": s.back_line, "change": s.change} for s in (h, a))
            lh, la = ratings.expected_goals(g.home, g.away)
            out.append({**g._asdict(), "lh": lh, "la": la, "rho": ratings.rho,
                        **{f"h_{k}": v for k, v in lineups.shift_parts(h, a, effects).items()},
                        **{f"a_{k}": v for k, v in lineups.shift_parts(a, h, effects).items()}})
    return pd.DataFrame(out)


def run_lineups(div: str, season: str, verbose: bool = True) -> dict:
    """Does knowing the XIs make the predictions better? Log loss with and without, lower is better."""
    t = lineup_table(div, [season])
    if t.empty:
        raise ValueError(f"No matches with lineups for {div} {season}.")
    up_h, up_a = (np.exp(t[[c for c in t.columns if c.startswith(s) and c[2:] in PARTS]].sum(axis=1)) for s in ("h_", "a_"))
    ll = {"team only": [], "with lineups": [], "closing odds": []}
    for g, uh, ua in zip(t.itertuples(), up_h, up_a):
        for name, x, y in (("team only", 1, 1), ("with lineups", uh, ua)):
            ll[name].append(model.log_loss(model.outcome_probs(g.lh * x, g.la * y, g.rho), g.hg, g.ag))
        fair = markets.fair_probs([g.close_h, g.close_d, g.close_a])
        ll["closing odds"].append(-np.log(fair[0 if g.hg > g.ag else 1 if g.hg == g.ag else 2]) if fair else np.nan)
    gain = np.array(ll["with lineups"]) - np.array(ll["team only"])
    out = {"league": div, "season": season, "matches": len(t),
           "log_loss": {k: round(float(np.nanmean(v)), 4) for k, v in ll.items()},
           "gain_from_lineups": round(float(gain.mean()), 4),
           "give_or_take": round(float(2 * gain.std() / len(gain) ** 0.5), 4)}
    if verbose:
        print(f"{div} {season}, {len(t)} matches. 1X2 log loss (lower is better): {out['log_loss']}\n"
              f"Lineups changed it by {out['gain_from_lineups']:+.4f}, give or take {out['give_or_take']:.4f}. "
              "Below zero means lineups helped.")
    return out


PARTS = ("attack", "with_without", "missing", "opp_solidity", "opp_back_line")
