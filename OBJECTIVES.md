# 🎯 Objectives

The single question this project answers:

> **Can an AI agent and a person together find football bets where the bookmaker's odds are wrong,
> and prove it on paper before anyone risks a penny?**

How we'll know: over hundreds of paper bets, **average closing line value
(CLV) above 0** and a **positive ROI**. CLV comes first because it needs far
fewer bets to be trustworthy than ROI does.

---

## 📍 Where we are

**Current step: 2 (pick leagues + run it on this season)**
**Last updated:** 2026-12-27

## 🗺️ Roadmap

### Step 1: Foundations ✅
- [x] Free data source with results, shots and odds (football-data.co.uk)
- [x] Dixon-Coles model with time decay, shrinkage, promoted-team prior
- [x] Shots-on-target blended into ratings (beat goals-only in testing)
- [x] Value finder: margin removal, EV, quarter Kelly, 2% max stake
- [x] SQLite paper ledger with settlement, P&L and CLV
- [x] Walk-forward backtester
- [x] Command line + tests

### Step 2: Run it live, this season ⬅️ now
- [x] Choose our leagues: the big five (E0, SP1, I1, D1, F1)
- [x] Human desk: AI and rules only propose, you approve, edit, reject or add
- [x] Live odds and scores from Polymarket, live stats from Highlightly
- [ ] Add your free Highlightly key to `.env` and try `stats` during a match
- [ ] Set up on your computer and run `scan` on this week's fixtures from your machine
- [ ] Approve your first live paper bets and settle them after the weekend
- [ ] Sanity-check a few predictions by eye ("does this look right?")

### Step 3: Work on it with AI tools
- [x] MCP server, so AI tools can look things up and propose picks
- [x] CLAUDE.md and AGENTS.md, three subagents, three hooks, two skills
- [x] Same tools in Cursor (now Grok Build) and GitHub Copilot
- [ ] Your turn: do the tour in WORKING_WITH_AI.md
- [ ] Your turn: run `/matchday E0`, then review the picks
- [ ] Your turn: direct a build with `/build-step`

### Step 4: Our own agent and dashboard
- [ ] Hand-written tool-use loop, so every step of "agentic" is visible
- [ ] Streamlit page: bankroll curve, ROI, hit rate, CLV, open bets
- [ ] Review desk in the browser, with the same rule: you decide
- [ ] Who's better, the rules, the AI or you? Include the picks you rejected

- [x] Talking points page: popular bets, overlooked bets and same game parlays, each with
      a reason for and against, plus votes, comments and a poll (marked "opinion based")
- [ ] Get three or more friends voting on a real matchday, then run `settle`
- [ ] After a few hundred votes: do people's opinions beat the numbers? Log it either way

