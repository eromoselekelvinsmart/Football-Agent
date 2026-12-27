"""The promise under test: nothing reaches the ledger without a person."""
from contextlib import closing

import pandas as pd
import pytest

from football_agent import config, desk, ledger, review

HOME_WIN = ("E0", "T9", "T0", "1X2", "H")


@pytest.fixture
def con(league):
    with closing(review.connect()) as c:
        yield c


def test_proposing_places_no_bet(con):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    assert p["status"] == "pending"
    assert ledger.bets(con).empty
    assert [x["id"] for x in review.pending(con)] == [p["id"]]


def test_approve_places_the_bet_once(con):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    review.approve(con, p["id"])
    assert len(ledger.bets(con)) == 1
    with pytest.raises(ValueError, match="already approved"):
        review.approve(con, p["id"])
    assert len(ledger.bets(con)) == 1


def test_edits_are_what_gets_bet(con):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    review.approve(con, p["id"], stake=5, odds=3.2, note="better price")
    bet = ledger.bets(con).iloc[0]
    assert (bet["stake"], bet["odds"]) == (5, 3.2)
    assert bet["ev"] == pytest.approx(p["p"] * 3.2 - 1, abs=1e-4)
    assert review.get(con, p["id"])["edited"] == 1


@pytest.mark.parametrize("bad", [{"stake": 500}, {"stake": 0}, {"stake": -1}, {"odds": 1.0}])
def test_a_refused_approval_leaves_the_pick_waiting(con, bad):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    with pytest.raises(ValueError):
        review.approve(con, p["id"], **bad)
    assert review.get(con, p["id"])["status"] == "pending"
    assert ledger.bets(con).empty


def test_ai_cannot_ask_again_after_a_no(con):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    review.reject(con, p["id"], "star striker is out")
    with pytest.raises(ValueError, match="rejected"):
        review.propose(con, *HOME_WIN, "Please?")
    queued, skipped = review.propose_by_rules(con, ["E0"])
    assert all((q["home"], q["selection"]) != ("T9", "H") for q in queued)
    assert any("T9 v T0 1X2 H" in s for s in skipped)
    # You can still change your own mind.
    review.add_human_pick(con, *HOME_WIN, stake=5, reasoning="he's back")
    assert len(ledger.bets(con)) == 1


def test_ai_must_follow_the_value_rules_but_you_may_disagree(con):
    away = ("E0", "T9", "T0", "1X2", "A")
    with pytest.raises(ValueError, match="Not a value pick"):
        review.propose(con, *away, "Feeling lucky.")
    p = review.add_human_pick(con, *away, stake=5, reasoning="gut feeling")
    assert p["source"] == "human" and p["ev"] < 0


def test_stake_cap_applies_to_people_too(con):
    with pytest.raises(ValueError, match="max-stake"):
        review.add_human_pick(con, *HOME_WIN, stake=config.STARTING_BANKROLL, reasoning="all in!")
    assert ledger.bets(con).empty and not review.pending(con)


def test_no_betting_after_kickoff(con):
    with pytest.raises(ValueError, match="has started"):
        review.add_human_pick(con, "E0", "T8", "T1", "1X2", "H", stake=5, reasoning="x")
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    con.execute("UPDATE proposals SET kickoff='2020-01-01T15:00+00:00'")
    assert review.pending(con) == []
    with pytest.raises(ValueError, match="Too late"):
        review.approve(con, p["id"])


def test_kickoff_uses_uk_time():
    assert review._kickoff("2026-08-15", "15:00") == "2026-08-15T14:00+00:00"
    assert review._kickoff("2026-12-26", "15:00") == "2026-12-26T15:00+00:00"
    assert review._kickoff("2026-12-26", float("nan")) is None


def test_settling_feeds_the_scoreboard(con):
    p = review.propose(con, *HOME_WIN, "Much stronger side.")
    review.approve(con, p["id"])
    ledger.settle_from_results(con, pd.DataFrame([{
        "date": pd.Timestamp(p["match_date"]), "home": "T9", "away": "T0", "hg": 2, "ag": 0, "close_h": 2.5}]))
    row, = review.scoreboard(con)
    assert (row["source"], row["won"], row["avg_clv"]) == ("ai", 1, 0.2)


def test_review_screen(con, monkeypatch, capsys):
    review.propose(con, *HOME_WIN, "Much stronger side.")
    answers = iter(["e", "500", "", "", "e", "abc", "7", "3.1", "ok then"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    desk.run(con)
    assert "max-stake" in capsys.readouterr().out
    assert ledger.bets(con).iloc[0]["stake"] == 7


def test_decisions_need_a_terminal(monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(SystemExit, match="for a person"):
        desk.require_person()
