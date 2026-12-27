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

### Step 5: Make the model sharper (pick any, they're the fun part)
- [ ] Tune half-life / shots weight / prior per league
- [ ] Better xG data (Understat / FBref) instead of shots on target
- [ ] Line-up and injury adjustments
- [ ] Bet at the *best* available odds, not the average
- [ ] More markets: Asian handicap, BTTS
- [ ] Probability calibration plots

### Step 6: Automate
- [ ] Scheduled run: scan Friday, settle Monday, weekly report
- [ ] Notifications for new value picks

---

## 📒 Results log

Newest first. Every experiment goes here, wins and losses.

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