### Step 5: Make the model sharper (pick any, they're the fun part)
- [ ] Tune half-life / shots weight / prior per league
- [ ] Better xG data instead of shots on target (we now have xG from 11footy, the team model doesn't use it yet)
- [x] Line-ups: `lineup`, `player` and `backline`
- [x] Past meetings and the last 10 matches, by lineup and without odds: `history`
- [x] Player diary: lineups and xG every 10 matches, kept per manager after the season: `diary`
- [ ] Does a player's record under the current manager predict better than his overall record? Test it, log it
- [x] Referees: fouls, cards, and public opinion beside the numbers
- [ ] Your turn: run `lineup` on a real match an hour before kick-off, then again at kick-off. Did the odds move?
- [ ] Bet at the *best* available odds, not the average
- [ ] More markets: Asian handicap, BTTS
- [ ] Probability calibration plots

### Step 6: Automate
- [ ] Scheduled run: scan Friday, settle Monday, weekly report
- [ ] Notifications for new value picks

---

## 📒 Results log

Newest first. Every experiment goes here, wins and losses.

### 2026-12-27: Do lineups help? (big five leagues, 12,175 matches)

Weights fitted on 2019-20 to 2023-24, then checked on 3,924 later matches (2024-25 to November 2026).
1X2 log loss, lower is better:

| Predictor | Log loss |
|---|---|
| Our team model | 0.9870 |
| Our team model + lineups | 0.9845 |
| Closing odds | **0.9652** |

- **Lineups help our model a little:** 0.0024 better, give or take 0.0024. Nearly all of it came in 2024-25
  (0.0056). In 2025-26 it was zero, and this season it's too early to tell. The Premier League gained most.
- **The market already knows.** Added to closing odds, lineups improved nothing. So the only chance is the
  short time between the lineups coming out and the odds moving, and we haven't tested that.
- **No sign of profit.** With lineups, value picks at pre-match odds: 131 bets, ROI -13%, give or take 32%.
  Far too few to say anything except that it isn't clearly good.
- **Changing defenders costs goals, but not many.** Goals conceded against what the model expected, by how
  many of the usual defenders were missing (31,398 team matches since 2017):
  none -3%, one 0%, two +2%, three or more +4%.
- **Old player data is fine:** seven weeks out of date, it kept about three quarters of the gain.

### 2026-12-27: Do past meetings and the last 10 matches help? (12,175 matches)

Added to the team model with lineups, fitted up to 2023-24, checked on 3,924 later matches. Change in 1X2 log
loss, below zero is better:

| Added | Check seasons |
|---|---|
| Last 10 matches | -0.0002, give or take 0.0003 |
| Last 10, counting similar XIs more | -0.0001, give or take 0.0003 |
| Past meetings | +0.0003, give or take 0.0003 |
| Past meetings, counting similar XIs more | +0.0002, give or take 0.0003 |

**No.** The team ratings already contain those matches, and two teams rarely meet with the same players twice. So
`history` shows them as background and the forecast ignores them.

### 2026-12-27: Do referees matter for cards? (3,826 matches, July 2024 to November 2026)

- **Yes.** Adding the referee's record beat using the teams alone (Poisson deviance 1.187 against 1.213, a gap
  of 0.026, give or take 0.010). In the fifth of matches with the most lenient referees, the teams pointed to
  4.3 cards, we said 3.8 and there were 3.6.
- It works in Italy and Spain. In the Premier League and France it made no difference.
- We haven't tested whether the referee changes who wins, and we have no odds for card markets.

### 2026-12-27: Is the live data right? (4 to 20 December 2026, big five leagues)

- Final scores: 133 of 134 Polymarket matches could be compared with football-data.co.uk.
  All 133 scores matched.
- Closing odds: spot-checked on 4 matches, close to the bookmaker average and usually
  a little higher, because the bookmaker's margin isn't in them.
- The backtests below used bookmaker odds, so they say nothing yet about how the
  model does against Polymarket. The paper bets will.

### 2026-12-20: First backtests (2024-25 + 2025-26, big five leagues, ~3,500 matches)

1X2 log loss, lower is better (a coin flip over 3 outcomes is 1.099):

| Predictor | Log loss |
|---|---|
| Our model alone | 0.991 |
| Bookmaker average odds (margin removed) | **0.971** |
| 75% market + 25% model | 0.974 |

Paper betting at average pre-match odds, quarter Kelly:

| Market weight | Min edge | Bets | ROI | Avg CLV |
|---|---|---|---|---|
| 0.00 (pure model) | 5% | 3,171 | −8.6% | −2.6% |
| 0.50 | 5% | 1,102 | −8.2% | −2.8% |
| 0.75 | 5% | 164 | −12.9% | −2.8% |
| 0.75 | 10% | 28 | +16.0% | −4.5% (tiny sample, luck) |

**What we learned:**
- The market is sharper than our model. Expected for v1.
- Shots on target helped the model (log loss 0.995 → 0.992) vs goals only.
- CLV is negative everywhere: the odds tend to move *against* our picks, so
  the +16% row is luck, not skill. CLV doesn't lie the way small-sample ROI does.
- Default set to 75% market weight: it bets least, so loses least while we improve.

**Next experiment ideas:** proper xG data, betting at best odds, and checking
whether the edge exists in smaller leagues where bookies are less sharp.
