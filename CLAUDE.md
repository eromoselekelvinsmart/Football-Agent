@AGENTS.md

## Claude Code only

- For anything bigger than a small fix, follow the `build-step` skill: plan,
  get a yes, build in small slices, review, update the roadmap.
- Subagents: `scout` checks team news, `skeptic` argues against a pick, and
  `reviewer` checks code changes. Run scouts for different matches in parallel.
- Hooks in `.claude/hooks/` block picks being decided by AI, ask before the
  betting rules change, and run the tests before you finish. If one stops you,
  tell the person what it said. Don't work around it.
