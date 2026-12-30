"""Command line: python -m football_agent <command> [options]"""
from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing

import pandas as pd

from . import angles, backtest, config, desk, diary, history, ledger, lineups, live, matchup, opinions, pipeline, referees, review


def main() -> None:
    p = argparse.ArgumentParser(prog="football_agent", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="replay a past season week by week")
    b.add_argument("--league", default="E0")
    b.add_argument("--season", default=config.previous_season(config.season_code()))
    b.add_argument("--market-weight", type=float, default=config.MARKET_WEIGHT)
    b.add_argument("--min-edge", type=float, default=config.MIN_EDGE)

    b.add_argument("--lineups", action="store_true", help="test whether knowing the XIs helps, instead of betting")

    r = sub.add_parser("ratings", help="show current team ratings for a league")
    r.add_argument("--league", default="E0")

    lv = sub.add_parser("live", help="today's scores, as they happen")
    lv.add_argument("--leagues", nargs="+", default=list(config.LEAGUES))
    ms = sub.add_parser("stats", help="live stats for the match a team is playing today")
    ms.add_argument("--league", default="E0")
    ms.add_argument("--team", required=True)

    for name, help_ in [("scan", "show value picks in upcoming fixtures"),
                        ("propose", "queue every value pick for you to review (rules only, no AI)")]:
        s = sub.add_parser(name, help=help_)
        s.add_argument("--leagues", nargs="+", default=list(config.LEAGUES))

    t = sub.add_parser("talk", help="the main bets in a team's next match: why, why not, and what people think")
    t.add_argument("--league", default="E0")
    t.add_argument("--team", required=True)
    lu = sub.add_parser("lineup", help="one match with the lineups: likeliest result and best odds")
    lu.add_argument("--league", required=True)
    lu.add_argument("--home", required=True)
    lu.add_argument("--away", required=True)
    lu.add_argument("--out", type=_names, default=[], help='what if these players miss it? "Name, Name"')
    lu.add_argument("--home-xi", type=_names, help='the 11 starters, "Name, Name, ..." (no Highlightly key needed)')
    lu.add_argument("--away-xi", type=_names)
    lu.add_argument("--queue", action="store_true", help="queue the value picks for you to review (needs the real XIs)")
    hi = sub.add_parser("history", help="past meetings and both teams' last 10, compared with today's XIs (no odds)")
    hi.add_argument("--league", required=True)
    hi.add_argument("--home", required=True)
    hi.add_argument("--away", required=True)
    hi.add_argument("--out", type=_names, default=[])
    hi.add_argument("--home-xi", type=_names)
    hi.add_argument("--away-xi", type=_names)
    pl = sub.add_parser("player", help="the team's xG when a player starts, comes on or doesn't play")
    pl.add_argument("--league", required=True)
    pl.add_argument("--team", required=True)
    pl.add_argument("--name", required=True)
    di = sub.add_parser("diary", help="store lineups, minutes and xG every 10 matches, and players' records per manager")
    di.add_argument("--leagues", nargs="+", default=list(config.LEAGUES), help="which leagues to bring up to date")
    di.add_argument("--team", help="show this team (give one league)")
    di.add_argument("--player", help="with --team: only this player")
    bl = sub.add_parser("backline", help="what a team concedes with each set of defenders")
    bl.add_argument("--league", required=True)
    bl.add_argument("--team", required=True)
    rf = sub.add_parser("referee", help="a referee's fouls and cards, or every referee in a league")
    rf.add_argument("--league", required=True)
    rf.add_argument("--name")
    rf.add_argument("--home", help="with --away: cards to expect in this match")
    rf.add_argument("--away")
    cd = sub.add_parser("cards", help="did a match's cards fit how it was played, and what did people say?")
    cd.add_argument("--league", required=True)
    cd.add_argument("--home", required=True)
    cd.add_argument("--away", required=True)
    cd.add_argument("--date", help="YYYY-MM-DD, default: the latest meeting")
    cd.add_argument("--say", choices=list(referees.VIEWS), help="add an opinion (with --summary and --link)")
    cd.add_argument("--summary", default="")
    cd.add_argument("--link", default="")

    sub.add_parser("pending", help="picks waiting for your decision")
    sub.add_parser("review", help="YOU: go through waiting picks one by one")
    y = sub.add_parser("approve", help="YOU: put one pick in the ledger")
    y.add_argument("id", type=int)
    y.add_argument("--stake", type=float)
    y.add_argument("--odds", type=float, help="the odds you actually took")
    y.add_argument("--note")
    n = sub.add_parser("reject", help="YOU: turn one pick down")
    n.add_argument("id", type=int)
    n.add_argument("--note")
    m = sub.add_parser("add", help="YOU: add a pick of your own")
    m.add_argument("--league", required=True)
    m.add_argument("--home", required=True)
    m.add_argument("--away", required=True)
    m.add_argument("--pick", required=True, choices=["H", "D", "A", "Over", "Under"])
    m.add_argument("--stake", type=float, required=True)
    m.add_argument("--odds", type=float, help="the odds you actually took (default: market average)")
    m.add_argument("--why", default="")

    v = sub.add_parser("serve", help="run the MCP server that AI tools talk to")
    v.add_argument("--http", action="store_true", help="HTTP on 127.0.0.1 at /mcp, instead of stdio")
    v.add_argument("--port", type=int, default=8000)

    sub.add_parser("settle", help="settle open paper bets from latest results")
    sub.add_parser("summary", help="ledger performance")

    a = p.parse_args()
    pd.set_option("display.width", 160)

    if a.cmd in ("review", "approve", "reject", "add"):
        desk.require_person()
    try:
        _run(a)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(f"{exc}") from exc


