---
name: matchday
description: Research this week's value picks and queue the good ones for the person to review.
argument-hint: "[league codes, e.g. E0 SP1]"
disable-model-invocation: true
---

Prepare picks for these leagues: $ARGUMENTS (if that's blank, use E0 only).

1. Call `upcoming_picks` for each league. If there are none, say so and stop.
   A quiet week is a normal result.
2. Take the best five by EV at most. Tell the person which ones and why those.
3. Run one `scout` per match, in parallel.
4. Give each pick and its scouting notes to `skeptic`.
5. Drop what the skeptic says to drop. Queue the rest with `propose_pick`. In the
   reasoning put the case for, the best case against, and links to the news.
6. Finish with a short table of what you queued and what you dropped, then ask
   the person to run `python -m football_agent review` in their own terminal.

You stop there. The decisions are theirs.
