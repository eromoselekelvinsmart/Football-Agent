import asyncio
import json

from mcp import Client

from football_agent import ledger, review, server


def call(name, **args):
    async def go():
        async with Client(server.mcp) as c:
            return await c.call_tool(name, args)
    return asyncio.run(go())


def tool_names():
    async def go():
        async with Client(server.mcp) as c:
            return {t.name for t in (await c.list_tools()).tools}
    return asyncio.run(go())


def test_ai_has_no_way_to_decide():
    assert tool_names() == {"upcoming_picks", "predict_match", "team_form", "live_scores", "match_stats", "propose_pick", "pending_picks",
                            "talking_points", "ledger_summary", "lineup_report", "match_history", "player_effect", "player_diary", "back_lines", "referee_report", "card_forecast",
                            "card_verdict", "save_card_opinion"}


def test_every_tool_answers(league):
    picks = call("upcoming_picks", league="E0")
    assert not picks.is_error and "T9" in picks.content[0].text
    assert not call("predict_match", league="E0", home="T9", away="T0").is_error
    assert len(call("team_form", league="E0", team="T9", last_n=3).structured_content["result"]) == 3
    talk = json.loads(call("talking_points", league="E0", team="T9").content[0].text)
    assert len(talk["from_the_numbers"]) == 14 and talk["opinions"]["warning"] == "Opinion based, not stat based"
    done = call("propose_pick", league="E0", home="T9", away="T0", market="1X2", selection="H", reasoning="Strong.")
    assert json.loads(done.content[0].text)["status"] == "pending"
    assert len(call("pending_picks").structured_content["result"]) == 1
    assert json.loads(call("ledger_summary").content[0].text)["bets_total"] == 0
    con = review.connect()
    assert ledger.bets(con).empty
    con.close()


def test_errors_explain_themselves(league):
    r = call("predict_match", league="E0", home="Arsenal FC", away="T0")
    assert r.is_error and "Known teams" in r.content[0].text
