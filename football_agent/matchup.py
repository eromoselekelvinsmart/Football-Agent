"""One match, before and after the lineups: which result is likeliest, and which odds look good.

Those are two different questions. The likeliest result often has poor odds, and good odds are
often on something that probably won't happen. So the answer keeps them apart.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import date
from functools import lru_cache

import pandas as pd

from . import config, data, highlightly, lineups, markets, matchdata, model, pipeline, review, teams


@lru_cache(maxsize=8)
def _state(div: str, today: date):
    d = matchdata.load(div)
    hist, rows = lineups.replay(d)
    return d, hist, rows, lineups.player_effects(rows, d["matches"]["date"].max() + pd.Timedelta(days=1))


def state(div: str):
    """(data, history, rows, effects) for a league, worked out once a day."""
    return _state(div, date.today())


def known_team(d: dict, team: str) -> str:
    """The team's name as we spell it."""
    known = set(d["matches"]["home"]) | set(d["matches"]["away"])
    name = team if team in known else teams.standard_name(team)
    if name not in known:
        raise ValueError(f"Unknown team: {team}. Known teams: {', '.join(sorted(known))}")
    return name


def _lately(hist: lineups.History, team: str) -> set:
    """Who started at least one of the last 10 matches. Leaves out players who have been sold."""
    return {p for _, xi in hist.past[team][-10:] for p in xi}


def usual_xi(hist: lineups.History, team: str, day: int, out: set = frozenset()) -> list:
    """The most regular starters who are available. A missing player is replaced from his own position."""
    share = {p: s for p, s in hist.usual(team, day).items() if p in _lately(hist, team)}
    ranked = sorted(share, key=share.get, reverse=True)
    group = lambda p: hist.group.get(p, "midfielder")
    keeper = [p for p in ranked if group(p) == "goalkeeper"]
    shape = {"goalkeeper": 1}
    for p in [p for p in ranked if group(p) != "goalkeeper"][:10]:
        shape[group(p)] = shape.get(group(p), 0) + 1
    xi = [p for g, n in shape.items() for p in [q for q in (keeper if g == "goalkeeper" else ranked)
                                                if group(q) == g and q not in out][:n]]
    spare = [p for p in ranked if p not in out and p not in xi and group(p) != "goalkeeper"]
    return xi + spare[:11 - len(xi)]


def _ids(names: list, squad: dict, hist: lineups.History, side: str) -> tuple[list, list[str]]:
    """Player ids for a list of (name, position). Someone we've never seen counts as average for his position."""
    ids, unknown = [], []
    for name, position in names:
        p = lineups.find_player(name, squad)
        if p is None:
            p = f"new:{side}:{name}"
            if position in lineups.TYPICAL:
                hist.group[p] = position
            unknown.append(name)
        ids.append(p)
    if len(set(ids)) != len(ids):
        raise ValueError(f"The same player is in the {side} XI twice.")
    return ids, unknown


def choose_xis(div: str, home: str, away: str, home_xi: list[str] | None = None, away_xi: list[str] | None = None,
               out: list[str] = ()) -> dict:
    """Which 22 players to look at, and where that came from. See report() for the order."""
    d, hist, rows, effects = state(div)
    home, away = known_team(d, home), known_team(d, away)
    if home == away:
        raise ValueError("Pick two different teams.")
    if (home_xi is None) != (away_xi is None):
        raise ValueError("Give both XIs or neither.")
    if out and home_xi is not None:
        raise ValueError("Use `out` for a what-if, or give the real XIs, not both.")
    source, names = "usual", None
    if home_xi is not None:
        source, names = "typed in", {"home": [(n, "") for n in home_xi], "away": [(n, "") for n in away_xi]}
        for side, xi in names.items():
            if len(xi) != 11:
                raise ValueError(f"The {side} XI has {len(xi)} names, not 11.")
    elif not out and highlightly.enabled() and div in highlightly.LEAGUES:
        match = highlightly.match_on(div, home)
        if match and match["away"] == away and (official := highlightly.lineup(match)):
            source, names = "official", official

    day = lineups._day(date.today())
    squads = {"home": lineups.squad(d, home), "away": lineups.squad(d, away)}
    unknown: list[str] = []
    if names:
        xis = {}
        for side in ("home", "away"):
            xis[side], new = _ids(names[side], squads[side], hist, side)
            unknown += new
            if len(new) > 5:
                raise ValueError(f"Only recognised {11 - len(new)} of the {side} XI. Not matched: {', '.join(new)}. "
                                 "Check the spelling and that home and away are the right way round.")
    else:
        absent = set()
        for name in out:
            hits = {p for s in squads.values() if (p := lineups.find_player(name, s)) is not None}
            if len(hits) != 1:
                raise ValueError(f"Can't tell which player \"{name}\" is. Use his full name.")
            absent |= hits
        xis = {side: usual_xi(hist, team, day, absent) for side, team in (("home", home), ("away", away))}
        if out:
            source = "usual, without " + ", ".join(out)
    return {"home": home, "away": away, "source": source, "xis": xis, "unknown": unknown, "names": squads["home"] | squads["away"]}


