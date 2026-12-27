"""What people think: votes and comments on each bet, counted into a poll.

This is opinion, not statistics, and everything that leaves this file says so.
Opinions never change a probability, an EV or a stake. They have their own
database, so nothing here can touch the ledger either.

How it learns: once a match is over, every vote is marked right or wrong. A
reason that keeps being right (say "team news") counts for more in the next
suggestion, and one that keeps being wrong counts for less.
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import angles, config, data, polymarket, review

WARNING = "Opinion based, not stat based"
REASONS = {
    "form": "Recent form",
    "news": "Injuries, line-ups or team news",
    "matchup": "How the two teams match up",
    "motivation": "One side needs it more",
    "price": "The price looks good or bad",
    "gut": "Gut feeling",
}
MIN_PEOPLE = 3    # fewer than this isn't a poll
PATIENCE = 10     # how slowly a reason's past record changes its weight; higher is slower
MAX_NAME, MAX_COMMENT = 30, 280

SCHEMA = """
CREATE TABLE IF NOT EXISTS opinions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    match_date TEXT NOT NULL,
    div        TEXT NOT NULL,
    home       TEXT NOT NULL,
    away       TEXT NOT NULL,
    bet        TEXT NOT NULL,                 -- a key from angles.py, like H or H+O2.5
    person     TEXT NOT NULL COLLATE NOCASE,  -- a nickname; there is no login
    choice     TEXT NOT NULL CHECK (choice IN ('pick', 'avoid')),
    reason     TEXT NOT NULL,
    comment    TEXT NOT NULL DEFAULT '',
    chance     REAL NOT NULL,                 -- what the numbers said at the time
    was_right  INTEGER,                       -- NULL until the match is over
    UNIQUE (match_date, home, away, bet, person)
);
"""


def connect() -> sqlite3.Connection:
    path = config.DATA_DIR / "opinions.sqlite"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _day(match: dict) -> str:
    return str(pd.Timestamp(match["date"]).date())


def is_open(match: dict) -> bool:
    day = _day(match)
    return not review.has_started(day, review._kickoff(day, match.get("time")))


def save(con: sqlite3.Connection, match: dict, bet: angles.Angle, person: str, choice: str, reason: str,
         comment: str = "") -> None:
    """One vote per person per bet. Voting again replaces the old one, until kick-off."""
    person, comment = " ".join(person.split()), comment.strip()
    if not person or len(person) > MAX_NAME:
        raise ValueError(f"Type a nickname of up to {MAX_NAME} characters.")
    if len(comment) > MAX_COMMENT:
        raise ValueError(f"Keep comments under {MAX_COMMENT} characters.")
    if choice not in ("pick", "avoid") or reason not in REASONS:
        raise ValueError("Choose pick or avoid, and one of the listed reasons.")
    if not is_open(match):
        raise ValueError("Voting closed at kick-off.")
    con.execute(
        "INSERT INTO opinions (created_at, match_date, div, home, away, bet, person, choice, reason, comment, chance)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (match_date, home, away, bet, person) DO UPDATE SET"
        " created_at=excluded.created_at, choice=excluded.choice, reason=excluded.reason,"
        " comment=excluded.comment, chance=excluded.chance",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), _day(match), match["div"], match["home"],
         match["away"], bet.key, person, choice, reason, comment, bet.chance))
    con.commit()


def _votes(con: sqlite3.Connection, match: dict) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT * FROM opinions WHERE match_date=? AND home=? AND away=? ORDER BY created_at DESC, id DESC",
        (_day(match), match["home"], match["away"]))]


def poll(con: sqlite3.Connection, match: dict) -> dict[str, dict]:
    """For each bet with votes: how many would pick or avoid it, and how many share each reason."""
    out: dict[str, dict] = {}
    for v in _votes(con, match):
        b = out.setdefault(v["bet"], {"pick": 0, "avoid": 0, "same_opinion": Counter(), "comments": []})
        b[v["choice"]] += 1
        b["same_opinion"][(v["choice"], v["reason"])] += 1
        if v["comment"]:
            b["comments"].append({k: v[k] for k in ("person", "choice", "reason", "comment")})
    return out


def track_record(con: sqlite3.Connection) -> dict[str, dict]:
    """Per reason: how often votes were right, next to how often the numbers expected them to be."""
    rows = con.execute(
        "SELECT reason, COUNT(*) AS votes, SUM(was_right) AS was_right,"
        " SUM(CASE choice WHEN 'pick' THEN chance ELSE 1 - chance END) AS expected"
        " FROM opinions WHERE was_right IS NOT NULL GROUP BY reason")
    # Every reason starts at 1.0 and moves slowly, so a couple of lucky votes don't change much.
    return {r["reason"]: {"votes": r["votes"], "right": r["was_right"], "expected": round(r["expected"], 1),
                          "weight": round((r["was_right"] + PATIENCE) / (r["expected"] + PATIENCE), 2)}
            for r in rows}


def suggest(con: sqlite3.Connection, match: dict, bets: list[angles.Angle]) -> dict:
    """The bet people here like most, with votes weighted by how well their reasons have done before."""
    votes, record = _votes(con, match), track_record(con)
    people = len({v["person"].casefold() for v in votes})
    out = {"warning": WARNING, "people": people, "suggestion": None}
    if people < MIN_PEOPLE:
        return {**out, "note": f"{people} of the {MIN_PEOPLE} people needed for a poll have voted."}
    score: Counter = Counter()
    for v in votes:
        weight = record.get(v["reason"], {}).get("weight", 1.0)
        score[v["bet"]] += weight if v["choice"] == "pick" else -weight
    tally, by_key = poll(con, match), {b.key: b for b in bets}
    liked = [k for k in score if k in by_key and score[k] > 0 and tally[k]["pick"] >= 2]
    if not liked:
        return {**out, "note": "People don't agree on any bet here."}
    best = by_key[max(liked, key=lambda k: (score[k], by_key[k].chance))]
    t = tally[best.key]
    (_, reason), same = max(((k, n) for k, n in t["same_opinion"].items() if k[0] == "pick"), key=lambda x: x[1])
    return {**out, "suggestion": best.label, "bet": best.key, "pick": t["pick"], "avoid": t["avoid"],
            "top_reason": REASONS[reason], "same_reason": same, "chance_from_numbers": best.chance,
            "note": f"{t['pick']} of the {t['pick'] + t['avoid']} people who voted on it would pick {best.label}. "
                    f"Most shared reason: {REASONS[reason].lower()} ({same}). "
                    f"The numbers give it a {best.chance:.0%} chance."}


def settle(con: sqlite3.Connection) -> int:
    """Mark votes on finished matches right or wrong, so the next suggestion can learn from them."""
    waiting: dict[str, set] = {}
    for r in con.execute("SELECT DISTINCT div, match_date, home, away FROM opinions WHERE was_right IS NULL"
                         " AND match_date <= ?", (str(date.today() + timedelta(days=1)),)):
        waiting.setdefault(r["div"], set()).add((r["match_date"], r["home"], r["away"]))
    n = 0
    for div, wanted in waiting.items():
        if config.ODDS_SOURCE == "polymarket" and div in polymarket.SERIES:
            n += _mark(con, polymarket.results(div, wanted), wanted)
        if con.execute("SELECT 1 FROM opinions WHERE was_right IS NULL AND div=? AND match_date <= ?",
                       (div, str(date.today()))).fetchone():
            n += _mark(con, data.load_season(div, config.season_code(), refresh=True), wanted)
    con.commit()
    return n


def _mark(con: sqlite3.Connection, results: pd.DataFrame, wanted: set) -> int:
    n = 0
    for r in results.to_dict("records"):
        key = (_day(r), r["home"], r["away"])
        if key not in wanted:
            continue
        for v in con.execute("SELECT id, bet, choice FROM opinions WHERE match_date=? AND home=? AND away=?"
                             " AND was_right IS NULL", key).fetchall():
            right = angles.won(v["bet"], int(r["hg"]), int(r["ag"])) == (v["choice"] == "pick")
            n += con.execute("UPDATE opinions SET was_right=? WHERE id=?", (int(right), v["id"])).rowcount
    return n


def report(con: sqlite3.Connection, match: dict) -> dict:
    """Everything about one match, with the numbers and the opinions kept apart. Used by the AI tools."""
    bets, tally = angles.for_match(match), poll(con, match)
    return {
        "match": f"{match['home']} v {match['away']}", "date": _day(match),
        "from_the_numbers": [{"bet": b.key, "label": b.label, "group": b.group, "chance": b.chance,
                              "fair_odds": b.fair_odds, "odds": b.odds, "why": b.why, "risk": b.risk} for b in bets],
        "opinions": {
            **suggest(con, match, bets),
            "votes": {k: {"pick": t["pick"], "avoid": t["avoid"], "comments": t["comments"],
                          "same_opinion": [{"choice": c, "reason": REASONS[r], "people": n}
                                           for (c, r), n in t["same_opinion"].most_common()]}
                      for k, t in tally.items()},
            "past_record_by_reason": track_record(con)},
    }
