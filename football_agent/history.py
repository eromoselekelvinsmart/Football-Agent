"""What the football says, with no betting site involved: past meetings and the last 10 matches.

For a coming match this looks at
    * the past meetings of the two teams: who started, what happened, and what was most likely
      to happen given the chances each side had (xG);
    * each team's last 10 league matches, the same way;
and compares every XI with the one expected today.

We tested mixing this into the forecast and it didn't help: past meetings and recent form are
already inside the team ratings (see OBJECTIVES.md). So it's shown beside the forecast, as
background for the person deciding, and doesn't change a chance, an EV or a stake.
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import config, data, highlightly, lineups, matchup, model, pipeline

LAST = 10
SAME_XI = 8  # this many of today's starters or more counts as "a similar XI"
MAX_LOOKUPS = 40  # Highlightly's free plan has 100 requests a day; leave most of them for match day


def likely(xg_for: float, xg_against: float) -> dict:
    """What usually happens in a match with these chances, from one team's side."""
    p = model.outcome_probs(max(xg_for, 0.05), max(xg_against, 0.05), 0.0)
    chance = {"win": p["p_home"], "draw": p["p_draw"], "loss": p["p_away"]}
    best = max(chance, key=chance.get)
    return {"result": best, "chance": round(chance[best], 2)}


def _result(gf: float, ga: float) -> str:
    return "win" if gf > ga else "draw" if gf == ga else "loss"


def _games(div: str, d: dict) -> pd.DataFrame:
    """Every league match we know, newest last. The results file fills in matches the lineup data doesn't have yet.

    Where there is no xG, it is estimated from shots on target (`estimated`).
    """
    known = d["matches"][["match_id", "date", "home", "away", "hg", "ag", "hx", "ax"]].assign(estimated=False)
    res = data.load_history(div, data.recent_seasons(2))
    conv = (res["hg"].sum() + res["ag"].sum()) / max(res["hst"].sum() + res["ast"].sum(), 1)
    res = res[["date", "home", "away", "hg", "ag"]].assign(hx=conv * res["hst"], ax=conv * res["ast"], match_id=np.nan, estimated=True)
    # The newest matches in the lineup data can be missing their xG too.
    rough = {(g.date, g.home, g.away): (g.hx, g.ax) for g in res.itertuples()}
    for i, g in known[known["hx"].isna()].iterrows():
        if found := rough.get((g["date"], g["home"], g["away"])):
            known.loc[i, ["hx", "ax", "estimated"]] = [*found, True]
    new = res[res["date"] > known["date"].max()]
    return (pd.concat([known, new], ignore_index=True) if len(new) else known).sort_values("date", kind="stable").reset_index(drop=True)


def _recent_lineups(div: str, games: pd.DataFrame) -> dict:
    """XIs of matches too new for the lineup data, from Highlightly. Each is looked up once and kept."""
    path = config.DATA_DIR / "lineups" / div / "recent.json"
    kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    wanted = {f"{g.date.date()}|{g.home}|{g.away}": g for g in games.itertuples()}
    asked, days = 0, {}
    if highlightly.enabled() and div in highlightly.LEAGUES:
        for key, g in wanted.items():
            if key in kept or asked >= MAX_LOOKUPS:
                continue
            try:
                if g.date not in days:
                    # Midday, so that the UK day is right whatever the clock change.
                    days[g.date] = highlightly.scores(div, (g.date + pd.Timedelta(hours=12)).to_pydatetime().replace(tzinfo=highlightly.UK))
                    asked += 1
                found = next((m for m in days[g.date] if (m["home"], m["away"]) == (g.home, g.away)), None)
                xi = highlightly.lineup(found) if found else None
                asked += bool(found)
            except RuntimeError as exc:
                print(f"note: stopped looking up recent lineups: {exc}", file=sys.stderr)
                break
            if xi:
                kept[key] = xi
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
    return {k: kept[k] for k in wanted if k in kept}


class _Lineups:
    """Who started for a team in a match, as player ids. None when we don't know."""

    def __init__(self, div: str, d: dict, games: pd.DataFrame):
        a = d["apps"][d["apps"]["started"] == 1]
        a = a[a["match_id"].isin(games["match_id"])]
        self.known = a.groupby(["match_id", "team"])["player_id"].agg(frozenset).to_dict()
        self.recent = _recent_lineups(div, games[games["match_id"].isna()])
        self.squads = {t: lineups.squad(d, t) for t in set(games["home"]) | set(games["away"]) if self.recent}

    def of(self, g, team: str) -> frozenset | None:
        if not np.isnan(g.match_id):
            return self.known.get((g.match_id, team))
        found = self.recent.get(f"{g.date.date()}|{g.home}|{g.away}")
        if not found:
            return None
        names = [n for n, _ in found["home" if team == g.home else "away"]]
        ids = [lineups.find_player(n, self.squads[team]) for n in names]
        return frozenset(n if p is None else p for n, p in zip(names, ids))


