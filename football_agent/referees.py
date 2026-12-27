"""Referees: how many fouls and cards their games have, and whether the cards fit the match.

Three things decide a match's cards: the two teams, the referee, and how rough it was. We keep a
running record of the first two (each compared with what was expected, so a strict referee isn't
blamed for being sent to rough fixtures), and use the fouls for the third.

Next to the numbers sits public opinion: what people said about the refereeing, one row per
source with its link. It is shown beside the verdict and never changes it, because a loud opinion
isn't evidence and the losing side always blames the referee.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date, datetime, timezone
from functools import lru_cache
from math import exp, lgamma, log

import numpy as np
import pandas as pd

from . import lineups, matchdata

HALF_LIFE, LEAGUE_HALF_LIFE = 500.0, 200.0  # days
PULL = {"cards": 60.0, "fouls": 75.0}  # how many expected cards or fouls it takes to believe a record halfway
FOULS_TO_CARDS = 0.85  # 10% more fouls than normal goes with about 8.5% more cards
UNUSUAL = 0.15  # a card count this unlikely (or less) doesn't fit the match

VIEWS = {"ref_mistakes": "people say the referee got decisions wrong",
         "too_many_cards": "people say the match wasn't rough enough for those cards",
         "cards_fit": "people say the cards fit the match"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS card_opinions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    div        TEXT NOT NULL,
    match_date TEXT NOT NULL,
    home       TEXT NOT NULL,
    away       TEXT NOT NULL,
    view       TEXT NOT NULL,          -- a key of VIEWS
    summary    TEXT NOT NULL,
    source_url TEXT NOT NULL,
    added_by   TEXT NOT NULL,          -- ai / human
    UNIQUE (match_date, home, away, source_url)
);
"""


class Records:
    """Running totals of (what happened, what was expected), fading with time."""

    def __init__(self):
        self.seen = defaultdict(lambda: [0.0, 0.0, None])

    def factor(self, key, day, pull: float) -> float:
        """1.10 = 10% more than expected, pulled toward 1 while there is little evidence."""
        got, exp_, last = self.seen.get(key, (0.0, 0.0, None))
        fade = 0.5 ** ((day - last).days / HALF_LIFE) if last is not None else 1.0
        return (got * fade + pull) / (exp_ * fade + pull)

    def add(self, key, day, got: float, expected: float, half_life: float = HALF_LIFE) -> None:
        g, e, last = self.seen[key]
        fade = 0.5 ** ((day - last).days / half_life) if last is not None else 1.0
        self.seen[key] = [g * fade + got, e * fade + expected, day]

    def league(self, stat: str) -> float:
        got, n, _ = self.seen.get(("league", stat), (0.0, 0.0, None))
        return got / n if n > 30 else np.nan


def replay(matches: pd.DataFrame) -> tuple[Records, pd.DataFrame]:
    """Walk through the past. Each match's expectation only uses the matches before it."""
    m = matches.dropna(subset=["hf", "af", "hy", "ay"]).copy()
    m["fouls"] = m["hf"] + m["af"]
    m["cards"] = m["hy"] + m["ay"] + m["hr"].fillna(0) + m["ar"].fillna(0)
    rec, rows = Records(), []
    for g in m.sort_values(["date", "match_id"]).itertuples():
        row = {}
        for stat, pull in PULL.items():
            base, got = rec.league(stat), getattr(g, stat)
            team = rec.factor((stat, g.home), g.date, pull) * rec.factor((stat, g.away), g.date, pull)
            ref = rec.factor((stat, "ref", g.referee), g.date, pull) if isinstance(g.referee, str) else 1.0
            row |= {f"{stat}_teams": base * team, f"{stat}_expected": base * team * ref}
            if stat == "cards":
                row["cards_for_fouls"] = base * (max(g.fouls, 1) / rec.league("fouls")) ** FOULS_TO_CARDS
        for stat, pull in PULL.items():
            base, got = rec.league(stat), getattr(g, stat)
            if np.isfinite(base):
                h, a = rec.factor((stat, g.home), g.date, pull), rec.factor((stat, g.away), g.date, pull)
                ref = rec.factor((stat, "ref", g.referee), g.date, pull) if isinstance(g.referee, str) else 1.0
                rec.add((stat, g.home), g.date, got, base * a * ref)
                rec.add((stat, g.away), g.date, got, base * h * ref)
                if isinstance(g.referee, str):
                    rec.add((stat, "ref", g.referee), g.date, got, base * h * a)
            rec.add(("league", stat), g.date, got, 1.0, LEAGUE_HALF_LIFE)
        rows.append(row)
    return rec, pd.concat([m.sort_values(["date", "match_id"]).reset_index(drop=True), pd.DataFrame(rows)], axis=1)


