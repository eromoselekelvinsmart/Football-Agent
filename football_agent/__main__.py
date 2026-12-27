"""Command line: python -m football_agent <command> [options]"""
from __future__ import annotations

import argparse
import json
from contextlib import closing

import pandas as pd

from . import backtest, config, desk, ledger, live, pipeline, review


def main() -> None:
    p = argparse.ArgumentParser(prog="football_agent", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="replay a past season week by week")
    b.add_argument("--league", default="E0")
    b.add_argument("--season", default=config.previous_season(config.season_code()))
    b.add_argument("--market-weight", type=float, default=config.MARKET_WEIGHT)
    b.add_argument("--min-edge", type=float, default=config.MIN_EDGE)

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


def _score_line(m: dict) -> str:
    minute = f" {m['minute']}'" if m["minute"] else ""
    return f"{m['kickoff_uk']}  {m['home']} {m['score'] or 'v'} {m['away']}  ({m['status']}{minute})"


def _run(a: argparse.Namespace) -> None:
    if a.cmd == "backtest":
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
    elif a.cmd == "summary":
        with closing(review.connect()) as con:
            print(json.dumps({**ledger.summary(con), "by_source": review.scoreboard(con)}, indent=2))


if __name__ == "__main__":
    main()