def _names(raw: str) -> list[str]:
    return [n.strip() for n in raw.split(",") if n.strip()]


def _change(x: float | None) -> str:
    return "" if x is None else f"{x:+.0%}"


def _print_diary(a) -> None:
    if a.player and not a.team:
        raise ValueError("--player needs --team.")
    if a.team and len(a.leagues) != 1:
        raise ValueError("--team needs one league, for example --leagues E0.")
    with closing(diary.connect()) as con:
        for div in a.leagues:
            r = diary.update(con, div)
            print(f"{config.LEAGUES.get(div, div)}: {r['matches']} matches this season, {r['blocks']} full blocks of {diary.BLOCK}. "
                  f"Seasons kept as manager records: {', '.join(r['closed']) or 'none yet'}.")
            if r["waiting"]:
                print(f"  Not closed yet, some matches are still missing: {', '.join(r['waiting'])}")
            if r["no_manager"]:
                print(f"  Manager unknown for some matches of: {', '.join(f'{t} {s}' for t, s in r['no_manager'])}. "
                      "You can add them to managers.csv.")
        if not a.team:
            return
        r = diary.show(con, a.leagues[0], a.team, a.player)
    short = {"matches": "games", "team_xg_started": "team_xg", "conceded_xg_started": "conceded_xg"}
    for (season, n), b in r["blocks"].groupby(["season", "block"]):
        print(f"\n{r['team']} {season}, matches {(n - 1) * diary.BLOCK + 1} to {n * diary.BLOCK} ({b['first_date'].min()} to {b['last_date'].max()})")
        cols = ["player", "position", "manager", "matches", "starts", "minutes", "xg", "xa", "team_xg_started", "conceded_xg_started"]
        print(b[cols].rename(columns=short).round(2).to_string(index=False))
    if r["blocks"].empty:
        print(f"\nNo full block of {diary.BLOCK} matches this season yet.")
    for m, g in r["by_manager"].groupby("manager", sort=False):
        print(f"\n{r['team']} under {m} ({g['first_date'].min()} to {g['last_date'].max()})")
        cols = ["player", "position", "matches", "starts", "minutes", "xg", "xa", "xg_xa_per90", "team_xg_started", "conceded_xg_started"]
        print(g.sort_values("minutes", ascending=False)[cols].rename(columns=short).to_string(index=False))
    print("\nteam_xg and conceded_xg are per match, when the player started. A player's own xg leaves out penalties. Few games = mostly noise.")