def report(div: str, home: str, away: str, home_xi: list[str] | None = None, away_xi: list[str] | None = None,
           out: list[str] = (), bankroll: float = config.STARTING_BANKROLL,
           with_odds: bool = True) -> dict:
    """The match with and without lineup knowledge.

    XIs come from, in order: the ones passed in, the official ones on Highlightly (with a key, on
    match day), or each side's usual XI without the players named in `out`.
    """
    d, hist, rows, effects = state(div)
    chosen = choose_xis(div, home, away, home_xi, away_xi, out)
    home, away, source, xis, unknown = (chosen[k] for k in ("home", "away", "source", "xis", "unknown"))
    ratings = pipeline.ratings_for(div)
    for team in (home, away):
        if team not in ratings.attack:
            raise ValueError(f"No recent results for {team}, so there is nothing to predict from.")
    day = lineups._day(date.today())
    f = {side: hist.features(team, xis[side], day) for side, team in (("home", home), ("away", away))}
    if not all(f.values()):
        raise ValueError("Not enough past lineups for one of these teams.")
    if source.startswith("usual"):
        # Compare with the usual XI at full strength, so that only the named absences count.
        base = {side: hist.features(team, usual_xi(hist, team, day), day) for side, team in (("home", home), ("away", away))}
        zero = lineups.multipliers(base["home"], base["away"], effects)
    else:
        zero = (1.0, 1.0)
    lh, la = ratings.expected_goals(home, away)
    up = [m / z for m, z in zip(lineups.multipliers(f["home"], f["away"], effects), zero)]
    after = {"home": home, "away": away, **model.outcome_probs(lh * up[0], la * up[1], ratings.rho)}
    before = {"home": home, "away": away, **model.outcome_probs(lh, la, ratings.rho)}

    names_of = chosen["names"]
    changes = {side: _changes(hist, team, xis[side], day, effects, names_of)
               for side, team in (("home", home), ("away", away))} if source != "usual" else {"home": [], "away": []}
    picks = _picks(div, home, away, after, bankroll) if with_odds else pd.DataFrame()
    return {"league": div, "home": home, "away": away, "lineups": source,
            "xi": {s: [names_of.get(p, str(p).split(":")[-1]) for p in xi] for s, xi in xis.items()},
            "not_recognised": unknown, "before": before, "after": after,
            "goals_change": {"home": round(up[0] - 1, 3), "away": round(up[1] - 1, 3)}, "changes": changes,
            "likeliest": _likeliest(after, picks), "picks": picks,
            "player_data_until": str(d["matches"]["date"].max().date())}


def _changes(hist, team, xi, day, effects, names) -> list[dict]:
    """Regulars who are not starting, with what usually happens to the team's numbers without them."""
    score, concede = effects
    gone = [(s, p) for p, s in hist.usual(team, day).items() if s >= 0.4 and p not in xi and p in _lately(hist, team)]
    return [{"player": names.get(p, "?"), "position": hist.group.get(p), "usually_starts": round(s, 2),
             "own_xg_xa_per90": round(hist.per90(p, day), 2),
             "team_xg_without_him": round(-score.get(p, 0.0), 3),
             "conceded_without_him": round(-concede.get(p, 0.0), 3)}
            for s, p in sorted(gone, key=lambda x: -x[0]) if p in names]


def _picks(div: str, home: str, away: str, pred: dict, bankroll: float) -> pd.DataFrame:
    """Every selection for the match with odds and EV. Empty when there are no odds for it."""
    fx = data.load_fixtures([div])
    if not fx.empty:
        fx = fx[(fx["home"] == home) & (fx["away"] == away)]
    if fx.empty:
        return pd.DataFrame()
    row = fx.iloc[0]
    return pd.DataFrame([{"date": row["date"].date(), "time": row.get("time"), "div": div, "home": home, "away": away,
                          "xg_home": pred["xg_home"], "xg_away": pred["xg_away"], **c}
                         for c in markets.evaluate(row, pred, bankroll)])


