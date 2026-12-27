"""The promise under test: opinions are counted and labelled, and never touch the numbers or the ledger."""
from contextlib import closing
from pathlib import Path

import pandas as pd
import pytest

from football_agent import angles, ledger, markets, opinions, pipeline, review

PAGE = str(Path(__file__).parents[1] / "dashboard.py")


@pytest.fixture
def match(league):
    return angles.find("E0", "t9")


@pytest.fixture
def bets(match):
    return {b.key: b for b in angles.for_match(match)}


@pytest.fixture
def con(league):
    with closing(opinions.connect()) as c:
        yield c


def test_chances_agree_with_scan(match, bets):
    pred = pipeline.ratings_for("E0").predict("T9", "T0")
    for c in markets.evaluate(match, pred, 1000):
        key = {"Over": "O2.5", "Under": "U2.5"}.get(c["selection"], c["selection"])
        assert bets[key].chance == pytest.approx(c["p"], abs=0.001)


def test_parlays_count_scores_instead_of_multiplying(match, bets):
    grid = angles.score_grid(match, pipeline.ratings_for("E0"))
    by_hand = sum(grid[h, a] for h in range(11) for a in range(11) if h == a and h + a < 2.5)
    assert bets["D+U2.5"].chance == pytest.approx(by_hand, abs=1e-3)
    assert bets["D+U2.5"].chance > bets["D"].chance * bets["U2.5"].chance  # a low-scoring game helps a draw


def test_every_bet_has_a_case_for_and_against(bets):
    assert all(b.why and b.risk and 0 < b.chance < 1 for b in bets.values())
    assert {b.group for b in bets.values()} == {"popular", "overlooked", "parlay"}
    assert {b.popular for b in bets.values() if b.group == "parlay"} == {True, False}


def test_bad_form_is_never_a_reason_to_bet(match):
    lost = pd.DataFrame([{"date": pd.Timestamp("2026-01-01"), "home": t, "away": "X", "hg": 0, "ag": 1}
                         for t in ("T9", "T0") for _ in range(6)])
    b = {x.key: x for x in angles.angles(match, pipeline.ratings_for("E0"), lost)}
    assert "won in 0 of their last 6" in b["H"].risk and "0 of" not in b["H"].why
    assert "0 of" in b["O2.5"].risk and "0 of" in b["U2.5"].why  # quiet games argue for the under


def test_works_without_live_odds(match):
    bare = {k: v for k, v in match.items() if not k.startswith(("odds_", "mid_"))}
    assert all(b.odds is None and b.chance > 0 for b in angles.for_match(bare))


@pytest.mark.parametrize("key, hg, ag, expected", [
    ("H+O2.5", 2, 1, True), ("H+O2.5", 1, 0, False), ("X2", 1, 1, True), ("NOBTTS", 0, 0, True),
    ("D+U2.5", 2, 2, False), ("A+NOBTTS", 0, 2, True)])
def test_winning(key, hg, ag, expected):
    assert angles.won(key, hg, ag) is expected


def test_poll_counts_people_who_agree(con, match, bets):
    for who, choice, reason in [("Ada", "pick", "form"), ("Ben", "pick", "form"), ("Cy", "avoid", "gut")]:
        opinions.save(con, match, bets["H"], who, choice, reason, "hm")
    opinions.save(con, match, bets["H"], " ada ", "pick", "form", "still sure")  # a changed vote, not a second one
    t = opinions.poll(con, match)["H"]
    assert (t["pick"], t["avoid"], t["same_opinion"][("pick", "form")]) == (2, 1, 2)
    s = opinions.suggest(con, match, list(bets.values()))
    assert s["suggestion"] == "T9 win" and s["same_reason"] == 2
    assert s["warning"] == "Opinion based, not stat based"


def test_two_people_are_not_a_poll(con, match, bets):
    for who in ("Ada", "Ben"):
        opinions.save(con, match, bets["H"], who, "pick", "gut")
    assert opinions.suggest(con, match, list(bets.values()))["suggestion"] is None


@pytest.mark.parametrize("bad", [{"person": " "}, {"person": "x" * 31}, {"comment": "x" * 281}, {"reason": "nope"},
                                 {"choice": "maybe"}])
def test_bad_votes_are_refused(con, match, bets, bad):
    vote = {"person": "Ada", "choice": "pick", "reason": "gut", "comment": "", **bad}
    with pytest.raises(ValueError):
        opinions.save(con, match, bets["H"], **vote)


def test_voting_closes_at_kickoff(con, match, bets):
    with pytest.raises(ValueError, match="kick-off"):
        opinions.save(con, {**match, "date": pd.Timestamp("2020-01-01")}, bets["H"], "Ada", "pick", "gut")


def test_it_learns_which_reasons_are_right(con, match, bets):
    # "form" people back the home win, "gut" people back the away win. Home wins again and again.
    for i in range(8):
        opinions.save(con, match, bets["H"], f"f{i}", "pick", "form")
        opinions.save(con, match, bets["A"], f"g{i}", "pick", "gut")
    day = opinions._day(match)
    done = pd.DataFrame([{"date": pd.Timestamp(day), "home": "T9", "away": "T0", "hg": 2, "ag": 0}])
    assert opinions._mark(con, done, {(day, "T9", "T0")}) == 16
    r = opinions.track_record(con)
    assert (r["form"]["right"], r["gut"]["right"]) == (8, 0)
    assert r["form"]["weight"] > 1 > r["gut"]["weight"]
    # Next match: the same number of people on each side, and the better record wins.
    later = {**match, "home": "T5", "away": "T6"}
    for i in range(3):
        opinions.save(con, later, bets["H"], f"f{i}", "pick", "form")
        opinions.save(con, later, bets["A"], f"g{i}", "pick", "gut")
    assert opinions.suggest(con, later, list(bets.values()))["bet"] == "H"


def test_settle_reads_real_results(con, match, bets):
    opinions.save(con, match, bets["H"], "Ada", "pick", "form")
    from football_agent import config, data
    past = data.load_season("E0", config.season_code()).iloc[-1]
    con.execute("UPDATE opinions SET match_date=?, home=?, away=?", (str(past["date"].date()), past["home"], past["away"]))
    assert opinions.settle(con) == 1
    assert con.execute("SELECT was_right FROM opinions").fetchone()[0] == int(past["hg"] > past["ag"])
    assert opinions.settle(con) == 0


def test_opinions_change_no_number_and_place_no_bet(con, match, bets):
    before = pipeline.scan(["E0"])
    for i in range(20):
        opinions.save(con, match, bets["A"], f"p{i}", "pick", "gut")
    pd.testing.assert_frame_equal(before, pipeline.scan(["E0"]))
    with closing(review.connect()) as book:
        assert ledger.bets(book).empty and not review.pending(book)


def test_page_shows_bets_and_saves_a_vote(con, league):
    st = pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    st.cache_data.clear()
    page = AppTest.from_file(PAGE, default_timeout=30).run()
    assert not page.exception and len(page.subheader) == 15  # the poll and 14 bets
    page.button[0].click().run()
    assert "nickname" in page.error[0].value
    page.text_input[0].set_value("Ada").run()
    page.text_input[1].set_value("**bold** <b>claim</b>")
    page.button[0].click().run()
    assert not page.exception and not page.error
    assert con.execute("SELECT person, bet FROM opinions").fetchall()[0]["person"] == "Ada"
    assert any("**bold** <b>claim</b>" in t.value for t in page.text)  # shown as typed, not as formatting
    assert len(page.warning) == 2  # one on the poll, one on the bet with a vote
    st.cache_data.clear()
