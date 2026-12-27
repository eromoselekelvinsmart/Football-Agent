"""Who played, for how long, and what happened: starting XIs, minutes, xG, fouls, cards, referees.

Source: the free 11footy dataset (https://github.com/fm-devlab/11footy-dataset), big five
leagues, licence CC BY-NC 4.0: credit "11footy", non-commercial use only. The download is about
35 MB per league. We keep a small copy of the last few seasons in data/lineups/, which git ignores.
"""
from __future__ import annotations

import lzma
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
from contextlib import closing
from datetime import date
from pathlib import Path

import pandas as pd

from . import config, teams

URL = "https://github.com/fm-devlab/11footy-dataset/releases/latest/download/{name}.db.xz"
FILES = {"E0": "england.premier-league", "SP1": "spain.la-liga", "I1": "italy.serie-a",
         "D1": "germany.bundesliga", "F1": "france.ligue-1"}
SEASONS = 5  # this season and the four before it
MAX_AGE_DAYS = 3
TABLES = ("matches", "apps", "shots")

MATCHES = """
SELECT m.match_id, m.local_date AS date, m.home_team_id, m.away_team_id, m.home_goals AS hg, m.away_goals AS ag,
       h.fouls AS hf, a.fouls AS af, h.yellow_cards AS hy, a.yellow_cards AS ay, h.red_cards AS hr, a.red_cards AS ar
FROM matches m
LEFT JOIN match_team_statistics h ON h.match_id = m.match_id AND h.team_id = m.home_team_id AND h.layer = 'report'
LEFT JOIN match_team_statistics a ON a.match_id = m.match_id AND a.team_id = m.away_team_id AND a.layer = 'report'
WHERE m.status = 'played' AND m.local_date >= ? ORDER BY m.local_date, m.match_id
"""
REFEREES = """
SELECT o.match_id, r.name FROM match_officials o JOIN referees r ON r.referee_id = o.referee_id
JOIN matches m ON m.match_id = o.match_id WHERE o.role = 'referee' AND m.local_date >= ?
"""
APPS = """
SELECT p.match_id, p.team_id, p.player_id, p.started, p.position_group AS grp,
       coalesce(p.minute_on, 0) AS minute_on, p.minute_off, p.minutes_played AS minutes
FROM match_players p JOIN matches m ON m.match_id = p.match_id
WHERE m.status = 'played' AND m.local_date >= ? AND (p.started = 1 OR p.minutes_played > 0)
"""
SHOTS = """
SELECT s.match_id, s.team_id, s.player_id, s.assist_player_id, s.minute, s.is_penalty, s.xg
FROM shots s JOIN matches m ON m.match_id = s.match_id
WHERE m.status = 'played' AND m.local_date >= ? AND s.xg IS NOT NULL
"""


def _fetch_db(name: str, folder: Path) -> Path:
    """Download one database into folder and unpack it."""
    out = folder / f"{name}.db"
    req = urllib.request.Request(URL.format(name=name), headers={"User-Agent": "football-agent/0.3 (paper-trading research)"})
    with urllib.request.urlopen(req, timeout=60) as resp, lzma.open(resp) as packed, out.open("wb") as fh:
        shutil.copyfileobj(packed, fh, 1 << 20)
    return out


def _one_referee(found: pd.DataFrame) -> dict:
    """match_id -> referee. The source often lists one man twice, as "M Oliver" and "Michael Oliver"."""
    def key(name: str) -> tuple[str, str]:
        words = name.split()
        return words[0][0], words[-1]

    full: dict[tuple, set] = {}
    for n in found["name"].unique():
        if len(n.split()[0].strip(".")) > 1:
            full.setdefault(key(n), set()).add(n)
    out = {}
    for match_id, names in found.groupby("match_id")["name"]:
        people = {key(n) for n in names}
        if len(people) == 1:  # two different men: we can't say who it was
            options = full.get(people.pop(), set())
            out[match_id] = max(names, key=len) if len(options) != 1 else next(iter(options))
    return out


