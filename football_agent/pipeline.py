"""The deterministic core: fit -> predict -> compare with odds -> settle.

The command line and the MCP server (server.py) both call these functions. Nothing
here places a live bet: picks go through review.py, where a person decides.
"""
from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache

import pandas as pd

from . import config, data, ledger, markets, model, polymarket


def ratings_for(div: str, as_of: str | None = None) -> model.TeamRatings:
    # Keyed by day, so a server that runs for weeks still picks up new results.
    return _ratings(div, as_of, date.today())


@lru_cache(maxsize=16)
def _ratings(div: str, as_of: str | None, today: date) -> model.TeamRatings:
    hist = data.load_history(div, data.recent_seasons(3))
    return model.fit(hist, as_of=pd.Timestamp(as_of) if as_of else None)


def scan(divs: list[str], bankroll: float | None = None) -> pd.DataFrame:
    """Predictions and EV for every selection in upcoming fixtures."""
    fixtures = data.load_fixtures(divs)
    if bankroll is None:
        with ledger.connect() as con:
            bankroll = ledger.bankroll(con)
    rows = []
    for _, fx in fixtures.iterrows():
        r = ratings_for(fx["div"])
        pred = r.predict(fx["home"], fx["away"])
        for c in markets.evaluate(fx, pred, bankroll):
            rows.append({"date": fx["date"].date(), "time": fx.get("time"), "div": fx["div"], "home": fx["home"],
                         "away": fx["away"], "xg_home": pred["xg_home"],
                         "xg_away": pred["xg_away"], **c})
    return pd.DataFrame(rows)


def settle(divs: list[str] | None = None) -> int:
    """Settle open live bets from the latest results."""
    with ledger.connect() as con:
        n = 0
        if config.ODDS_SOURCE == "polymarket":
            for div, wanted in _open_matches(con).items():
                if div in polymarket.SERIES:
                    n += ledger.settle_from_results(con, polymarket.results(div, wanted))
        # Anything the live source couldn't settle is looked up in the results files.
        for div in sorted(set(divs or []) | set(_open_matches(con))):
            n += ledger.settle_from_results(con, data.load_season(div, config.season_code(), refresh=True))
        return n


def _open_matches(con) -> dict[str, set[tuple[str, str, str]]]:
    """League -> the (date, home, away) of played matches we still have open bets on."""
    out: dict[str, set] = {}
    for r in con.execute("SELECT DISTINCT div, match_date, home, away FROM bets WHERE status='open' AND book='live'"
                         " AND match_date <= ?", (str(date.today() + timedelta(days=1)),)):
        out.setdefault(r["div"], set()).add((r["match_date"], r["home"], r["away"]))
    return out
