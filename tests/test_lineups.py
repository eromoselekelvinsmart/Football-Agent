import json
from contextlib import closing
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from football_agent import backtest, highlightly, lineups, matchdata, matchup, referees, review
from tests.conftest import TEAMS

GROUPS = ["goalkeeper"] + ["defender"] * 4 + ["midfielder"] * 4 + ["forward"] * 2
# 13 people per club: 11 regulars, a spare forward and a spare defender.
SQUAD = GROUPS + ["forward", "defender"]
FIRST = "Alan Boris Carl Dmitri Emil Franco Goran Hugo Ivan Jonas Karl Luca Marco".split()


def pid(team, i):
    return 100 * TEAMS.index(team) + i


def name(team, i):
    return f"{FIRST[i]} {'Abcdefghij'[TEAMS.index(team)] * 3}son"


def make(matches, star_effect=1.0, seed=1):
    """Lineup data for a list of (date, home, away, hg, ag). Player 10 of every team is a star who misses a third."""
    rng = np.random.default_rng(seed)
    m, a, s = [], [], []
    for i, (day, home, away, hg, ag) in enumerate(matches):
        xg = {}
        for team in (home, away):
            star = rng.random() > 0.33
            xi = [*range(10), 10 if star else 11]
            lam = 1.4 * (star_effect if star else 1.0)
            xg[team] = max(0.05, lam + rng.normal(0, 0.2))
            for p in xi:
                a.append({"match_id": i, "team": team, "player_id": pid(team, p), "name": name(team, p), "started": 1,
                          "grp": SQUAD[p], "minute_on": 0, "minute_off": np.nan, "minutes": 90,
                          "xg": xg[team] if p == xi[-1] else 0.0, "xa": 0.0})
            s.append({"match_id": i, "team": team, "minute": 30, "xg": xg[team]})
        m.append({"match_id": i, "date": day, "home": home, "away": away, "hg": hg, "ag": ag, "hx": xg[home], "ax": xg[away],
                  "referee": "Rita Strict" if i % 2 else "Len Ient", "hf": 11, "af": 11,
                  "hy": 3 if i % 2 else 1, "ay": 3 if i % 2 else 1, "hr": 0, "ar": 0})
    return {"matches": pd.DataFrame(m), "apps": pd.DataFrame(a), "shots": pd.DataFrame(s)}


@pytest.fixture
def club_data(league, monkeypatch):
    """The made-up league from conftest, with lineups to go with its results."""
    from football_agent import data
    hist = data.load_history("E0", data.recent_seasons(2))
    d = make([(r.date, r.home, r.away, r.hg, r.ag) for r in hist.itertuples()], star_effect=1.6)
    monkeypatch.setattr(matchdata, "load", lambda div: d)
    monkeypatch.setattr(highlightly.config, "HIGHLIGHTLY_KEY", "")
    matchup._state.cache_clear(), referees._state.cache_clear()
    yield d
    matchup._state.cache_clear(), referees._state.cache_clear()


def xi(team, without=None):
    return [name(team, i) for i in range(12) if i != without][:11]


def test_replay_never_sees_the_match_itself_or_later(club_data):
    _, rows = lineups.replay(club_data)
    cut = rows["date"].iloc[len(rows) // 2]
    early = {k: v[v["match_id"].isin(club_data["matches"].loc[club_data["matches"]["date"] <= cut, "match_id"])]
             for k, v in club_data.items()}
    _, again = lineups.replay(early)
    both = rows[rows["date"] <= cut].reset_index(drop=True)
    cols = ["attack", "missing", "back_line", "exp_for"]
    pd.testing.assert_frame_equal(both[cols], again[cols].reset_index(drop=True))


def test_star_player_is_found_and_changes_the_forecast(club_data):
    _, rows = lineups.replay(club_data)
    score, _ = lineups.player_effects(rows, rows["date"].max() + timedelta(days=1))
    stars = np.mean([score[pid(t, 10)] for t in TEAMS])
    subs = np.mean([score[pid(t, 11)] for t in TEAMS])
    assert stars > 0.03 > subs
    r = matchup.report("E0", "T9", "T0", out=[name("T9", 10)])
    assert r["goals_change"]["home"] < -0.02 and r["after"]["p_home"] < r["before"]["p_home"]
    assert [c["player"] for c in r["changes"]["home"]] == [name("T9", 10)]


def test_ridge_matches_the_exact_answer():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(60, 5))
    w, y = rng.random(60), rng.normal(size=60)
    a, b = np.indices(X.shape)
    exact = np.linalg.solve((X.T * w) @ X + lineups.RIDGE * np.eye(5), (X.T * w) @ y)
    assert np.allclose(lineups._ridge(a.ravel(), b.ravel(), X.ravel(), w, y, 60, 5), exact)


