"""Live odds, scores and results from Polymarket's public API (no account, no key).

Polymarket is an open betting market. There is no bookmaker: people trade shares
that pay 1 if something happens, so a price of 0.40 means "about a 40% chance".
We only read prices. Nothing here can place a real bet.

    a match    = one event with three markets: home win, draw, away win
    its totals = a second event whose address ends in "-more-markets"

What we "bet" at is what a buyer would really pay: the lowest price someone is
selling at, plus Polymarket's fee, turned into decimal odds.
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from . import teams, web

EVENTS = "https://gamma-api.polymarket.com/events/keyset"
PRICES = "https://data-api.polymarket.com/v2/prices-history"
# Our league codes -> Polymarket's, from https://gamma-api.polymarket.com/sports
SERIES = {"E0": 10188, "SP1": 10193, "I1": 10203, "D1": 10194, "F1": 10195}
UK = ZoneInfo("Europe/London")  # the rest of the project keeps dates and times in UK time
MAX_SPREAD = 0.05  # a wider gap between buyers and sellers means nobody is really trading
DAYS_AHEAD = 10
PERIODS = {"NS": "not started", "1H": "first half", "HT": "half time", "2H": "second half",
           "FT": "finished", "VFT": "finished"}


def _utc(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _events(div: str, start: datetime, end: datetime, max_age: float) -> list[dict]:
    if div not in SERIES:
        raise ValueError(f"No live odds set up for league {div}. Known: {', '.join(SERIES)}.")
    params = {"series_id": SERIES[div], "closed": "any", "limit": 100,
              "start_time_min": _utc(start), "start_time_max": _utc(end)}
    out: list[dict] = []
    while True:
        page = web.get_json(EVENTS, params, max_age=max_age)
        out += page["events"]
        if not page.get("next_cursor"):
            return out
        params["after_cursor"] = page["next_cursor"]


def _matches(div: str, start: datetime, end: datetime, max_age: float) -> list[dict]:
    """One entry per match, with its main event and its over/under 2.5 market."""
    main, totals = [], {}
    for e in _events(div, start, end, max_age):
        kinds = {m.get("sportsMarketType") for m in e.get("markets", [])}
        if "moneyline" in kinds:
            main.append(e)
        if "totals" in kinds:
            for m in e["markets"]:
                if m.get("sportsMarketType") == "totals" and m.get("line") == 2.5:
                    totals[e.get("gameId")] = m
    out = []
    for e in main:
        side = {t.get("ordering"): t["name"] for t in e.get("teams") or []}
        if not {"home", "away"} <= set(side):
            print(f"note: skipping {e['title']}, no home and away team listed", file=sys.stderr)
            continue
        home, away = teams.standard_name(side["home"]), teams.standard_name(side["away"])
        if not home or not away:
            unknown = side["home"] if not home else side["away"]
            print(f"note: skipping {e['title']}, add \"{unknown}\" to teams.py", file=sys.stderr)
            continue
        by_team = {m.get("groupItemTitle"): m for m in e["markets"]}
        draw = next((m for title, m in by_team.items() if str(title).startswith("Draw")), None)
        kickoff = datetime.fromisoformat(e["startTime"].replace("Z", "+00:00"))
        out.append({"event": e, "home": home, "away": away, "kickoff": kickoff, "uk": kickoff.astimezone(UK),
                    "h": by_team.get(side["home"]), "d": draw, "a": by_team.get(side["away"]),
                    "ou": totals.get(e.get("gameId")) if e.get("gameId") else None})
    return sorted(out, key=lambda m: m["kickoff"])


def _quote(market: dict | None, no_side: bool = False) -> tuple[float, float]:
    """(decimal odds after the fee, odds at the middle price). NaN when nobody is really trading."""
    nothing = (math.nan, math.nan)
    if not market or market.get("closed") or not market.get("acceptingOrders"):
        return nothing
    bid, ask = market.get("bestBid"), market.get("bestAsk")
    if not bid or not ask or not 0 < bid < ask < 1 or ask - bid > MAX_SPREAD:
        return nothing
    if no_side:  # buying "No" at 0.45 is the same trade as selling "Yes" at 0.55
        bid, ask = 1 - ask, 1 - bid
    fee = 0.0
    if market.get("feesEnabled"):
        f = market.get("feeSchedule")
        if not f:
            return nothing  # there is a fee and we don't know it
        fee = f["rate"] * (ask * (1 - ask)) ** f["exponent"]
    return round(1 / (ask + fee), 3), 2 / (bid + ask)


def fixtures(divs: list[str], now: datetime | None = None, max_age: float = 60) -> pd.DataFrame:
    """Matches that haven't kicked off, in the same columns the CSV loader uses."""
    now = now or datetime.now(timezone.utc)
    # Whole minutes, so that repeated calls can share a cached answer.
    start = now.replace(second=0, microsecond=0)
    rows = []
    for div in divs:
        for m in _matches(div, start, start + timedelta(days=DAYS_AHEAD), max_age):
            if m["kickoff"] <= now or m["event"].get("live") or m["event"].get("ended"):
                continue  # in-play prices would look like fantastic value
            row = {"date": pd.Timestamp(m["uk"].date()), "time": m["uk"].strftime("%H:%M"), "div": div,
                   "home": m["home"], "away": m["away"]}
            for col, market, no_side in (("h", m["h"], False), ("d", m["d"], False), ("a", m["a"], False),
                                         ("over", m["ou"], False), ("under", m["ou"], True)):
                row[f"odds_{col}"], row[f"mid_{col}"] = _quote(market, no_side)
            rows.append(row)
    return pd.DataFrame(rows)


