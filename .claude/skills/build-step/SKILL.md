---
name: build-step
description: Build the next roadmap step in small slices, with the person's approval before building.
argument-hint: "[what to build; blank means the next step in OBJECTIVES.md]"
disable-model-invocation: true
---

Build: $ARGUMENTS (if that's blank, take the next unticked item in OBJECTIVES.md).

1. **Understand.** Read OBJECTIVES.md and the code involved. Change nothing yet.
2. **Plan.** Show at most five slices. Each one works on its own and has a check
   that proves it. Name the files, and any choice that's the person's to make.
   Then stop and wait for a yes.
3. **Build one slice.** Write the test with the code and run it. Say in two or
   three plain sentences what changed and why, and show it working. Coach the
   person through saving it to GitHub (see AGENTS.md), then ask whether to carry
   on, change something, or stop.
4. **Review.** After the last slice, run the `reviewer` subagent. Fix what's real,
   and say what you chose not to fix.
5. **Record.** Tick the item in OBJECTIVES.md, set the current step, and add any
   experiment to the results log. Update README.md if a command changed.
   That gets saved to GitHub too.

If a slice turns out bigger than planned, stop and say so.