def _tidy(db: Path, players: Path, since: str) -> dict[str, pd.DataFrame]:
    with closing(sqlite3.connect(db)) as con, closing(sqlite3.connect(players)) as pcon:
        m, a, s, refs = (pd.read_sql(q, con, params=(since,)) for q in (MATCHES, APPS, SHOTS, REFEREES))
        clubs = pd.read_sql("SELECT team_id, name, short_name FROM teams", con)
        people = pd.read_sql("SELECT player_id, name FROM players", pcon).set_index("player_id")["name"]
    names = {r.team_id: teams.standard_name(r.name_) or teams.standard_name(r.short_name or "") or r.name_
             for r in clubs.rename(columns={"name": "name_"}).itertuples()}
    m["referee"] = m["match_id"].map(_one_referee(refs))
    m["home"], m["away"] = m["home_team_id"].map(names), m["away_team_id"].map(names)
    a["team"], s["team"] = a["team_id"].map(names), s["team_id"].map(names)
    a["name"] = a["player_id"].map(people).fillna("unknown")
    a = a.drop_duplicates(["match_id", "player_id"])

    # A match without a single tracked shot has no xG at all. That is unknown, not zero.
    xg = s.groupby(["match_id", "team"])["xg"].sum()
    known = set(s["match_id"])
    for col, side in (("hx", "home"), ("ax", "away")):
        m[col] = [xg.get((i, t), 0.0) if i in known else None for i, t in zip(m["match_id"], m[side])]
    own = s[s["is_penalty"] == 0].groupby(["match_id", "player_id"])["xg"].sum()
    made = s.groupby(["match_id", "assist_player_id"])["xg"].sum()
    keys = list(zip(a["match_id"], a["player_id"]))
    a["xg"] = [own.get(k, 0.0) if k[0] in known else None for k in keys]
    a["xa"] = [made.get(k, 0.0) if k[0] in known else None for k in keys]
    return {"matches": m.drop(columns=["home_team_id", "away_team_id"]), "apps": a.drop(columns="team_id"),
            "shots": s[["match_id", "team", "minute", "xg"]]}


def _folder(div: str) -> Path:
    return config.DATA_DIR / "lineups" / div


def _fresh(div: str) -> bool:
    files = [_folder(div) / f"{t}.csv.gz" for t in TABLES]
    return all(f.exists() for f in files) and time.time() - files[0].stat().st_mtime < MAX_AGE_DAYS * 86400


def update(div: str) -> None:
    """Download a league again and rebuild the small local copy."""
    if div not in FILES:
        raise ValueError(f"No lineup data for league {div}. Known: {', '.join(FILES)}.")
    print(f"note: downloading lineup data for {config.LEAGUES.get(div, div)} (about 35 MB)...", file=sys.stderr)
    first = int(config.season_code()[:2]) - SEASONS + 1
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        try:
            tables = _tidy(_fetch_db(FILES[div], Path(tmp)), _fetch_db("players", Path(tmp)), f"20{first:02d}-07-01")
        except (OSError, lzma.LZMAError, sqlite3.Error) as exc:
            raise RuntimeError(f"Could not get lineup data for {div}: {exc}") from exc
    _folder(div).mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_csv(_folder(div) / f"{name}.csv.gz", index=False)


def load(div: str) -> dict[str, pd.DataFrame]:
    """{"matches", "apps", "shots"} for one league, downloaded again when older than a few days."""
    if not _fresh(div):
        try:
            update(div)
        except RuntimeError as exc:
            if not (_folder(div) / "shots.csv.gz").exists():
                raise
            print(f"note: {exc} Using the copy from last time.", file=sys.stderr)
    out = {t: pd.read_csv(_folder(div) / f"{t}.csv.gz") for t in TABLES}
    out["matches"]["date"] = pd.to_datetime(out["matches"]["date"])
    return out


def newest(div: str) -> date:
    return load(div)["matches"]["date"].max().date()