def _view(g, team: str, xis: _Lineups, today: frozenset, names: dict, regulars: set) -> dict:
    """One match from one team's side."""
    at_home = team == g.home
    gf, ga, xf, xa = (g.hg, g.ag, g.hx, g.ax) if at_home else (g.ag, g.hg, g.ax, g.hx)
    xi = xis.of(g, team)
    has_xg = np.isfinite(xf) and np.isfinite(xa)
    return {"date": str(g.date.date()), "opponent": g.away if at_home else g.home, "venue": "home" if at_home else "away",
            "score": f"{int(gf)}-{int(ga)}", "result": _result(gf, ga),
            "xg_for": round(float(xf), 2) if has_xg else None, "xg_against": round(float(xa), 2) if has_xg else None,
            "xg_estimated": bool(g.estimated), "most_likely": likely(xf, xa) if has_xg else None,
            "lineup_known": xi is not None,
            "same_as_today": len(xi & today) if xi is not None else None,
            "current_regulars": len(xi & regulars) if xi is not None else None,
            "todays_starters_then": sorted(names[p] for p in xi & today if p in names) if xi is not None else None}


def _regulars(games: pd.DataFrame, team: str, xis: _Lineups) -> tuple[set, int]:
    """Who started at least half of the last 10 matches with a known lineup, and how many matches that is."""
    seen = [xi for g in games.itertuples() if (xi := xis.of(g, team))][-LAST:]
    count = pd.Series([p for xi in seen for p in xi], dtype=object).value_counts()
    return set(count[count >= len(seen) / 2].index), len(seen)


def _record(views: list[dict]) -> dict:
    """Totals for a set of matches: what happened, and what was most likely."""
    x = [v for v in views if v["most_likely"]]
    happened, expected = (pd.Series(r, dtype=object).value_counts() for r in ([v["result"] for v in views], [v["most_likely"]["result"] for v in x]))
    tally = lambda c: "-".join(str(int(c.get(k, 0))) for k in ("win", "draw", "loss"))
    goals = np.array([[int(n) for n in v["score"].split("-")] for v in views]) if views else np.zeros((0, 2))
    mean = lambda values: round(float(np.mean(values)), 2) if len(values) else None
    return {"matches": len(views), "won_drawn_lost": tally(happened), "most_likely_won_drawn_lost": tally(expected),
            "scored": mean(goals[:, 0]), "conceded": mean(goals[:, 1]),
            "xg_for": mean([v["xg_for"] for v in x]), "xg_against": mean([v["xg_against"] for v in x])}


def report(div: str, home: str, away: str, home_xi: list[str] | None = None, away_xi: list[str] | None = None,
           out: list[str] = ()) -> dict:
    """Past meetings and both teams' last 10 matches, compared with today's XIs. No odds are used."""
    d, *_ = matchup.state(div)
    chosen = matchup.choose_xis(div, home, away, home_xi, away_xi, out)
    home, away, names = chosen["home"], chosen["away"], chosen["names"]
    today = {home: frozenset(chosen["xis"]["home"]), away: frozenset(chosen["xis"]["away"])}
    games = _games(div, d)
    of = {t: games[(games["home"] == t) | (games["away"] == t)] for t in (home, away)}
    met = of[home][(of[home]["home"] == away) | (of[home]["away"] == away)].tail(LAST)
    # Enough of each team's matches to find 10 with a known lineup, even where the newest have none.
    xis = _Lineups(div, d, pd.concat([met, *(t.tail(3 * LAST) for t in of.values())]).drop_duplicates(["date", "home", "away"]))

    teams, regulars = {}, {}
    for t in (home, away):
        regulars[t], seen = _regulars(of[t].tail(3 * LAST), t, xis)
        views = [_view(g, t, xis, today[t], names, regulars[t]) for g in of[t].tail(LAST)[::-1].itertuples()]
        # The newest matches may have no lineup yet, so this goes back until it has 10 that do.
        known = [v for g in of[t].tail(3 * LAST)[::-1].itertuples() if (v := _view(g, t, xis, today[t], names, regulars[t]))["lineup_known"]][:LAST]
        same, other = ([v for v in known if (v["same_as_today"] >= SAME_XI) == yes] for yes in (True, False))
        teams[t] = {"last_10": views, "record": _record(views), "with_a_similar_xi": _record(same),
                    "with_a_different_xi": _record(other), "lineups_known": sum(v["lineup_known"] for v in views),
                    "regulars": sorted(names.get(p, str(p)) for p in regulars[t]), "regulars_from_matches": seen,
                    "known_lineups_from": known[-1]["date"] if known else None, "known_lineups_to": known[0]["date"] if known else None}
    meetings = [{t: _view(g, t, xis, today[t], names, regulars[t]) for t in (home, away)} for g in met[::-1].itertuples()]
    return {"league": div, "home": home, "away": away, "lineups": chosen["source"],
            "meetings": [{**{k: m[home][k] for k in ("date", "score", "result", "xg_for", "xg_against", "xg_estimated", "most_likely")},
                          "played_at": home if m[home]["venue"] == "home" else away,
                          "lineups": {t: {k: m[t][k] for k in ("lineup_known", "same_as_today", "current_regulars", "todays_starters_then")}
                                      for t in (home, away)}} for m in meetings],
            "meetings_record": _record([m[home] for m in meetings]),
            "most_similar_meeting": _most_similar(meetings, home, away), "teams": teams,
            "model_only": _model_only(div, home, away, home_xi, away_xi, out),
            "note": "Scores and results are from the home team's side in meetings, and from each team's own side in last_10. "
                    "Background only: tested, and it did not improve the forecast."}