def test_usual_xi_changes_nothing(club_data):
    r = matchup.report("E0", "T9", "T0")
    assert r["goals_change"] == {"home": 0, "away": 0} and r["lineups"] == "usual"
    assert len(r["xi"]["home"]) == 11


def test_likeliest_and_value_are_separate(club_data):
    r = matchup.report("E0", "T9", "T0", xi("T9"), xi("T0"))
    p = r["picks"][r["picks"]["market"] == "1X2"].set_index("selection")["p"]
    assert r["likeliest"]["selection"] == p.idxmax()
    text = matchup.describe(r)
    assert "MOST LIKELY" in text and "BETTER ODDS" in text


def test_only_real_lineups_can_be_queued(club_data):
    with closing(review.connect()) as con:
        with pytest.raises(ValueError, match="real lineups"):
            matchup.queue(con, matchup.report("E0", "T9", "T0", out=[name("T9", 10)]))
        queued = matchup.queue(con, matchup.report("E0", "T9", "T0", xi("T9"), xi("T0")))
        assert queued and all(q["status"] == "pending" and "Lineups (typed in)" in q["reasoning"] for q in queued)


def test_bad_lineups_are_refused(club_data):
    with pytest.raises(ValueError, match="10 names"):
        matchup.report("E0", "T9", "T0", xi("T9")[:10], xi("T0"))
    with pytest.raises(ValueError, match="right way round"):
        matchup.report("E0", "T9", "T0", xi("T0"), xi("T9"))
    with pytest.raises(ValueError, match="twice"):
        matchup.report("E0", "T9", "T0", xi("T9")[:10] + xi("T9")[:1], xi("T0"))
    with pytest.raises(ValueError, match="Unknown team"):
        matchup.report("E0", "Nobody", "T0")
    r = matchup.report("E0", "T9", "T0", xi("T9")[:10] + ["Brand New Signing"], xi("T0"))
    assert r["not_recognised"] == ["Brand New Signing"]


def test_names_are_matched_but_never_guessed():
    who = {1: "Martin Ødegaard", 2: "Gabriel Magalhães", 3: "Gabriel Jesus", 4: "Bukayo Saka", 5: "João Pedro"}
    assert lineups.find_player("M. Odegaard", who) == 1
    assert lineups.find_player("saka", who) == 4
    assert lineups.find_player("Joao Pedro Junqueira", who) == 5
    assert lineups.find_player("Gabriel", who) is None
    assert lineups.find_player("", who) is None


def test_official_lineup_from_highlightly(club_data, monkeypatch):
    def side(team):
        players = [{"name": n, "number": 1, "position": "Defender"} for n in xi(team, without=10)]
        return {"initialLineup": [players[:1], players[1:]], "substitutes": []}
    answers = {"/lineups/7": {"homeTeam": side("T9"), "awayTeam": side("T0")},
               "/matches/7": [{"referee": {"name": "Strict, Rita"}}]}
    monkeypatch.setattr(highlightly, "_get", lambda path, params=None, max_age=60: answers[path])
    monkeypatch.setattr(highlightly, "enabled", lambda: True)
    match = {"match_id": 7, "home": "T9", "away": "T0"}
    monkeypatch.setattr(highlightly, "match_on", lambda div, team: match)
    assert highlightly.referee(match) == "Rita Strict"
    r = matchup.report("E0", "T9", "T0")
    assert r["lineups"] == "official" and r["goals_change"]["home"] < 0
    answers["/lineups/7"] = {"homeTeam": {"initialLineup": []}, "awayTeam": {"initialLineup": []}}
    assert highlightly.lineup(match) is None
    assert matchup.report("E0", "T9", "T0")["lineups"] == "usual"


def test_player_and_back_line_reports(club_data):
    _, rows = lineups.replay(club_data)
    r = lineups.player_report(club_data, rows, "T9", pid("T9", 10))["by_role"]
    assert r["starts"]["team_xg"] > r["not used"]["team_xg"]
    lines = lineups.back_line_report(club_data, rows, "T9")
    assert lines[0]["back_line"].count(",") == 3 and lines[0]["matches"] > 10


def test_lineup_backtest_uses_only_the_past(club_data):
    from football_agent import config
    out = backtest.run_lineups("E0", config.season_code(), verbose=False)
    assert out["matches"] > 20 and json.dumps(out)
