"""MCP server: the tools an AI gets when it works on this project.

Claude Code, Cursor (now Grok Build) and Copilot all speak MCP, so one server
covers all three. The AI can look things up and queue a pick with a reason.
There is deliberately no tool to approve, edit or reject one.
"""
from __future__ import annotations

from contextlib import closing
from typing import Annotated, Literal

import pandas as pd
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config, data, ledger, live, pipeline, review

READ = ToolAnnotations(read_only_hint=True)
League = Annotated[str, Field(description="Division code: " + ", ".join(f"{k} = {v}" for k, v in config.LEAGUES.items()))]

mcp = MCPServer(
    "football",
    instructions="Football predictions and a paper-trading ledger. No real money. You research and propose; a person "
                 "decides. After proposing, tell them to run `python -m football_agent review` in their own terminal.",
)


def _records(df: pd.DataFrame) -> list[dict]:
    """Rows as plain JSON values, with missing numbers as null."""
    df = df.copy()
    for col in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df[col]) or col == "date":
            df[col] = df[col].astype(str).str[:10]
    return df.astype(object).where(df.notna(), None).to_dict("records")


@mcp.tool(annotations=READ)
def upcoming_picks(league: League, only_value: bool = True) -> list[dict]:
    """Upcoming matches in a league with odds, our probabilities and EV.

    only_value=True keeps the picks that pass the betting rules. False shows every selection.
    """
    try:
        with closing(ledger.connect()) as con:
            df = pipeline.scan([league], ledger.bankroll(con))
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    if df.empty:
        return []
    if only_value:
        df = df[df["value"]]
    return _records(df.drop(columns="closing_odds").sort_values("ev", ascending=False))


@mcp.tool(annotations=READ)
def predict_match(league: League, home: str, away: str) -> dict:
    """Expected goals, result probabilities and likely scores for any two teams in a league."""
    try:
        ratings = pipeline.ratings_for(league)
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    unknown = [t for t in (home, away) if t not in ratings.attack]
    if unknown:
        raise ToolError(f"Unknown team: {', '.join(unknown)}. Known teams: {', '.join(sorted(ratings.attack))}")
    return ratings.predict(home, away)


@mcp.tool(annotations=READ)
def team_form(league: League, team: str, last_n: Annotated[int, Field(ge=1, le=38)] = 6) -> list[dict]:
    """A team's most recent results with goals and shots on target, newest first."""
    try:
        df = data.load_history(league, data.recent_seasons(2))
    except RuntimeError as exc:
        raise ToolError(str(exc)) from exc
    games = df[(df["home"] == team) | (df["away"] == team)]
    if games.empty:
        raise ToolError(f"Unknown team: {team}. Known teams: {', '.join(sorted(set(df['home'])))}")
    return _records(games.tail(last_n)[::-1][["date", "home", "away", "hg", "ag", "hst", "ast"]])


@mcp.tool(annotations=READ)
def live_scores(league: League) -> list[dict]:
    """Today's matches in a league with the live score, minute and status."""
    try:
        return live.scores(league)
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
def match_stats(league: League, team: str) -> dict:
    """Live stats (shots, possession and so on) for the match a team is playing today.

    Uses the person's 100 free requests a day, so ask for the matches that matter.
    """
    try:
        return live.match_stats(league, team)
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
def propose_pick(league: League, home: str, away: str, market: Literal["1X2", "OU2.5"],
                 selection: Literal["H", "D", "A", "Over", "Under"],
                 reasoning: Annotated[str, Field(description="Why this pick, what could make it wrong, and any "
                                                             "source links. A person reads this to decide.")]) -> dict:
    """Queue a pick for a person to approve, edit or reject. This does not place a bet.

    Odds, EV and stake are worked out by our code, and picks that fail the value rules are refused.
    """
    try:
        with closing(review.connect()) as con:
            return review.propose(con, league, home, away, market, selection, reasoning)
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ)
def pending_picks() -> list[dict]:
    """Picks waiting for the person's decision."""
    with closing(review.connect()) as con:
        return review.pending(con)


@mcp.tool(annotations=READ)
def ledger_summary() -> dict:
    """Paper-trading results: bankroll, ROI and closing line value, plus a split by who made the pick."""
    with closing(review.connect()) as con:
        return {**ledger.summary(con), "by_source": review.scoreboard(con)}


def run(http: bool = False, port: int = 8000) -> None:
    if http:
        # This machine only. There is no login, so reach it through a tunnel and never open it to the internet.
        mcp.run("streamable-http", host="127.0.0.1", port=port)
    else:
        mcp.run("stdio")
