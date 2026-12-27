"""How much does today's XI change the match?

The team model rates a club by its past results, so it already "assumes" the XI
that usually played. This module measures how today's XI differs from that usual
XI, and moves the expected goals up or down. Five things are compared:

    attack     the starters' own xG + xA per 90, against the usual XI's
    with/without  how the team's xG has moved when each player started or didn't
    missing    how many of the regulars are not starting
    solidity   how the xG conceded has moved when each player started or didn't
    back line  how many of the usual goalkeeper and defenders are not starting

One player's record rests on few matches, so every number is pulled hard toward
"no effect" until there is enough evidence. WEIGHTS were fitted on 2023-24 and
earlier, then checked on later seasons: see the results log in OBJECTIVES.md.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import matchdata, model

WEIGHTS = {"attack": 0.37, "with_without": 0.19, "missing": -0.19, "solidity": 0.30, "back_line": 0.14}
XG_SHARE = 0.7  # what a team "scored" = 70% xG + 30% goals: xG is the steadier of the two
USUAL_HALF_LIFE = 300.0  # days; the same as the team model, so both describe the same past
OUTPUT_HALF_LIFE = 400.0
EFFECT_HALF_LIFE = 600.0
NORMAL_MISSING, NORMAL_BACK = 0.23, 0.20  # everyday rotation, which the team ratings already contain
RIDGE = 40.0  # higher = trust one player's with/without record less
TYPICAL = {"goalkeeper": 0.005, "defender": 0.075, "midfielder": 0.20, "forward": 0.42}  # xG + xA per 90
BACK = ("goalkeeper", "defender")
MIN_MATCHES = 5
DAY0 = pd.Timestamp("2015-01-01")


def _day(d) -> int:
    return (pd.Timestamp(d) - DAY0).days


@dataclass
class History:
    """Everything known before a match. Read it with features(), then add() the match."""

    group: dict = field(default_factory=dict)
    past: dict = field(default_factory=lambda: defaultdict(list))  # team -> [(day, starters)]
    output: dict = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0, 0]))  # player -> xG+xA, 90s, day

    def per90(self, player, day: int) -> float:
        """xG + xA per 90, pulled toward what is typical for the position."""
        made, nineties, last = self.output[player] if player in self.output else (0.0, 0.0, day)
        fade = 0.5 ** ((day - last) / OUTPUT_HALF_LIFE)
        return (made * fade + 10 * TYPICAL.get(self.group.get(player), 0.15)) / (nineties * fade + 10)

    def usual(self, team: str, day: int) -> dict:
        """player -> share of recent matches he started, newer matches counting more."""
        share, total = defaultdict(float), 0.0
        for d, xi in self.past[team][-110:]:
            w = 0.5 ** ((day - d) / USUAL_HALF_LIFE)
            total += w
            for p in xi:
                share[p] += w
        return {p: s / total for p, s in share.items()}

    def features(self, team: str, xi: list, day: int) -> dict | None:
        if len(xi) != 11 or len(self.past[team]) < MIN_MATCHES:
            return None
        usual = self.usual(team, day)

        def missing(n: int, pool: list) -> float:
            best = sum(sorted((usual[p] for p in pool), reverse=True)[:n])
            return 1 - sum(usual.get(p, 0.0) for p in xi if p in pool) / best if best else 0.0

        back = [p for p in usual if self.group.get(p) in BACK]
        return {"attack": float(np.log(sum(self.per90(p, day) for p in xi)
                                       / sum(s * self.per90(p, day) for p, s in usual.items()))),
                "missing": missing(11, list(usual)),
                "back_line": missing(sum(self.group.get(p) in BACK for p in xi), back),
                "change": {p: (p in xi) - usual.get(p, 0.0) for p in set(usual) | set(xi)}}

    def add(self, day: int, sides: dict[str, pd.DataFrame]) -> None:
        for team, apps in sides.items():
            starters = apps[apps["started"] == 1]
            self.group.update({p: g for p, g in zip(starters["player_id"], starters["grp"]) if isinstance(g, str)})
            self.past[team].append((day, frozenset(starters["player_id"])))
            for p, mins, xg, xa in zip(apps["player_id"], apps["minutes"], apps["xg"], apps["xa"]):
                if np.isfinite(xg) and np.isfinite(mins):
                    made, nineties, last = self.output[p]
                    fade = 0.5 ** ((day - last) / OUTPUT_HALF_LIFE)
                    self.output[p] = [made * fade + xg + xa, nineties * fade + mins / 90, day]


def replay(data: dict[str, pd.DataFrame]) -> tuple[History, pd.DataFrame]:
    """Walk through the past in order. Returns the final history and one row per team per match,
    whose features only use earlier matches."""
    hist, rows = History(), []
    sides_of = {k: g for k, g in data["apps"].groupby(["match_id", "team"])}
    expected = _expected(data["matches"])
    # A whole day is read before any of it is added, so same-day matches can't leak into each other.
    for date_, games in data["matches"].groupby("date"):
        day, done = _day(date_), []
        for m in games.itertuples():
            sides = {t: sides_of[(m.match_id, t)] for t in (m.home, m.away) if (m.match_id, t) in sides_of}
            done.append(sides)
            lam = expected.get(m.match_id, (np.nan, np.nan))
            made = [g if np.isnan(x) else XG_SHARE * x + (1 - XG_SHARE) * g for x, g in ((m.hx, m.hg), (m.ax, m.ag))]
            for team, i in ((m.home, 0), (m.away, 1)):
                if team not in sides:
                    continue
                apps = sides[team]
                starters = apps[apps["started"] == 1]
                hist.group.update({p: g for p, g in zip(starters["player_id"], starters["grp"]) if isinstance(g, str)})
                f = hist.features(team, list(starters["player_id"]), day)
                rows.append({"match_id": m.match_id, "date": date_, "day": day, "team": team, "home": i == 0,
                             "exp_for": lam[i], "exp_against": lam[1 - i], "for_": made[i], "against": made[1 - i],
                             **(f or {"attack": np.nan, "missing": np.nan, "back_line": np.nan, "change": {}})})
        for sides in done:
            hist.add(day, sides)
    return hist, pd.DataFrame(rows)


def _expected(matches: pd.DataFrame) -> dict:
    """match_id -> (home, away) goals the team model expected, fitted week by week on the past."""
    m = matches.assign(hst=matches["hx"].fillna(matches["hg"]) + 0.001, ast=matches["ax"].fillna(matches["ag"]) + 0.001)
    out = {}
    for week, games in m.groupby(m["date"].dt.to_period("W-MON")):
        past = m[(m["date"] < week.start_time) & (m["date"] > week.start_time - pd.Timedelta(days=1100))]
        if len(past) >= 100:
            r = model.fit(past, as_of=week.start_time, shots_weight=XG_SHARE, iterations=60)
            out |= {g.match_id: r.expected_goals(g.home, g.away) for g in games.itertuples()}
    return out


def player_effects(rows: pd.DataFrame, as_of) -> tuple[dict, dict]:
    """player -> effect of starting on the team's xG, and on the xG it concedes (0.10 = 10% more).

    A ridge regression on "did he start, compared with usual" against "did the team do better than
    the team model expected". It shares the credit between players who miss the same matches.
    """
    r = rows[(rows["date"] < pd.Timestamp(as_of)) & rows["exp_for"].notna() & rows["attack"].notna()]
    if len(r) < 200:
        return {}, {}
    a, players, x = [], [], []
    for i, change in enumerate(r["change"]):
        for p, v in change.items():
            if abs(v) > 0.03:
                a.append(i), players.append(p), x.append(v)
    ids, b = np.unique(players, return_inverse=True)
    a, x = np.array(a), np.array(x)
    fade = 0.5 ** ((_day(as_of) - r["day"].to_numpy()) / EFFECT_HALF_LIFE)
    out = []
    for got, exp in (("for_", "exp_for"), ("against", "exp_against")):
        w = fade * r[exp].to_numpy()
        y = (r[got] / r[exp] - 1).clip(-1, 3).to_numpy()
        out.append(dict(zip(ids.tolist(), _ridge(a, b, x, w, y, len(r), len(ids)))))
    return out[0], out[1]


def _ridge(a, b, x, w, y, n, k) -> np.ndarray:
    """Solve (X'WX + RIDGE) beta = X'Wy by conjugate gradients, with X given as (row a, column b, value x)."""
    def apply(v):
        return np.bincount(b, x * (w * np.bincount(a, x * v[b], n))[a], k) + RIDGE * v

    beta = np.zeros(k)
    res = np.bincount(b, x * (w * y)[a], k)
    step, rr = res.copy(), res @ res
    for _ in range(100):
        if rr < 1e-10:
            break
        q = apply(step)
        alpha = rr / (step @ q)
        beta += alpha * step
        res -= alpha * q
        rr, old = res @ res, rr
        step = res + rr / old * step
    return beta


def multipliers(home: dict, away: dict, effects: tuple[dict, dict]) -> tuple[float, float]:
    """What to multiply (home, away) expected goals by, given both sides' features()."""
    def one(own, opp):
        s = shift_parts(own, opp, effects)
        return float(np.exp(sum(s.values())))
    return one(home, away), one(away, home)


def shift_parts(own: dict, opp: dict, effects: tuple[dict, dict]) -> dict[str, float]:
    """The pieces of log(multiplier) for one side's goals: its own XI, then the opponent's defence."""
    score, concede = effects
    return {"attack": WEIGHTS["attack"] * own["attack"],
            "with_without": WEIGHTS["with_without"] * sum(v * score.get(p, 0.0) for p, v in own["change"].items()),
            "missing": WEIGHTS["missing"] * (own["missing"] - NORMAL_MISSING),
            "opp_solidity": WEIGHTS["solidity"] * sum(v * concede.get(p, 0.0) for p, v in opp["change"].items()),
            "opp_back_line": WEIGHTS["back_line"] * (opp["back_line"] - NORMAL_BACK)}


# --- matching names -------------------------------------------------------------------------

def _plain(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name.translate(str.maketrans("øØłŁđĐıß", "oOlLdDis")))
    return " ".join(re.findall(r"[a-z]+", plain.encode("ascii", "ignore").decode().lower().replace("'", "")))


def find_player(name: str, squad: dict) -> int | None:
    """The id of the one player in squad {id: name} this must be, or None. Never a guess between two."""
    want = _plain(name).split()
    if not want:
        return None
    known = {p: _plain(n).split() for p, n in squad.items()}
    tests = (lambda k: k == want,
             lambda k: set(want) <= set(k) or (len(k) > 1 and set(k) <= set(want)),
             lambda k: bool(k) and k[-1] == want[-1] and k[0][0] == want[0][0])
    for test in tests:
        hits = [p for p, k in known.items() if test(k)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None
    return None


def squad(data: dict[str, pd.DataFrame], team: str, days: int = 400) -> dict:
    """{player id: name} of everyone who played for a team lately."""
    m = data["matches"]
    recent = set(m.loc[m["date"] > m["date"].max() - pd.Timedelta(days=days), "match_id"])
    a = data["apps"]
    a = a[(a["team"] == team) & a["match_id"].isin(recent)]
    return dict(zip(a["player_id"].tolist(), a["name"]))


# --- answers to "what happens when he starts?" ------------------------------------------------

def player_report(data: dict, rows: pd.DataFrame, team: str, player: int) -> dict:
    """A team's record when a player starts, comes on, or doesn't play, during his time there."""
    a = data["apps"]
    his = a[(a["player_id"] == player) & (a["team"] == team)].set_index("match_id")
    t = rows[rows["team"] == team].set_index("match_id")
    span = t.loc[t.index.isin(his.index), "date"]
    t = t[(t["date"] >= span.min()) & (t["date"] <= span.max() + pd.Timedelta(days=60))]
    role = pd.Series("not used", index=t.index)
    role[t.index.isin(his.index[his["started"] == 1])] = "starts"
    role[t.index.isin(his.index[his["started"] == 0])] = "comes on"
    out = {}
    for r in ("starts", "comes on", "not used"):
        g = t[role == r]
        mine = his[his.index.isin(g.index) & his["xg"].notna()]
        fair = g.dropna(subset=["exp_for"])
        out[r] = {"matches": len(g), "team_xg": _mean(g["for_"]), "conceded_xg": _mean(g["against"]),
                  # Against the opponents they actually faced: +10% = 10% more than the team model expected.
                  "team_xg_vs_expected": _ratio(fair["for_"], fair["exp_for"]),
                  "conceded_vs_expected": _ratio(fair["against"], fair["exp_against"]),
                  "own_xg_xa_per90": round(float((mine["xg"] + mine["xa"]).sum() / mine["minutes"].sum() * 90), 2)
                  if mine["minutes"].sum() else None}
    on = _on_pitch(data, his, team, set(t.index))
    score, concede = player_effects(rows, rows["date"].max() + pd.Timedelta(days=1))
    return {"by_role": out, "on_pitch": on, "model_effect_scored": round(score.get(player, 0.0), 3),
            "model_effect_conceded": round(concede.get(player, 0.0), 3)}


def _mean(s: pd.Series) -> float | None:
    return round(float(s.mean()), 2) if len(s) else None


def _ratio(got: pd.Series, exp: pd.Series) -> float | None:
    return round(float(got.sum() / exp.sum() - 1), 3) if len(got) else None


def _on_pitch(data: dict, his: pd.DataFrame, team: str, span: set) -> dict:
    """Team xG per 90 for and against while he is on the pitch, and while he isn't."""
    s = data["shots"]
    s = s[s["match_id"].isin(span)]
    apps = his[["minute_on", "minute_off"]].assign(minute_off=his["minute_off"].fillna(999))
    j = s.join(apps, on="match_id")
    on = (j["minute"] >= j["minute_on"]) & (j["minute"] <= j["minute_off"])
    tracked = set(s["match_id"])
    mins_on = his.loc[his.index.isin(tracked), "minutes"].sum()
    mins_off = 90 * len(tracked) - mins_on
    mine = j["team"] == team
    return {label: {"minutes": int(mins), "xg_per90": round(float(j.loc[mine & k, "xg"].sum() / mins * 90), 2),
                    "conceded_xg_per90": round(float(j.loc[~mine & k, "xg"].sum() / mins * 90), 2)}
            for label, k, mins in (("on", on, mins_on), ("off", ~on, mins_off)) if mins >= 90}


def back_line_report(data: dict, rows: pd.DataFrame, team: str, top: int = 6, days: int = 500) -> list[dict]:
    """What a team concedes behind each set of starting defenders, most used first."""
    a = data["apps"]
    t = rows[(rows["team"] == team) & (rows["date"] > rows["date"].max() - pd.Timedelta(days=days))].set_index("match_id")
    a = a[(a["team"] == team) & (a["started"] == 1) & (a["grp"] == "defender") & a["match_id"].isin(t.index)]
    line = a.sort_values("name").groupby("match_id")["name"].agg(", ".join)
    out = []
    for names, ids in line.groupby(line).groups.items():
        g = t.loc[ids]
        fair = g.dropna(subset=["exp_against"])
        goals = data["matches"].set_index("match_id").loc[ids]
        conceded = np.where(goals["home"] == team, goals["ag"], goals["hg"])
        out.append({"back_line": names, "matches": len(g), "goals_conceded": round(float(conceded.mean()), 2),
                    "conceded_xg": _mean(g["against"]),
                    "conceded_vs_expected": _ratio(fair["against"], fair["exp_against"])})
    return sorted(out, key=lambda r: -r["matches"])[:top]
