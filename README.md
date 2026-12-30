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
 (past results, shots)    tidy CSVs   Dixon-Coles   EV + Kelly     YOU decide    SQLite paper bets
                                                         ▲             ▲         settle, P&L, CLV
 Polymarket ──► polymarket.py ── live odds ──────────────┤             │
 (open betting market)     final scores + closing odds ──┼─────────────┼──► settle
 Highlightly ──► highlightly.py ── live scores + stats ──┤             │
                                                         │             │
                                                         │             │
                              server.py (MCP): Claude looks things up, checks news, and
                              proposes picks with a reason. It can't approve them.
```

1. **Live data**: upcoming matches, odds and final scores from
   [Polymarket](https://docs.polymarket.com), an open betting market that anyone
   can read without a key. Live scores and match stats from
   [Highlightly](https://highlightly.net) (free key, 100 requests a day).
   **History**: the model learns from three seasons of results and shots, which
   the program downloads from [football-data.co.uk](https://www.football-data.co.uk)
   by itself. Backtests use the old bookmaker odds in the same files.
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
   Live bets are compared with Polymarket's middle price at kick-off, with no fee
   in it, so a bet starts slightly behind. That's the real cost of betting there.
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
├── .env.example           copy to .env for your Highlightly key
├── dashboard.py           the page where you and friends vote and comment
├── football_agent/
│   ├── config.py          leagues, URLs, betting rules (the guardrails)
│   ├── data.py            past results for the model, and the switch for upcoming matches
│   ├── polymarket.py      live odds, final scores, closing odds
│   ├── highlightly.py     live scores and match stats
│   ├── live.py            today's scores, from whichever of the two is set up
│   ├── teams.py           one spelling per team
│   ├── web.py             fetches live data
│   ├── model.py           Dixon-Coles ratings and match probabilities
│   ├── markets.py         odds → fair probability, EV, Kelly stakes, settling
│   ├── review.py          the queue: propose, approve, edit, reject
│   ├── desk.py            the review screen in your terminal
│   ├── matchdata.py       starting XIs, minutes, xG, fouls, cards, referees (11footy dataset)
│   ├── lineups.py         what a player or a back line changes, measured on past matches
│   ├── matchup.py         one match with its lineups: likeliest result and best odds
│   ├── history.py         past meetings and the last 10 matches, by lineup, without odds
│   ├── managers.py        who managed a team on a given day (Wikidata + your managers.csv)
│   ├── diary.py           players' lineups, minutes and xG every 10 matches, and records per manager
│   ├── referees.py        referee records, and did the cards fit the match?
│   ├── angles.py          the main bets in a match, with reasons for and against
│   ├── opinions.py        votes, comments and the poll (opinion, never mixed with the numbers)
│   ├── server.py          MCP tools for AI
│   ├── ledger.py          SQLite paper-trading ledger + performance summary
│   ├── pipeline.py        fit → predict → find value → settle
│   ├── backtest.py        walk-forward season replay
│   ├── agent.py           step 4: our own Claude agent
│   └── __main__.py        command line
├── managers.csv           managers Wikidata is missing; add your own rows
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

# What's happening right now
python -m football_agent live
python -m football_agent stats --league E0 --team Arsenal   # needs a Highlightly key

# This week's value picks: look, queue them, decide, and later settle
python -m football_agent scan    --leagues E0 SP1
python -m football_agent propose --leagues E0 SP1
python -m football_agent review
python -m football_agent settle
python -m football_agent summary
```

### When the lineups come out

```bash
python -m football_agent lineup --league E0 --home Arsenal --away Ipswich
python -m football_agent lineup --league E0 --home Arsenal --away Ipswich --out "Bukayo Saka, William Saliba"
python -m football_agent lineup --league E0 --home Arsenal --away Ipswich --queue
python -m football_agent player   --league E0 --team Arsenal --name Saka
python -m football_agent backline --league E0 --team Arsenal
```

- `lineup` compares the match before and after the XIs. **MOST LIKELY** is the result with the best
  chance. **BETTER ODDS** is where the price looks too high. They're different questions, and often have
  different answers.
- Official XIs come out 30 to 60 minutes before kick-off and need the Highlightly key. Without one,
  type them in: `--home-xi "Name, Name, ..." --away-xi "..."`. Before that you see the usual XI, and
  `--out` answers "what if he's injured?". `--queue` sends value picks to your review desk, and only
  works with the real XIs.
- `player` shows the team's xG when he starts, comes on or isn't used. `backline` shows what the team
  concedes with each set of defenders. Few matches means mostly noise, so the forecast only counts a
  part of these effects.

**Does it work?** A little. Knowing the XIs made our own model better, but the odds just before kick-off
already know them. See the results log in OBJECTIVES.md.

### Only the football, no betting sites

```bash
python -m football_agent history --league E0 --home "Man United" --away Sunderland
```

