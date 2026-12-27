"""Live odds, scores and stats, using made-up answers in the shape the real services send."""
import json
import math
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from football_agent import config, highlightly, ledger, live, pipeline, polymarket, review, teams, web

NOW = datetime.now(timezone.utc).replace(second=0, microsecond=0)
FEE = {"feesEnabled": True, "feeSchedule": {"rate": 0.05, "exponent": 1}}


def market(kind, title, bid, ask, token, line=None, won=None):
    return {"sportsMarketType": kind, "groupItemTitle": title, "bestBid": bid, "bestAsk": ask, "line": line,
            "acceptingOrders": won is None, "closed": won is not None, **FEE,
            "outcomePrices": json.dumps(["1", "0"] if won else ["0", "1"]),
            "clobTokenIds": json.dumps([token, token + "-no"])}


def match(home, away, kickoff, game_id, paid=None, **event):
    base = {"title": f"{home} vs. {away}", "startTime": kickoff.strftime("%Y-%m-%dT%H:%M:%SZ"), "gameId": game_id,
            "live": False, "ended": False, **event,
            "teams": [{"name": away, "ordering": "away"}, {"name": home, "ordering": "home"}]}
    won = {k: None if paid is None else k == paid for k in "hda"}
    over = None if paid is None else True
    return [{**base, "markets": [market("moneyline", home, 0.49, 0.50, "h", won=won["h"]),
                                 market("moneyline", f"Draw ({home} vs. {away})", 0.24, 0.25, "d", won=won["d"]),
                                 market("moneyline", away, 0.26, 0.27, "a", won=won["a"])]},
            {**base, "markets": [market("totals", "O/U 1.5", 0.8, 0.81, "x", line=1.5, won=over),
                                 market("totals", "O/U 2.5", 0.54, 0.55, "o", line=2.5, won=over)]}]


@pytest.fixture
def poly(monkeypatch, tmp_path):
    """Serve these events, two per page, and a price of 0.4 at every kick-off."""
    events = []

    def get_json(url, params=None, headers=None, max_age=60):
        if url == polymarket.PRICES:
            return {"data": [{"price": 0.4}]}
        i = int(params.get("after_cursor", 0))
        page = {"events": events[i:i + 2]}
        return {**page, "next_cursor": str(i + 2)} if len(page["events"]) == 2 else page

    monkeypatch.setattr(web, "get_json", get_json)
    monkeypatch.setattr(config, "HIGHLIGHTLY_KEY", "")
    monkeypatch.setattr(config, "ODDS_SOURCE", "polymarket")
    return events


def test_odds_are_what_a_buyer_pays(poly):
    poly += match("Arsenal FC", "Manchester City FC", NOW + timedelta(days=1), 1)
    fx, = polymarket.fixtures(["E0"]).to_dict("records")
    assert (fx["home"], fx["away"]) == ("Arsenal", "Man City")
    assert fx["odds_h"] == pytest.approx(1 / (0.50 + 0.05 * 0.25), abs=0.001)  # price plus fee
    assert fx["odds_over"] == pytest.approx(1 / (0.55 + 0.05 * 0.55 * 0.45), abs=0.001)
    assert fx["odds_under"] == pytest.approx(1 / (0.46 + 0.05 * 0.46 * 0.54), abs=0.001)  # 1 minus the over's bid
    assert 1 / fx["mid_over"] + 1 / fx["mid_under"] == pytest.approx(1)


def test_matches_under_way_are_never_offered(poly):
    poly += match("Arsenal FC", "Chelsea FC", NOW - timedelta(minutes=30), 1, live=True, score="0-1", elapsed="30")
    poly += match("Fulham FC", "Everton FC", NOW + timedelta(minutes=5), 2, live=True)  # started early
    assert polymarket.fixtures(["E0"]).empty


def test_a_market_nobody_trades_has_no_odds(poly):
    poly += match("Arsenal FC", "Chelsea FC", NOW + timedelta(days=1), 1)
    poly[0]["markets"][0].update(bestBid=0.2, bestAsk=0.8)
    poly[1]["markets"][1]["feeSchedule"] = None
    fx, = polymarket.fixtures(["E0"]).to_dict("records")
    assert math.isnan(fx["odds_h"]) and math.isnan(fx["odds_over"]) and fx["odds_d"] > 1