def _likeliest(pred: dict, picks: pd.DataFrame) -> dict:
    """The result with the best chance. With odds, the blend with the market, which is the better forecast."""
    p = {"H": pred["p_home"], "D": pred["p_draw"], "A": pred["p_away"]}
    if not picks.empty:
        p |= {r.selection: r.p for r in picks[picks["market"] == "1X2"].itertuples()}
    best = max(p, key=p.get)
    return {"selection": best, "chance": round(float(p[best]), 3), "source": "model only" if picks.empty else "blended with the odds"}


def queue(con: sqlite3.Connection, r: dict) -> list[dict]:
    """Queue this match's value picks for a person. Only with the real XIs, never a what-if."""
    if r["lineups"] not in ("official", "typed in"):
        raise ValueError("Not queued: these aren't the real lineups yet. Try again once they're out, or type them in "
                         "with --home-xi and --away-xi.")
    queued, skipped = review.queue_value(con, r["picks"], reasons(r))
    for line in skipped:
        print(f"note: skipped {line}", file=sys.stderr)
    return queued


def reasons(r: dict) -> str:
    """One line for the review desk."""
    out = [f"{c['player']} ({r[side]})" for side in ("home", "away") for c in r["changes"][side][:4]]
    g = r["goals_change"]
    return (f"Lineups ({r['lineups']}): {r['home']} goals {g['home']:+.0%}, {r['away']} goals {g['away']:+.0%}. "
            f"Regulars not starting: {', '.join(out) or 'none'}. "
            "The odds usually absorb the lineups quickly, so check the price before you approve.")


def describe(r: dict) -> str:
    """The report as text for the terminal."""
    names = {"H": f"{r['home']} win", "D": "draw", "A": f"{r['away']} win", "Over": "over 2.5 goals", "Under": "under 2.5 goals"}
    b, a, g = r["before"], r["after"], r["goals_change"]
    lines = [f"{r['home']} v {r['away']}   lineups: {r['lineups']}" + (" (the real ones aren't out yet)" if r["lineups"] == "usual" else ""), "",
             f"{'':<24}{'team model':>12}{'with XIs':>12}"]
    for label, k in ((names["H"], "p_home"), ("draw", "p_draw"), (names["A"], "p_away"), ("over 2.5 goals", "p_over")):
        lines.append(f"{label:<24}{b[k]:>12.0%}{a[k]:>12.0%}")
    lines.append(f"{'expected goals':<24}{str(b['xg_home']) + '-' + str(b['xg_away']):>12}{str(a['xg_home']) + '-' + str(a['xg_away']):>12}")
    lines.append(f"The XIs change {r['home']}'s goals by {g['home']:+.0%} and {r['away']}'s by {g['away']:+.0%}.")
    for side in ("home", "away"):
        if r["changes"][side]:
            lines += ["", f"{r[side]} regulars not starting (cautious estimate of the team without each one; the prediction counts part of it):"]
        for c in r["changes"][side]:
            lines.append(f"  {c['player']:<26}{c['position'] or '':<12}starts {c['usually_starts']:.0%}   "
                         f"team xG {c['team_xg_without_him']:+.0%}   conceded {c['conceded_without_him']:+.0%}")
    if r["not_recognised"]:
        lines.append(f"\nNo record of, so counted as average: {', '.join(r['not_recognised'])}")
    m = r["likeliest"]
    lines += ["", f"MOST LIKELY  {names[m['selection']]}, {m['chance']:.0%} ({m['source']})"]
    picks = r["picks"]
    if picks.empty:
        lines.append("BETTER ODDS  no odds found for this match")
    else:
        value = picks[picks["value"] & (picks["stake"] > 0)].sort_values("ev", ascending=False)
        for v in value.itertuples():
            lines.append(f"BETTER ODDS  {names[v.selection]} at {v.odds}: we say {v.p:.0%}, EV {v.ev:+.1%}, stake {v.stake}")
        if value.empty:
            top = picks.sort_values("ev", ascending=False).iloc[0]
            lines.append(f"BETTER ODDS  none pass the rules. Closest: {names[top['selection']]} at {top['odds']}, EV {top['ev']:+.1%}")
    lines.append(f"\nPlayer records run to {r['player_data_until']}.")
    return "\n".join(lines)