@lru_cache(maxsize=8)
def _state(div: str, today: date):
    return replay(matchdata.load(div)["matches"])


def state(div: str) -> tuple[Records, pd.DataFrame]:
    return _state(div, date.today())


def find(div: str, name: str) -> str:
    """The referee's full name as we know it."""
    known = sorted(state(div)[1]["referee"].dropna().unique())
    hit = lineups.find_player(name, dict(enumerate(known)))
    if hit is None:
        last = name.split()[-1].lower() if name.split() else ""
        close = [k for k in known if last and last in k.lower()]
        raise ValueError(f"No single referee called \"{name}\" in {div}. " + (f"Did you mean: {', '.join(close)}?" if close else
                         f"Known: {', '.join(known)}"))
    return known[hit]


def _at_least(n: int, mean: float) -> float:
    """Chance of n or more cards when `mean` are expected."""
    return 1 - sum(exp(k * log(mean) - mean - lgamma(k + 1)) for k in range(int(n)))


def verdict(cards: int, fouls: int, cards_for_fouls: float, normal_fouls: float) -> str:
    """Do the cards fit how rough the match was? Judged on fouls, so dissent and time-wasting aren't seen."""
    if not np.isfinite(cards_for_fouls):
        return "not enough earlier matches to say"
    if _at_least(cards, cards_for_fouls) <= UNUSUAL:
        return "more cards than the fouls suggest"
    if 1 - _at_least(cards + 1, cards_for_fouls) <= UNUSUAL:
        return "fewer cards than the fouls suggest"
    return "rough match, the cards fit" if fouls >= 1.2 * normal_fouls else "the cards fit the match"


def _match_row(g, normal_fouls: float) -> dict:
    return {"date": str(g.date.date()), "home": g.home, "away": g.away, "score": f"{int(g.hg)}-{int(g.ag)}",
            "referee": g.referee if isinstance(g.referee, str) else None, "fouls": int(g.fouls), "cards": int(g.cards),
            "reds": int(np.nan_to_num(g.hr) + np.nan_to_num(g.ar)),
            "cards_expected_for_those_fouls": round(float(g.cards_for_fouls), 1) if np.isfinite(g.cards_for_fouls) else None,
            "verdict": verdict(int(g.cards), int(g.fouls), g.cards_for_fouls, normal_fouls)}


def report(div: str, name: str, last_n: int = 8) -> dict:
    """A referee's record, against what the same fixtures would get from an average referee."""
    rec, m = state(div)
    name = find(div, name)
    g = m[m["referee"] == name]
    today, normal = pd.Timestamp(date.today()), rec.league("fouls")
    verdicts = pd.Series([_match_row(r, normal)["verdict"] for r in g.itertuples()])
    return {"referee": name, "league": div, "matches": len(g),
            "fouls_per_game": round(float(g["fouls"].mean()), 1), "cards_per_game": round(float(g["cards"].mean()), 2),
            "reds_per_game": round(float((g["hr"].fillna(0) + g["ar"].fillna(0)).mean()), 2),
            "fouls_per_card": round(float(g["fouls"].sum() / max(g["cards"].sum(), 1)), 1),
            "league_fouls_per_game": round(normal, 1), "league_cards_per_game": round(rec.league("cards"), 2),
            "cards_vs_average_referee": round(rec.factor(("cards", "ref", name), today, PULL["cards"]) - 1, 3),
            "fouls_vs_average_referee": round(rec.factor(("fouls", "ref", name), today, PULL["fouls"]) - 1, 3),
            "verdicts": verdicts.value_counts().to_dict(),
            "recent": [_match_row(r, normal) for r in g.tail(last_n)[::-1].itertuples()]}


def table(div: str, min_matches: int = 15) -> pd.DataFrame:
    """Every current referee in a league, strictest first."""
    rec, m = state(div)
    today = pd.Timestamp(date.today())
    current = m[m["date"] > m["date"].max() - pd.Timedelta(days=365)]["referee"].dropna().unique()
    g = m[m["referee"].isin(current)].groupby("referee").agg(matches=("cards", "size"), fouls=("fouls", "mean"), cards=("cards", "mean"))
    g = g[g["matches"] >= min_matches]
    g["cards_vs_average"] = [rec.factor(("cards", "ref", r), today, PULL["cards"]) - 1 for r in g.index]
    return g.sort_values("cards_vs_average", ascending=False).round(2).reset_index()