def test_unknown_team_is_skipped_out_loud(poly, capsys):
    poly += match("Arsenal FC", "Atlantis Rovers", NOW + timedelta(days=1), 1)
    assert polymarket.fixtures(["E0"]).empty
    assert "Atlantis Rovers" in capsys.readouterr().err


@pytest.mark.parametrize("score, paid, settled", [("2-1", "h", 1), ("2-1", "a", 0), ("", "h", 0), ("2-1", None, 0)])
def test_bets_settle_only_when_score_and_payout_agree(poly, league, monkeypatch, score, paid, settled):
    monkeypatch.setattr(config, "ODDS_SOURCE", "polymarket")  # the league fixture switched to csv
    kickoff = NOW - timedelta(days=1)
    poly += match("Arsenal FC", "Chelsea FC", kickoff, 1, paid=paid, ended=True, score=score)
    day = str(kickoff.astimezone(polymarket.UK).date())
    with closing(review.connect()) as con:
        ledger.place(con, book="live", match_date=day, div="E0", home="Arsenal", away="Chelsea", market="1X2",
                     selection="H", odds=2.75, stake=10)
        assert pipeline.settle() == settled
        bet = ledger.bets(con).iloc[0]
    if settled:
        assert (bet["status"], bet["score"], bet["pnl"]) == ("won", "2-1", 17.5)
        assert bet["clv"] == pytest.approx(2.75 * 0.4 - 1)
    else:
        assert bet["status"] == "open"


def test_scores_work_without_a_key(poly):
    noon = datetime.now(polymarket.UK).replace(hour=12, minute=0, second=0, microsecond=0)
    poly += match("Arsenal FC", "Chelsea FC", noon.astimezone(timezone.utc), 1, live=True, score="1-0", elapsed="55",
                  period="2H")
    m, = live.scores("E0")
    assert (m["home"], m["score"], m["minute"], m["status"]) == ("Arsenal", "1-0", "55", "second half")
    with pytest.raises(RuntimeError, match=".env"):
        live.match_stats("E0", "Arsenal")


def test_scores_and_stats_with_a_key(monkeypatch):
    def team(i, name):
        return {"id": i, "name": name}

    def get_json(url, params=None, headers=None, max_age=60):
        assert headers == {"x-rapidapi-key": "k"}
        if "/statistics/7" in url:
            return [{"team": team(2, "Chelsea"), "statistics": [{"displayName": "Shots on target", "value": 1}]},
                    {"team": team(1, "Arsenal"), "statistics": [{"displayName": "Shots on target", "value": 6}]}]
        m = {"id": 7, "date": "2026-12-27T15:00:00.000Z", "country": {"name": "England"},
             "league": {"name": "Premier League"}, "homeTeam": team(1, "Arsenal"), "awayTeam": team(2, "Chelsea"),
             "state": {"description": "Second half", "clock": 67, "score": {"current": "3 - 1"}}}
        return {"data": [m, {**m, "league": {"name": "Premier League 2"}}]}

    monkeypatch.setattr(web, "get_json", get_json)
    monkeypatch.setattr(config, "HIGHLIGHTLY_KEY", "k")
    assert [m["score"] for m in live.scores("E0")] == ["3-1"]
    s = live.match_stats("E0", "chelsea fc")
    assert s["stats"] == {"Shots on target": [6, 1]} and s["minute"] == 67
    with pytest.raises(ValueError, match="Arsenal v Chelsea"):
        live.match_stats("E0", "Everton")
    assert highlightly.enabled()


def test_team_names():
    pairs = {"Paris Saint-Germain FC": "Paris SG", "Paris FC": "Paris FC", "Club Atlético de Madrid": "Ath Madrid",
             "Athletic Club": "Ath Bilbao", "1. FC Köln": "FC Koln", "FC Internazionale Milano": "Inter",
             "AC Milan": "Milan", "Borussia Mönchengladbach": "M'gladbach", "Nott'm Forest": "Nott'm Forest"}
    assert {k: teams.standard_name(k) for k in pairs} == pairs
    assert teams.standard_name("Manchester") is None
