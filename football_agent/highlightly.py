"""Live scores and match stats from Highlightly (highlightly.net).

Free plan: 100 requests a day. One league's scores cost one request and one
match's stats cost one more, so answers are kept for a minute or more.
Your key goes in the .env file, which git ignores. See .env.example.
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, teams, web

URL = "https://soccer.highlightly.net"
LEAGUES = {"E0": ("Premier League", "England"), "SP1": ("La Liga", "Spain"), "I1": ("Serie A", "Italy"),
           "D1": ("Bundesliga", "Germany"), "F1": ("Ligue 1", "France")}
UK = ZoneInfo("Europe/London")


def enabled() -> bool:
    return bool(config.HIGHLIGHTLY_KEY)


def _get(path: str, params: dict | None = None, max_age: float = 60):
    if not enabled():
        raise RuntimeError("Match stats need a free Highlightly key. Copy .env.example to .env and put your key in it.")
    return web.get_json(URL + path, params, {"x-rapidapi-key": config.HIGHLIGHTLY_KEY}, max_age)


def _name(raw: str) -> str:
    return teams.standard_name(raw) or raw


def scores(div: str, day: datetime | None = None) -> list[dict]:
    """Every match on one UK day, with the live score."""
    if div not in LEAGUES:
        raise ValueError(f"No live scores set up for league {div}. Known: {', '.join(LEAGUES)}.")
    league, country = LEAGUES[div]
    day = (day or datetime.now(UK)).astimezone(UK)
    found = _get("/matches", {"leagueName": league, "countryName": country, "date": day.date().isoformat(),
                              "timezone": "Europe/London"})["data"]
    out = []
    for m in found:
        if m["league"]["name"] != league or m["country"]["name"] != country:
            continue
        state = m["state"]
        score = re.sub(r"\s", "", (state.get("score") or {}).get("current") or "") or None
        kickoff = datetime.fromisoformat(m["date"].replace("Z", "+00:00")).astimezone(UK)
        out.append({"div": div, "kickoff_uk": kickoff.strftime("%H:%M"), "home": _name(m["homeTeam"]["name"]),
                    "away": _name(m["awayTeam"]["name"]), "score": score, "status": state["description"].lower(),
                    "minute": state.get("clock"), "source": "Highlightly", "match_id": m["id"],
                    "home_id": m["homeTeam"]["id"]})
    return sorted(out, key=lambda m: m["kickoff_uk"])


def stats(match: dict) -> dict:
    """Shots, possession and so on for a match from scores(): {name: [home, away]}."""
    done = match["status"].startswith("finished")
    out: dict[str, list] = {}
    for team in _get(f"/statistics/{match['match_id']}", max_age=3600 if done else 300):
        side = 0 if team["team"]["id"] == match["home_id"] else 1
        for s in team["statistics"]:
            out.setdefault(s["displayName"], [None, None])[side] = s["value"]
    return out
