"""Settings in one place. Override any of these with environment variables."""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

# football-data.co.uk division codes -> friendly names.
# Any other code football-data.co.uk publishes (E1, SC0, N1, P1, ...) also works.
LEAGUES = {
    "E0": "Premier League",
    "SP1": "La Liga",
    "I1": "Serie A",
    "D1": "Bundesliga",
    "F1": "Ligue 1",
}

ROOT = Path(os.environ.get("FOOTBALL_AGENT_HOME", Path(__file__).resolve().parent.parent))
DATA_DIR = ROOT / "data"
DB_PATH = Path(os.environ.get("FOOTBALL_AGENT_DB", DATA_DIR / "ledger.sqlite"))

# Where results + odds come from. {season} is like "2627", {div} like "E0".
SEASON_URL = os.environ.get(
    "FD_SEASON_URL", "https://www.football-data.co.uk/mmz4281/{season}/{div}.csv"
)
# Upcoming fixtures with bookmaker odds for the main European leagues.
FIXTURES_URL = os.environ.get("FD_FIXTURES_URL", "https://www.football-data.co.uk/fixtures.csv")

# Paper-trading rules. These are the guardrails: the agent cannot break them.
STARTING_BANKROLL = 1000.0  # units, not money
MIN_EDGE = float(os.environ.get("MIN_EDGE", 0.05))  # bet only when EV >= 5%
KELLY_FRACTION = 0.25  # quarter Kelly
MAX_STAKE_PCT = 0.02  # never risk more than 2% of bankroll on one bet
MAX_ODDS = 6.0  # long shots are where models are most overconfident
MARKET_WEIGHT = float(os.environ.get("MARKET_WEIGHT", 0.75))  # blend model with market (0 = pure model); see OBJECTIVES.md

# LLM agent
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")


def season_code(d: date | None = None) -> str:
    """Season containing date d, e.g. 2026-12-20 -> '2627'. Seasons flip in July."""
    d = d or date.today()
    start = d.year if d.month >= 7 else d.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def previous_season(code: str) -> str:
    start = int(code[:2]) - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"