def _print_player(a: argparse.Namespace) -> None:
    d, _, rows, _ = matchup.state(a.league)
    team = matchup.known_team(d, a.team)
    who = lineups.squad(d, team)
    p = lineups.find_player(a.name, who)
    if p is None:
        raise ValueError(f"No single {team} player called \"{a.name}\". Lately: {', '.join(sorted(who.values()))}")
    r = lineups.player_report(d, rows, team, p)
    print(f"{who[p]}, {team}\n\n{'':<12}{'matches':>8}{'team xG':>9}{'vs exp.':>9}{'conceded':>10}{'vs exp.':>9}{'his xG+xA/90':>14}")
    for role, s in r["by_role"].items():
        own = "" if s["own_xg_xa_per90"] is None else s["own_xg_xa_per90"]
        print(f"{role:<12}{s['matches']:>8}{s['team_xg'] or '':>9}{_change(s['team_xg_vs_expected']):>9}"
              f"{s['conceded_xg'] or '':>10}{_change(s['conceded_vs_expected']):>9}{own:>14}")
    for label, s in r["on_pitch"].items():
        print(f"{label + ' the pitch':<14}{s['minutes']} min: team xG {s['xg_per90']} per 90, conceded {s['conceded_xg_per90']}")
    print(f"\nCautious estimate, sharing credit with the others who start: when he does, team xG {r['model_effect_scored']:+.1%}, "
          f"conceded {r['model_effect_conceded']:+.1%}.\n\"vs exp.\" allows for how good the opponents were. "
          "Rows with few matches are mostly noise.")


def _print_referee(a: argparse.Namespace) -> None:
    if a.home and a.away:
        f = referees.forecast(a.league, a.home, a.away, a.name)
        print(f"{f['home']} v {f['away']}, referee: {f['referee'] or 'not given'}")
        print(f"  from the teams alone: {f['fouls_teams_only']} fouls, {f['cards_teams_only']} cards")
        if f["referee"]:
            print(f"  with this referee:    {f['fouls']} fouls, {f['cards']} cards")
        print("  chance of more than  " + "   ".join(f"{k}: {v:.0%}" for k, v in f["chance_of_more_cards_than"].items()))
    elif a.home or a.away:
        raise ValueError("Give both --home and --away.")
    elif a.name:
        r = referees.report(a.league, a.name)
        print(f"{r['referee']}: {r['matches']} matches\n"
              f"  fouls {r['fouls_per_game']} a game (league {r['league_fouls_per_game']}), cards {r['cards_per_game']} "
              f"(league {r['league_cards_per_game']}), reds {r['reds_per_game']}, one card every {r['fouls_per_card']} fouls\n"
              f"  against an average referee in the same games: cards {r['cards_vs_average_referee']:+.0%}, "
              f"fouls {r['fouls_vs_average_referee']:+.0%}")
        for v, n in r["verdicts"].items():
            print(f"  {n:>3} x {v}")
        for g in r["recent"]:
            print(f"  {g['date']}  {g['home']} {g['score']} {g['away']}: {g['fouls']} fouls, {g['cards']} cards. {g['verdict']}")
    else:
        print(referees.table(a.league).to_string(index=False))


def _print_cards(a: argparse.Namespace) -> None:
    with closing(ledger.connect()) as con:
        if a.say:
            desk.require_person()
            r = referees.add_opinion(con, a.league, a.home, a.away, a.say, a.summary, a.link, "human", a.date)
        else:
            r = referees.compare(con, a.league, a.home, a.away, a.date)
    print(f"{r['date']}  {r['home']} {r['score']} {r['away']}, referee {r['referee'] or 'unknown'}\n"
          f"  THE NUMBERS     {r['fouls']} fouls, {r['cards']} cards ({r['reds']} red). For that many fouls you'd expect about "
          f"{r['cards_expected_for_those_fouls']}.\n                  {r['verdict'].capitalize()}.")
    for o in r["opinions"] or [None]:
        print("  PUBLIC OPINION  " + (f"{referees.VIEWS[o['view']]}: {o['summary']} ({o['source_url']})" if o else "none saved yet"))
    print(f"  TOGETHER        {r['together']}")


def _score_line(m: dict) -> str:
    minute = f" {m['minute']}'" if m["minute"] else ""
    return f"{m['kickoff_uk']}  {m['home']} {m['score'] or 'v'} {m['away']}  ({m['status']}{minute})"


def _talk(r: dict) -> None:
    print(f"{r['match']}, {r['date']}")
    for group, title in [("popular", "Popular bets"), ("overlooked", "Overlooked bets"), ("parlay", "Same game parlays")]:
        print(f"\n{title.upper()}")
        for b in (b for b in r["from_the_numbers"] if b["group"] == group):
            print(f"  {b['label']}: {b['chance']:.0%} chance, worth it only above {b['fair_odds']:.2f}"
                  + (f" (now {b['odds']:.2f})" if b["odds"] else ""))
            print(f"    Why:     {b['why']}\n    Why not: {b['risk']}")
            if v := r["opinions"]["votes"].get(b["bet"]):
                print(f"    [{opinions.WARNING}] {v['pick']} would pick it, {v['avoid']} would avoid it")
    print(f"\nPOLL [{opinions.WARNING}]\n  {r['opinions']['note']}\n  Vote and comment: streamlit run dashboard.py")


