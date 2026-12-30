from football_agent import highlightly, history, matchdata, matchup
from tests.test_lineups import club_data, name, xi  # noqa: F401


def meeting(d):
    """Two teams that have met, newest meeting last."""
    m = d["matches"].sort_values("date", kind="stable")
    g = m.iloc[-1]
    both = {g["home"], g["away"]}
    return g, m[[{h, a} == both for h, a in zip(m["home"], m["away"])]]


def test_meetings_and_last_10_match_the_results(club_data):
    g, met = meeting(club_data)
    r = history.report("E0", g["home"], g["away"])
    assert len(r["meetings"]) == min(10, len(met))
    assert r["meetings"][0]["score"] == f"{g['hg']}-{g['ag']}" and r["meetings"][0]["date"] == str(g["date"].date())
    for t in (g["home"], g["away"]):
        last = r["teams"][t]["last_10"]
        assert len(last) == 10 and [v["date"] for v in last] == sorted((v["date"] for v in last), reverse=True)
        assert all(v["same_as_today"] >= 10 for v in last)  # only the star ever changes
        k = r["teams"][t]
        assert k["with_a_similar_xi"]["matches"] + k["with_a_different_xi"]["matches"] == 10
    assert "PAST MEETINGS" in history.describe(r)


def test_likely_result_follows_the_chances_not_the_score():
    assert history.likely(2.5, 0.5)["result"] == "win"
    assert history.likely(0.4, 1.9)["result"] == "loss"


def test_no_odds_are_read(club_data, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("read the odds")
    monkeypatch.setattr(matchup.data, "load_fixtures", boom)
    p = history.report("E0", "T9", "T0")["model_only"]
    assert abs(p["p_home"] + p["p_draw"] + p["p_away"] - 1) < 1e-9


def cut_off(d, monkeypatch, days):
    """Lineup data that stops some days before the results do."""
    keep = d["matches"][d["matches"]["date"] <= d["matches"]["date"].max() - history.pd.Timedelta(days=days)]
    old = {k: v[v["match_id"].isin(keep["match_id"])] for k, v in d.items()}
    monkeypatch.setattr(matchdata, "load", lambda div: old)
    matchup._state.cache_clear()


def test_new_matches_without_lineups_are_shown_as_unknown(club_data, monkeypatch):
    cut_off(club_data, monkeypatch, 22)
    r = history.report("E0", "T9", "T0")
    last = r["teams"]["T9"]["last_10"]
    assert not last[0]["lineup_known"] and last[-1]["lineup_known"]
    assert last[0]["xg_estimated"] and last[0]["same_as_today"] is None
    assert r["teams"]["T9"]["regulars_from_matches"] == 10
    assert "?" in history.describe(r)


def test_highlightly_fills_the_gap_once(club_data, monkeypatch):
    cut_off(club_data, monkeypatch, 22)
    asked = []

    def scores(div, day):
        asked.append(day)
        g = club_data["matches"]
        g = g[g["date"] == history.pd.Timestamp(day.date())]
        return [{"home": h, "away": a, "match_id": (h, a)} for h, a in zip(g["home"], g["away"])]
    monkeypatch.setattr(highlightly, "enabled", lambda: True)
    monkeypatch.setattr(highlightly, "match_on", lambda div, team: None)
    monkeypatch.setattr(highlightly, "scores", scores)
    monkeypatch.setattr(highlightly, "lineup", lambda m: {s: [(n, "") for n in xi(m[s], without=11)] for s in ("home", "away")})
    r = history.report("E0", "T9", "T0")
    assert r["teams"]["T9"]["lineups_known"] == 10 and r["teams"]["T9"]["last_10"][0]["same_as_today"] >= 10
    n = len(asked)
    assert n and history.report("E0", "T9", "T0") and len(asked) == n


def test_request_limit_is_not_fatal(club_data, monkeypatch):
    cut_off(club_data, monkeypatch, 22)

    def limit(*a, **k):
        raise RuntimeError("the request limit is used up")
    monkeypatch.setattr(highlightly, "enabled", lambda: True)
    monkeypatch.setattr(highlightly, "match_on", lambda div, team: None)
    monkeypatch.setattr(highlightly, "scores", limit)
    assert history.report("E0", "T9", "T0")["teams"]["T9"]["last_10"][0]["lineup_known"] is False
