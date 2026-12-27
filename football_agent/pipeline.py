"""The deterministic core: fit -> predict -> compare with odds -> settle.

The command line and the MCP server (server.py) both call these functions. Nothing
here places a live bet: picks go through review.py, where a person decides.
"""
from __future__ import annotations

from datetime import date
from functools import lru_cache

import pandas as pd

from . import config, data, ledger, markets, model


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
        open_divs = {r[0] for r in con.execute("SELECT DISTINCT div FROM bets WHERE status='open' AND book='live'")}
        n = 0
        for div in sorted(set(divs or []) | open_divs):
            season = config.season_code()
            results = data.load_season(div, season, refresh=True)
            n += ledger.settle_from_results(con, results)
        return n
