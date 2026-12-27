"""The bets worth talking about in one match, each with a reason for and a reason against.

Three groups: the bets most people reach for, the ones they tend to skip, and
same game parlays (two things that must both happen in one match).

Everything here comes from the numbers. What people think lives in opinions.py,
and the two are never mixed.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config, data, markets, model, pipeline

FORM_GAMES = 6

# What each leg needs from a final score (home goals, away goals). Works on numbers and on whole grids.
LEGS: dict[str, Callable] = {
    "H": lambda h, a: h > a,
    "D": lambda h, a: h == a,
    "A": lambda h, a: h < a,
    "1X": lambda h, a: h >= a,
    "X2": lambda h, a: h <= a,
    "O2.5": lambda h, a: h + a > 2.5,
    "U2.5": lambda h, a: h + a < 2.5,
    "U3.5": lambda h, a: h + a < 3.5,
    "BTTS": lambda h, a: (h > 0) & (a > 0),
    "NOBTTS": lambda h, a: (h == 0) | (a == 0),
}
ODDS_COLUMN = {"H": "odds_h", "D": "odds_d", "A": "odds_a", "O2.5": "odds_over", "U2.5": "odds_under"}


@dataclass(frozen=True)
class Angle:
    key: str             # "H", or "H+O2.5" for a parlay
    label: str
    group: str           # popular / overlooked / parlay
    popular: bool        # a guess at what people usually pick, not a measurement
    chance: float
    fair_odds: float     # below this price the bet loses money in the long run
    odds: float | None   # the live price, when we have one
    why: str
    risk: str


def won(key: str, hg: int, ag: int) -> bool:
    return all(bool(LEGS[leg](hg, ag)) for leg in key.split("+"))


def _chance(grid: np.ndarray, key: str) -> float:
    h, a = np.indices(grid.shape)
    hit = np.ones(grid.shape, bool)
    for leg in key.split("+"):
        hit &= LEGS[leg](h, a)
    return float(grid[hit].sum())


def score_grid(fixture: dict, ratings: model.TeamRatings) -> np.ndarray:
    """The model's chance of every score, stretched to agree with the blended numbers `scan` uses.

    A parlay can't be priced by multiplying its legs, because they affect each
    other. Adding up the scores where both legs win handles that properly.
    """
    grid = ratings.score_matrix(fixture["home"], fixture["away"])
    blended = {(c["market"], c["selection"]): c["p"]
               for c in markets.evaluate(fixture, ratings.predict(fixture["home"], fixture["away"]), 0)}
    h, a = np.indices(grid.shape)
    targets = [[(LEGS[leg](h, a), blended[key]) for leg, key in side if key in blended]
               for side in ([("H", ("1X2", "H")), ("D", ("1X2", "D")), ("A", ("1X2", "A"))],
                            [("O2.5", ("OU2.5", "Over")), ("U2.5", ("OU2.5", "Under"))])]
    for _ in range(50):  # fix the results, then the goals, and repeat until both hold
        for side in targets:
            for area, p in side:
                grid[area] *= p / grid[area].sum()
    return grid / grid.sum()


def _form(history: pd.DataFrame, team: str) -> dict:
    g = history[(history["home"] == team) | (history["away"] == team)].tail(FORM_GAMES)
    at_home = g["home"] == team
    scored, let_in = g["hg"].where(at_home, g["ag"]), g["ag"].where(at_home, g["hg"])
    return {"n": len(g), "won": int((scored > let_in).sum()), "drew": int((scored == let_in).sum()),
            "over": int((scored + let_in > 2.5).sum()), "btts": int(((scored > 0) & (let_in > 0)).sum()),
            "blank": int((scored == 0).sum()), "clean": int((let_in == 0).sum())}


def angles(fixture: dict, ratings: model.TeamRatings, history: pd.DataFrame) -> list[Angle]:
    home, away = fixture["home"], fixture["away"]
    grid = score_grid(fixture, ratings)
    p = {leg: _chance(grid, leg) for leg in LEGS}
    fav, dog = ("H", "A") if p["H"] >= p["A"] else ("A", "H")
    dog_or_draw = "X2" if dog == "A" else "1X"
    name = {"H": home, "A": away}
    f, d = name[fav], name[dog]
    goals = {"H": float(grid.sum(axis=1) @ np.arange(len(grid))), "A": float(grid.sum(axis=0) @ np.arange(len(grid)))}
    form = {t: _form(history, t) for t in (home, away)}
    total = goals["H"] + goals["A"]

    # Recent form as (sentence, does it support the bet?). Half the games or more counts as support.
    def recent(team: str, what: str, words: str) -> tuple[str, bool]:
        n, of = form[team][what], form[team]["n"]
        return f"{team} {words} in {n} of their last {of}.", of > 0 and 2 * n >= of

    def both(what: str, words: str) -> tuple[str, bool]:
        x, y = form[home], form[away]
        return (f"{words} in {x[what]} of {home}'s last {x['n']} and {y[what]} of {away}'s last {y['n']}.",
                x["n"] + y["n"] > 0 and 2 * (x[what] + y[what]) >= x["n"] + y["n"])

    names = {fav: f"{f} win", dog: f"{d} win", "D": "Draw", dog_or_draw: f"{d} win or draw",
             "O2.5": "Over 2.5 goals", "U2.5": "Under 2.5 goals", "U3.5": "Under 3.5 goals",
             "BTTS": "Both teams score", "NOBTTS": "At least one team doesn't score"}

    out = []

    def add(key: str, group: str, popular: bool, why: str, risk: str, evidence: tuple[str, bool] | None = None) -> None:
        """Form goes on whichever side it argues for, so a bad run is never sold as a reason to bet."""
        if evidence:
            text, supports = evidence
            why, risk = (f"{why} {text}", risk) if supports else (why, f"{text} {risk}")
        c = _chance(grid, key)
        odds = markets._num(fixture.get(ODDS_COLUMN.get(key)))
        out.append(Angle(key, " + ".join(names[leg] for leg in key.split("+")), group, popular,
                         round(c, 4), round(1 / max(c, 1e-6), 2), odds, why, risk))

    def parlay(a: str, b: str, popular: bool, why: str, evidence: tuple[str, bool] | None = None) -> None:
        together, apart = _chance(grid, f"{a}+{b}"), p[a] * p[b]
        if together > apart * 1.03:
            link = (f"The two parts help each other, so expect a smaller payout than multiplying their odds "
                    f"({1 / apart:.2f}) would give.")
        elif together < apart * 0.97:
            link = f"The two parts work against each other: it's harder than multiplying their odds ({1 / apart:.2f}) suggests."
        else:
            link = "The two parts barely affect each other."
        add(f"{a}+{b}", "parlay", popular, why, f"It loses {1 - together:.0%} of the time. {link}", evidence)

    add(fav, "popular", True,
        f"The {'slightly ' if p[fav] - p[dog] < 0.1 else ''}stronger side on paper, "
        f"expected to score {goals[fav]:.1f} to {goals[dog]:.1f}.",
        f"It fails {1 - p[fav]:.0%} of the time, and the price already knows they're the favourite.",
        recent(f, "won", "won"))
    add("O2.5", "popular", True, f"About {total:.1f} goals expected, and it doesn't matter who scores them.",
        f"An early lead and a team that sits back can kill it. Under lands {p['U2.5']:.0%} of the time.",
        both("over", "There were three or more goals"))
    add("BTTS", "popular", True, "It doesn't matter who wins, and one goal each is enough.",
        f"One off day in front of goal ruins it, and that happens {p['NOBTTS']:.0%} of the time.", both("btts", "Both sides scored"))

    add("D", "overlooked", False, f"Few people cheer for a draw, but it happens {p['D']:.0%} of the time here.",
        "One late goal ruins it, and draws are hard for anyone to predict.",
        (f"{home} drew {form[home]['drew']} of their last {form[home]['n']}, {away} {form[away]['drew']} of {form[away]['n']}.",
         3 * (form[home]["drew"] + form[away]["drew"]) >= form[home]["n"] + form[away]["n"] > 0))
    add(dog, "overlooked", False, f"A bigger payout for a result that comes in {p[dog]:.0%} of the time.",
        f"They're the weaker side on paper and lose {p[fav]:.0%} of the time.", recent(d, "won", "won"))
    add(dog_or_draw, "overlooked", False,
        f"Two results out of three win for you: {f} only have to slip up, and they do {p[dog_or_draw]:.0%} of the time.",
        f"It pays less than half of what {d} winning outright does." if p[dog_or_draw] > 2 * p[dog]
        else f"It pays less than {d} winning outright.")
    add("U2.5", "overlooked", False, f"Quiet games are boring to bet on, but they happen {p['U2.5']:.0%} of the time here.",
        f"About {total:.1f} goals are expected, and a third goal ends it.",
        (lambda text, over: (text, not over))(*both("over", "There were three or more goals")))
    add("NOBTTS", "overlooked", False, "One team drawing a blank is enough, and it doesn't matter which.",
        f"Both teams score {p['BTTS']:.0%} of the time here.",
        (lambda text, yes: (text, not yes))(*both("btts", "Both sides scored")))

    parlay(fav, "O2.5", True, f"{f} win a match with goals in it: 2-1, 3-0 and 3-1 all count.",
           both("over", "There were three or more goals"))
    parlay(fav, "BTTS", True, f"{f} win but {d} get one, like 2-1 or 3-1.", both("btts", "Both sides scored"))
    parlay("O2.5", "BTTS", True, "An open game, whoever wins. A 3-0 has the goals but still loses.",
           both("btts", "Both sides scored"))
    parlay(fav, "U3.5", False, f"{f} win without a goal fest: 1-0, 2-0, 2-1 and 3-0 all count.")
    parlay(fav, "NOBTTS", False, f"{f} win and {d} don't score, like 1-0 or 2-0.",
           recent(f, "clean", "kept a clean sheet"))
    parlay("D", "U2.5", False, f"Only 0-0 and 1-1 win, but that's {_chance(grid, 'D+U2.5') / p['D']:.0%} of the draws here.")
    return out


def matches(div: str) -> list[dict]:
    """Upcoming matches in a league, soonest first."""
    fx = data.load_fixtures([div])
    return [] if fx.empty else fx.sort_values(["date", "time"]).to_dict("records")


def for_match(fixture: dict) -> list[Angle]:
    history = data.load_history(fixture["div"], data.recent_seasons(2))
    return angles(fixture, pipeline.ratings_for(fixture["div"]), history)


def find(div: str, team: str) -> dict:
    """A team's next match."""
    for m in matches(div):
        if team.casefold() in (m["home"].casefold(), m["away"].casefold()):
            return m
    raise ValueError(f"No upcoming match for {team} in {config.LEAGUES.get(div, div)}. "
                     "Names must match the scan exactly.")