def _most_similar(meetings: list[dict], home: str, away: str) -> dict | None:
    """The past meeting whose two XIs look most like today's."""
    known = [m for m in meetings if m[home]["lineup_known"] and m[away]["lineup_known"]]
    if not known:
        return None
    best = max(known, key=lambda m: m[home]["same_as_today"] + m[away]["same_as_today"])
    return {"date": best[home]["date"], "score": best[home]["score"], home: best[home]["same_as_today"], away: best[away]["same_as_today"]}


def _model_only(div, home, away, home_xi, away_xi, out) -> dict:
    """The forecast from results, shots and lineups. Nothing from a betting site."""
    r = matchup.report(div, home, away, home_xi, away_xi, out, with_odds=False)
    return {k: r["after"][k] for k in ("p_home", "p_draw", "p_away", "p_over", "xg_home", "xg_away", "likely_scores")}


def describe(r: dict) -> str:
    """The report as text for the terminal."""
    home, away = r["home"], r["away"]
    p = r["model_only"]
    best = max((("p_home", f"{home} win"), ("p_draw", "draw"), ("p_away", f"{away} win")), key=lambda x: p[x[0]])
    lines = [f"{home} v {away}, from the football only (no odds)   lineups: {r['lineups']}", "",
             f"PAST MEETINGS, newest first (scores from {home}'s side)"]
    if not r["meetings"]:
        lines.append("  None in the league in the last five seasons.")
    for m in r["meetings"]:
        lines.append(f"  {m['date']} at {m['played_at']:<15}{m['score']:>5}  {_chances(m)}   same as now: "
                     + ", ".join(f"{t} {_of11(m['lineups'][t]['current_regulars'])}" for t in (home, away)))
    if r["meetings"]:
        lines.append(f"  {home}: {_totals(r['meetings_record'])}")
        lines.append("  \"Same as now\" = how many of that day's XI started at least half of the team's last 10 known lineups.")
        if s := r["most_similar_meeting"]:
            lines.append(f"  Closest to today's XIs: {s['date']} ({s['score']}), with {s[home]} of {home}'s 11 and {s[away]} of {away}'s.")
    for t in (home, away):
        d = r["teams"][t]
        lines += ["", f"{t.upper()}, LAST {len(d['last_10'])}"]
        for v in d["last_10"]:
            lines.append(f"  {v['date']} {'v' if v['venue'] == 'home' else 'at':<2} {v['opponent']:<16}{v['score']:>5}  {_chances(v)}   "
                         f"today's starters: {_of11(v['same_as_today'])}")
        lines.append(f"  All: {_totals(d['record'])}")
        if d["lineups_known"] < len(d["last_10"]):
            lines.append(f"  Lineups known for {d['lineups_known']} of these. A Highlightly key fills in the newest ones. "
                         f"The next lines use the last {d['regulars_from_matches']} known lineups, {d['known_lineups_from']} to {d['known_lineups_to']}:")
        for label, k in ((f"With {SAME_XI} or more of today's XI", "with_a_similar_xi"), ("With fewer", "with_a_different_xi")):
            if d[k]["matches"]:
                lines.append(f"  {label}: {_totals(d[k])}")
    lines += ["", f"MOST LIKELY, FROM THE FOOTBALL ONLY  {best[1]}, {p[best[0]]:.0%}   "
                  f"({home} {p['p_home']:.0%}, draw {p['p_draw']:.0%}, {away} {p['p_away']:.0%}, expected goals {p['xg_home']}-{p['xg_away']})",
              "~ means xG estimated from shots on target. A handful of matches is mostly luck, so read this as background."]
    return "\n".join(lines)


def _of11(n: int | None) -> str:
    return "?" if n is None else f"{n}/11"


def _chances(v: dict) -> str:
    if not v["most_likely"]:
        return f"{'no xG':<34}"
    m = v["most_likely"]
    xg = f"{'~' if v['xg_estimated'] else ''}{v['xg_for']:.1f}-{v['xg_against']:.1f}"
    return f"xG {xg:<9} most likely {m['result']:<4} {m['chance']:.0%}"


def _totals(r: dict) -> str:
    return (f"{r['matches']} played, won-drawn-lost {r['won_drawn_lost']} (most likely {r['most_likely_won_drawn_lost']}), "
            f"goals {r['scored']}-{r['conceded']}, xG {r['xg_for']}-{r['xg_against']}")