def _run(a: argparse.Namespace) -> None:
    if a.cmd == "backtest":
        if a.lineups:
            backtest.run_lineups(a.league, a.season)
            return
        backtest.run(a.league, a.season, a.market_weight, a.min_edge)
    elif a.cmd == "ratings":
        print(pipeline.ratings_for(a.league).table().round(2).to_string())
    elif a.cmd == "live":
        for div in a.leagues:
            print(config.LEAGUES.get(div, div))
            for m in live.scores(div):
                print("  " + _score_line(m))
    elif a.cmd == "stats":
        m = live.match_stats(a.league, a.team)
        print(_score_line(m))
        for name, (h, w) in m["stats"].items():
            print(f"  {name:<28}{h!s:>8}{w!s:>8}")
    elif a.cmd == "scan":
        df = pipeline.scan(a.leagues)
        if df.empty:
            print("No upcoming fixtures with odds found.")
        else:
            cols = ["date", "div", "home", "away", "market", "selection", "odds", "p_model", "p_market", "p", "ev", "stake"]
            print(df[df["value"]][cols].sort_values("ev", ascending=False).to_string(index=False))
    elif a.cmd == "propose":
        with closing(review.connect()) as con:
            queued, skipped = review.propose_by_rules(con, a.leagues)
        print(f"Queued {len(queued)} picks. Nothing is bet until you run: python -m football_agent review")
        for p in queued:
            print(desk.describe(p))
        for line in skipped:
            print(f"skipped {line}")
    elif a.cmd == "talk":
        with closing(opinions.connect()) as con:
            _talk(opinions.report(con, angles.find(a.league, a.team)))
    elif a.cmd == "lineup":
        with closing(review.connect()) as con:
            r = matchup.report(a.league, a.home, a.away, a.home_xi, a.away_xi, a.out, ledger.bankroll(con))
            print(matchup.describe(r))
            if a.queue:
                for p in matchup.queue(con, r):
                    print(f"\nQueued for review:\n{desk.describe(p)}")
    elif a.cmd == "history":
        print(history.describe(history.report(a.league, a.home, a.away, a.home_xi, a.away_xi, a.out)))
    elif a.cmd == "player":
        _print_player(a)
    elif a.cmd == "diary":
        _print_diary(a)
    elif a.cmd == "backline":
        d, _, rows, _ = matchup.state(a.league)
        lines = lineups.back_line_report(d, rows, matchup.known_team(d, a.team))
        print(pd.DataFrame(lines).to_string(index=False))
        print("conceded_vs_expected allows for the opponents: -0.10 = 10% less than expected. Few matches = mostly noise.")
    elif a.cmd == "referee":
        _print_referee(a)
    elif a.cmd == "cards":
        _print_cards(a)
    elif a.cmd == "pending":
        with closing(review.connect()) as con:
            picks = review.pending(con)
        print("\n\n".join(desk.describe(p) for p in picks) or "Nothing waiting for you.")
    elif a.cmd == "review":
        with closing(review.connect()) as con:
            desk.run(con)
    elif a.cmd == "approve":
        with closing(review.connect()) as con:
            p = review.approve(con, a.id, stake=a.stake, odds=a.odds, note=a.note)
        print(f"In the ledger:\n{desk.describe(p)}")
    elif a.cmd == "reject":
        with closing(review.connect()) as con:
            review.reject(con, a.id, a.note)
        print(f"Rejected pick #{a.id}.")
    elif a.cmd == "add":
        market = "1X2" if a.pick in "HDA" else "OU2.5"
        with closing(review.connect()) as con:
            p = review.add_human_pick(con, a.league, a.home, a.away, market, a.pick, a.stake, a.why, a.odds)
        print(f"Your pick is in the ledger:\n{desk.describe(p)}")
    elif a.cmd == "serve":
        from . import server
        server.run(http=a.http, port=a.port)
    elif a.cmd == "settle":
        print(f"Settled {pipeline.settle()} bets.")
        with closing(opinions.connect()) as con:
            print(f"Checked {opinions.settle(con)} opinions against the results.")
    elif a.cmd == "summary":
        with closing(review.connect()) as con:
            print(json.dumps({**ledger.summary(con), "by_source": review.scoreboard(con)}, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # an accented name must not crash an old Windows terminal
    main()
