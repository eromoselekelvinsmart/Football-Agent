"""What's happening on the pitch today.

Highlightly gives scores and stats once you've added a key. Without one, scores
come from Polymarket, which needs no key but has no stats.
"""
from __future__ import annotations

from . import highlightly, polymarket, teams


def scores(div: str) -> list[dict]:
    source = highlightly if highlightly.enabled() else polymarket
    return [{k: v for k, v in m.items() if k not in ("match_id", "home_id")} for m in source.scores(div)]


def match_stats(div: str, team: str) -> dict:
    """Live stats for the match a team is playing today."""
    today = highlightly.scores(div)
    name = teams.standard_name(team) or team
    match = next((m for m in today if name in (m["home"], m["away"])), None)
    if match is None:
        playing = ", ".join(f"{m['home']} v {m['away']}" for m in today) or "no matches"
        raise ValueError(f"{team} isn't playing in {div} today. Today: {playing}.")
    return {**{k: v for k, v in match.items() if k not in ("match_id", "home_id")}, "stats": highlightly.stats(match)}
