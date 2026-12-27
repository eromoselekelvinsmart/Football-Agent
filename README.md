# ⚽ Football Match Agent

An AI agent, with you in charge, that predicts football matches, compares its predictions with
bookmaker odds, and **paper-trades** the gaps it finds. No real money, ever:
every bet goes into a ledger so we can measure whether the model actually has
an edge, the same way a trader runs a paper portfolio before risking cash.

> Status: **Step 1 done, 2 and 3 under way.** AI tools can research and propose
> picks; nothing is bet until you approve it.
> New here? Start with [WORKING_WITH_AI.md](WORKING_WITH_AI.md).
> See [OBJECTIVES.md](OBJECTIVES.md) for the roadmap and what's next.

## How it works

```
 football-data.co.uk ──► data.py ──► model.py ──► markets.py ──► review.py ──► ledger.py
 (results, shots, odds)   tidy CSVs   Dixon-Coles   EV + Kelly     YOU decide    SQLite paper bets
                                                         ▲             ▲         settle, P&L, CLV
                                                         │             │
                              server.py (MCP): Claude looks things up, checks news, and
                              proposes picks with a reason. It can't approve them.
```

1. **Data**: free CSVs from [football-data.co.uk](https://www.football-data.co.uk):
   every result since the 1990s, shots, and odds from ~10 bookmakers, both
   early and at kick-off ("closing"). `fixtures.csv` has upcoming games + odds.
2. **Model**: a Dixon-Coles Poisson model. Each team gets an attack and a
   defence rating; we turn those into expected goals, then a full scoreline
   grid, then probabilities for home/draw/away and over/under 2.5 goals.
   Recent games count more, and shots on target are mixed in with goals
   because shots are less noisy.
3. **Markets**: remove the bookmaker's margin from the odds, blend with our
   model, compute expected value (EV). Bet only when EV ≥ 5%, with a quarter
   Kelly stake capped at 2% of the bankroll.
4. **Review**: picks wait in a queue. You approve, edit, reject, or add your own.
5. **Ledger**: every paper bet is stored with its odds, our probability, the
   stake, and later the result, P&L and **closing line value (CLV)**: did the
   odds move our way after we bet? CLV is the fastest honest signal of skill.
6. **Backtest**: replay a past season week by week, fitting only on games
   already played. No peeking.

## Project layout

```
football-agent/
├── README.md              you are here
├── OBJECTIVES.md          roadmap, current step, results log
├── WORKING_WITH_AI.md     setup and tour for Claude Code, Cursor and Copilot
├── AGENTS.md, CLAUDE.md   instructions the AI tools read
├── .claude/               subagents, skills, hooks
├── mcp_server.py          starts the MCP server for an editor
├── requirements.txt
├── dashboard.py           step 4: Streamlit dashboard
├── football_agent/
│   ├── config.py          leagues, URLs, betting rules (the guardrails)
│   ├── data.py            download + tidy football-data.co.uk CSVs
│   ├── model.py           Dixon-Coles ratings and match probabilities
│   ├── markets.py         odds → fair probability, EV, Kelly stakes, settling
│   ├── review.py          the queue: propose, approve, edit, reject
│   ├── desk.py            the review screen in your terminal
│   ├── server.py          MCP tools for AI
│   ├── ledger.py          SQLite paper-trading ledger + performance summary
│   ├── pipeline.py        fit → predict → find value → settle
│   ├── backtest.py        walk-forward season replay
│   ├── agent.py           step 4: our own Claude agent
│   └── __main__.py        command line
├── tests/                 pytest
└── data/                  downloaded CSVs + ledger.sqlite (git-ignored)
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -q                                            # a few seconds

# Replay last season for the Premier League
python -m football_agent backtest --league E0 --season 2526

# Team ratings right now
python -m football_agent ratings --league E0

# This week's value picks: look, queue them, decide, and later settle
python -m football_agent scan    --leagues E0 SP1
python -m football_agent propose --leagues E0 SP1
python -m football_agent review
python -m football_agent settle
python -m football_agent summary
```

League codes: `E0` Premier League, `SP1` La Liga, `I1` Serie A, `D1`
Bundesliga, `F1` Ligue 1 (any football-data.co.uk code works, e.g. `E1`
Championship, `SC0` Scottish Premiership). Season codes look like `2526`.

## Knobs worth playing with

| Setting | Where | What it does |
|---|---|---|
| `MARKET_WEIGHT` | env / `config.py` | 0 = trust only our model, 1 = trust only the bookies |
| `MIN_EDGE` | env / `config.py` | minimum EV before we bet |
| `half_life_days` | `model.fit` | how fast old matches fade |
| `shots_weight` | `model.fit` | how much shots on target count vs goals |
| `prior_strength` | `model.fit` | how hard teams are pulled toward average |

## Honest disclaimer

Bookmakers are very good at this. Our first backtests **lose money** (see
OBJECTIVES.md), which is normal and is exactly why we paper-trade. The goal is
to learn how prediction markets work and to see whether careful engineering
can get the closing-line value above zero.