For both teams: their past meetings in the league (up to 10, last five seasons) and their last 10 matches. Each shows
the score, the xG, what was **most likely** with those chances, and how close that XI is to the one now. It ends with
a forecast from results, shots and lineups, with no odds in it. `--out`, `--home-xi` and `--away-xi` work here too.

Matches too new for the lineup data still show their score, with xG estimated from shots on target (marked `~`). With a
Highlightly key it also looks up their lineups, at most 40 requests at a time, and keeps them.

It's background for your decision. In our test, past meetings and recent form didn't improve the forecast, because the
team ratings already contain them.

### The player diary: every 10 matches, and under each manager

```bash
python -m football_agent diary                                              # bring all five leagues up to date
python -m football_agent diary --leagues E0 --team "Man United"
python -m football_agent diary --leagues E0 --team "Man United" --player "Bruno Fernandes"
```

- **During a season** it stores every lineup and every player's minutes, xG and xA. After each 10 league matches
  of a team, they're added up in a block. A player's own xG leaves out penalties; the team's xG includes them.
- **After a season** it keeps each player's record under each manager, then deletes that season's lineups and blocks.
  This happens the first time you run `diary` once the new season has started (July) and the old one's
  matches are in the data. It checks that the totals add up before it deletes anything.
- Forgot to run it for a while? The next run catches up, as long as it's within five seasons.
- Only the diary (`data/diary.sqlite`) is cleaned. The lineup download in `data/lineups/` keeps five seasons, because
  the forecasts and `history` learn from them.
- Managers come from [Wikidata](https://www.wikidata.org) (public domain). A match nobody is listed for says
  "unknown". Know who it was? Add a row to `managers.csv`; your rows win.

Like `history`, it's background and doesn't change the forecast.

### Referees and cards

```bash
python -m football_agent referee --league E0                                  # strictest first
python -m football_agent referee --league E0 --name "Michael Oliver"
python -m football_agent referee --league E0 --home Hull --away Leeds --name "John Brooks"
python -m football_agent cards   --league E0 --home Brighton --away Brentford
```

`cards` asks whether a match's cards fit how rough it was, going by the fouls, and puts what people said
beside it: the referee got it wrong (`ref_mistakes`), it wasn't rough enough for those cards
(`too_many_cards`), or the cards fit (`cards_fit`). Ask your AI tool to look for match reports and save what
they say, or add one yourself with `--say cards_fit --summary "..." --link https://...`. Every opinion needs
a link. Opinions never change the numbers.

The first use of a league downloads about 35 MB. The data is by
[11footy](https://github.com/fm-devlab/11footy-dataset), CC BY-NC 4.0: free for non-commercial use, with credit.

### Talk it over with friends

```bash
streamlit run dashboard.py                              # opens in your browser
python -m football_agent talk --league E0 --team Arsenal   # the same thing in the terminal
```

Pick a match and you get the bets most people reach for, the ones they tend to skip, and
same game parlays. Each has a reason to pick it and a reason not to, taken from the numbers.
Which bets count as "popular" is a rule of thumb, not something we measured.

Under each bet, people can say whether they'd pick it, why, and leave a comment. The poll counts
how many share the same opinion and suggests a bet once three people have voted. It's always
marked **Opinion based, not stat based**, and it never changes a chance, an EV or a stake.

`settle` also checks old votes against the results. Reasons that keep being right (say, team news)
count for more in the next suggestion, and the others count for less.

**Friends on your Wi-Fi:** run `streamlit run dashboard.py --server.address 0.0.0.0` and send them
the "Network URL" it prints. Only do that on a network you trust: there's no login, so anyone who
opens the page can vote under any nickname. Don't put it on the internet like this.

League codes: `E0` Premier League, `SP1` La Liga, `I1` Serie A, `D1`
Bundesliga, `F1` Ligue 1 (any football-data.co.uk code works, e.g. `E1`
Championship, `SC0` Scottish Premiership) for ratings and backtests. Live data covers
the big five. Season codes look like `2526`.

### Your Highlightly key (for match stats)

1. Make a free account at [highlightly.net](https://highlightly.net) and copy your API key.
2. Copy `.env.example` to a new file named `.env`: `copy .env.example .env`
3. Paste the key after `HIGHLIGHTLY_KEY=` and save. Git ignores `.env`, so the key stays
   on your computer. Don't put it in any other file, or in a chat.

Everything except match stats works without a key.

### Good to know about the live odds

- They're the price a buyer would pay, including Polymarket's fee. We only read them.
  Polymarket doesn't let people in Ontario and some other places open real bets.
- Matches that have kicked off are left out, and so are markets with hardly any trading.
- Scores can run a few minutes behind.
- `ODDS_SOURCE=csv` goes back to football-data.co.uk's weekly fixtures file.

## Knobs worth playing with

| Setting | Where | What it does |
|---|---|---|
| `ODDS_SOURCE` | env / `.env` | `polymarket` (live) or `csv` |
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