def scores(div: str, day: datetime | None = None) -> list[dict]:
    """Every match on one UK day, with the score. Can run a few minutes behind."""
    day = (day or datetime.now(UK)).astimezone(UK).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for m in _matches(div, day, day + timedelta(hours=23, minutes=59), 60):
        e = m["event"]
        started = e.get("live") or e.get("ended")
        status = "finished" if e.get("ended") else PERIODS.get(e.get("period"), e.get("period")) if started else "not started"
        out.append({"div": div, "kickoff_uk": m["uk"].strftime("%H:%M"), "home": m["home"], "away": m["away"],
                    "score": e.get("score") if started else None, "status": status,
                    "minute": e.get("elapsed") or None if e.get("live") else None, "source": "Polymarket"})
    return out


def _closing(market: dict | None, side: int, kickoff: datetime) -> float:
    """Odds at the middle price when the match kicked off."""
    if not market:
        return math.nan
    token = json.loads(market["clobTokenIds"])[side]
    points = web.get_json(PRICES, {"token_id": token, "as_of": int(kickoff.timestamp())}, max_age=3600)["data"]
    price = points[-1]["price"] if points else 0
    return 1 / price if 0 < price < 1 else math.nan


def results(div: str, wanted: set[tuple[str, str, str]]) -> pd.DataFrame:
    """Final scores and closing odds for (match date, home, away), once the market has paid out.

    The score and the payout must agree. If they don't, the match is left alone for a person to look at.
    """
    cols = ["date", "home", "away", "hg", "ag", "close_h", "close_d", "close_a", "close_over", "close_under"]
    if not wanted:
        return pd.DataFrame(columns=cols)
    days = [datetime.fromisoformat(d).replace(tzinfo=UK) for d, _, _ in wanted]
    rows = []
    for m in _matches(div, min(days), max(days) + timedelta(days=1), 60):
        if (m["uk"].date().isoformat(), m["home"], m["away"]) not in wanted:
            continue
        paid = {k: json.loads(m[k]["outcomePrices"])[0] for k in "hda" if m[k] and m[k].get("closed")}
        if not m["event"].get("ended") or len(paid) < 3:
            continue
        try:
            hg, ag = (int(x) for x in str(m["event"].get("score")).split("-"))
        except ValueError:
            hg = ag = None
        winner = [k for k, v in paid.items() if float(v) == 1]
        if hg is None or winner != ["h" if hg > ag else "d" if hg == ag else "a"]:
            print(f"note: not settling {m['home']} v {m['away']}, score and payout don't agree", file=sys.stderr)
            continue
        row = {"date": pd.Timestamp(m["uk"].date()), "home": m["home"], "away": m["away"], "hg": hg, "ag": ag}
        for col, market, side in (("h", m["h"], 0), ("d", m["d"], 0), ("a", m["a"], 0),
                                  ("over", m["ou"], 0), ("under", m["ou"], 1)):
            row[f"close_{col}"] = _closing(market, side, m["kickoff"])
        rows.append(row)
    return pd.DataFrame(rows, columns=cols)
