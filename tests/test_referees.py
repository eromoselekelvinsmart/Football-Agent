from contextlib import closing

import pandas as pd
import pytest

from football_agent import ledger, matchdata, referees
from tests.test_lineups import club_data  # noqa: F401


def test_strict_referee_stands_out(club_data):
    strict, lenient = referees.report("E0", "Rita Strict"), referees.report("E0", "L Ient")
    assert strict["cards_per_game"] == 6 and lenient["cards_per_game"] == 2
    assert strict["cards_vs_average_referee"] > 0.2 > 0 > lenient["cards_vs_average_referee"]
    assert referees.table("E0")["referee"].iloc[0] == "Rita Strict"
    f = referees.forecast("E0", "T9", "T0", "Rita Strict")
    assert f["cards"] > f["cards_teams_only"]
    with pytest.raises(ValueError, match="Known"):
        referees.report("E0", "Nobody Here")


def test_expectations_only_use_the_past(club_data):
    m = club_data["matches"].sort_values(["date", "match_id"])
    _, full = referees.replay(m)
    _, part = referees.replay(m.head(100))
    pd.testing.assert_series_equal(full["cards_expected"].head(100), part["cards_expected"])


@pytest.mark.parametrize("cards, fouls, expected, says", [
    (8, 20, 3.5, "more cards"), (0, 25, 4.5, "fewer cards"), (4, 21, 3.9, "the cards fit the match"), (6, 32, 5.5, "rough match")])
def test_verdict(cards, fouls, expected, says):
    assert referees.verdict(cards, fouls, expected, 22).startswith(says)


def test_opinion_sits_beside_the_numbers_and_never_changes_them(club_data):
    g = club_data["matches"].sort_values("date").iloc[-1]
    args = ("E0", g["home"], g["away"])
    with closing(ledger.connect()) as con:
        before = referees.compare(con, *args)
        assert before["together"].startswith("No public opinion")
        after = referees.add_opinion(con, *args, "ref_mistakes", "Both managers were unhappy.", "https://example.com/a", "human")
        assert after["verdict"] == before["verdict"] and "blame the referee" in after["together"]
        with pytest.raises(ValueError, match="already saved"):
            referees.add_opinion(con, *args, "cards_fit", "Again.", "https://example.com/a", "human")
        with pytest.raises(ValueError, match="link"):
            referees.add_opinion(con, *args, "cards_fit", "No source.", "a friend", "human")
        split = referees.add_opinion(con, *args, "cards_fit", "Fair, says the paper.", "https://example.com/b", "ai")
        assert split["together"].startswith("People are split") and split["sources"] == 2


def test_one_man_listed_twice_is_one_referee():
    found = pd.DataFrame([(1, "M Oliver"), (1, "Michael Oliver"), (2, "M Oliver"), (3, "A Taylor"), (3, "Michael Oliver")],
                         columns=["match_id", "name"])
    assert matchdata._one_referee(found) == {1: "Michael Oliver", 2: "Michael Oliver"}
