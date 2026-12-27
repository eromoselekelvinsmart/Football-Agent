"""Turn probabilities and bookmaker odds into value bets.

Key ideas (the "trading" part):
  * implied probability = 1 / decimal odds. The bookmaker's implied
    probabilities add up to more than 100%: the extra is their margin.
  * fair probability = implied probabilities scaled so they add up to 100%.
  * expected value (EV) of a 1-unit bet = our_prob * odds - 1.
  * Kelly stake = the bankroll fraction that maximises long-run growth if our
    probabilities are right. They never are exactly, so we bet a quarter of it.
  * closing line value (CLV): did the odds shorten after we bet? Beating the
    closing line is the best early sign that an edge is real.
"""
from __future__ import annotations

import math

import pandas as pd

from . import config

MARKETS = {
    "1X2": [("H", "p_home", "odds_h", "close_h"),
            ("D", "p_draw", "odds_d", "close_d"),
            ("A", "p_away", "odds_a", "close_a")],
    "OU2.5": [("Over", "p_over", "odds_over", "close_over"),
              ("Under", "p_under", "odds_under", "close_under")],
}


def fair_probs(odds: list[float]) -> list[float] | None:
    if any(o is None or not math.isfinite(o) or o <= 1 for o in odds):
        return None
    inv = [1 / o for o in odds]
    total = sum(inv)
    return [x / total for x in inv]


def kelly_fraction(p: float, odds: float) -> float:
    b = odds - 1
    return max(0.0, (p * b - (1 - p)) / b)


def stake_for(p: float, odds: float, bankroll: float) -> float:
    f = min(kelly_fraction(p, odds) * config.KELLY_FRACTION, config.MAX_STAKE_PCT)
    return math.floor(bankroll * f * 100) / 100  # round down to the cent


def evaluate(match: pd.Series | dict, pred: dict, bankroll: float,
             market_weight: float = config.MARKET_WEIGHT,
             min_edge: float = config.MIN_EDGE) -> list[dict]:
    """Every selection for one match, with model/market/blended probability and EV.

    `value=True` marks the ones that pass the betting rules.
    """
    out = []
    for market, sels in MARKETS.items():
        odds = [_num(match.get(col)) for _, _, col, _ in sels]
        # Live odds include a fee, so they come with a middle price that is a cleaner guess at the truth.
        mids = [_num(match.get(col.replace("odds_", "mid_"))) for _, _, col, _ in sels]
        fair = fair_probs(odds) and (fair_probs(mids) or fair_probs(odds))
        if fair is None:
            continue
        for (sel, pkey, ocol, ccol), o, f in zip(sels, odds, fair):
            p_model = pred[pkey]
            p = (1 - market_weight) * p_model + market_weight * f
            ev = p * o - 1
            value = ev >= min_edge and o <= config.MAX_ODDS
            out.append({
                "market": market, "selection": sel, "odds": o,
                "p_model": round(p_model, 4), "p_market": round(f, 4), "p": round(p, 4),
                "ev": round(ev, 4), "value": value,
                "stake": stake_for(p, o, bankroll) if value else 0.0,
                "closing_odds": _num(match.get(ccol)),
            })
    return out


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def settle(market: str, selection: str, hg: int, ag: int) -> bool:
    if market == "1X2":
        res = "H" if hg > ag else "D" if hg == ag else "A"
        return selection == res
    if market == "OU2.5":
        return (hg + ag > 2.5) == (selection == "Over")
    raise ValueError(market)