def forecast(div: str, home: str, away: str, referee: str | None = None) -> dict:
    """Fouls and cards to expect in a match, with and without knowing the referee."""
    rec, m = state(div)
    teams_ = set(m["home"]) | set(m["away"])
    for t in (home, away):
        if t not in teams_:
            raise ValueError(f"Unknown team: {t}. Known teams: {', '.join(sorted(teams_))}")
    ref = find(div, referee) if referee else None
    today, out = pd.Timestamp(date.today()), {"home": home, "away": away, "referee": ref}
    for stat, pull in PULL.items():
        teams_only = rec.league(stat) * rec.factor((stat, home), today, pull) * rec.factor((stat, away), today, pull)
        out[f"{stat}_teams_only"] = round(teams_only, 1)
        if ref:
            out[stat] = round(teams_only * rec.factor((stat, "ref", ref), today, pull), 1)
    mean = teams_only_cards = rec.league("cards") * rec.factor(("cards", home), today, PULL["cards"]) \
        * rec.factor(("cards", away), today, PULL["cards"])
    if ref:
        mean = teams_only_cards * rec.factor(("cards", "ref", ref), today, PULL["cards"])
    out["chance_of_more_cards_than"] = {f"{k}.5": round(_at_least(k + 1, mean), 2) for k in (2, 3, 4, 5, 6)}
    return out


# --- public opinion ---------------------------------------------------------------------------

def match(div: str, home: str, away: str, day: str | None = None) -> dict:
    """One finished match's cards and verdict. Without a day, the latest meeting."""
    rec, m = state(div)
    g = m[(m["home"] == home) & (m["away"] == away)]
    if day:
        g = g[g["date"] == pd.Timestamp(day)]
    if g.empty:
        raise ValueError(f"No finished match {home} v {away}{' on ' + day if day else ''} in the data "
                         f"(it runs to {m['date'].max().date()}).")
    return _match_row(next(g.tail(1).itertuples()), rec.league("fouls"))


def add_opinion(con: sqlite3.Connection, div: str, home: str, away: str, view: str, summary: str, source_url: str,
                added_by: str, day: str | None = None) -> dict:
    """Save what one source said about the refereeing. The link is required, so anyone can check it."""
    if view not in VIEWS:
        raise ValueError(f"view must be one of: {', '.join(VIEWS)}.")
    if not summary.strip():
        raise ValueError("Say in a sentence what the source said.")
    if not source_url.startswith(("https://", "http://")):
        raise ValueError("Give the link to the source.")
    g = match(div, home, away, day)
    con.executescript(SCHEMA)
    cur = con.execute("INSERT OR IGNORE INTO card_opinions (created_at, div, match_date, home, away, view, summary, source_url, added_by)"
                      " VALUES (?,?,?,?,?,?,?,?,?)",
                      (datetime.now(timezone.utc).isoformat(timespec="seconds"), div, g["date"], home, away, view,
                       summary.strip(), source_url.strip(), added_by))
    con.commit()
    if not cur.rowcount:
        raise ValueError("That source is already saved for this match.")
    return compare(con, div, home, away, g["date"])


def compare(con: sqlite3.Connection, div: str, home: str, away: str, day: str | None = None) -> dict:
    """The numbers' verdict beside public opinion, and whether they agree."""
    g = match(div, home, away, day)
    con.executescript(SCHEMA)
    rows = [dict(r) for r in con.execute("SELECT view, summary, source_url, added_by FROM card_opinions WHERE match_date=?"
                                         " AND home=? AND away=? ORDER BY id", (g["date"], home, away))]
    counts = pd.Series([r["view"] for r in rows], dtype=object).value_counts()
    top = counts[counts == counts.max()].index.tolist() if len(counts) else []
    return {**g, "sources": len(rows), "opinions": rows, "opinion_counts": counts.to_dict(), "together": _together(g["verdict"], top)}


def _together(numbers: str, top: list[str]) -> str:
    if numbers.startswith("not enough"):
        return "Too little data to judge the cards."
    if not top:
        return "No public opinion saved for this match yet."
    if len(top) > 1:
        return f"People are split. The numbers say: {numbers}."
    view, many, few = top[0], numbers.startswith("more"), numbers.startswith("fewer")
    if view == "ref_mistakes":
        return ("People blame the referee, and the card count is out of line with the fouls too." if many or few else
                "People blame the referee, but the number of cards is normal for the fouls. Any mistakes were in which decisions, "
                "not how many cards.")
    if view == "too_many_cards":
        return ("People and the numbers agree: the match wasn't rough enough for those cards." if many else
                "People say too many cards, but the fouls say otherwise.")
    return ("People say the cards were fair, though there were more than the fouls suggest. Dissent or time-wasting may explain it." if many else
            "People say the cards were fair, though there were fewer than the fouls suggest." if few else
            "People and the numbers agree: the cards show how the match went.")
