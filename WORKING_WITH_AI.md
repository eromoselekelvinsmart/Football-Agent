# 🧑‍🤝‍🤖 Working on this with AI

You're the manager here. The AI scouts, argues and builds. You pick the team.

```
 you ask ──► Claude Code ──► MCP tools ──► pick queue ──► YOU ──► paper ledger
                 │                         (pending)    approve
                 ├─ scout, skeptic                      edit
                 └─ hooks watch every step              reject
```

## 1. Set up (Windows, about 10 minutes)

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/)
   and tick **Add python.exe to PATH**.
2. Get the project onto your computer (section 5 has the Git part), then open
   PowerShell in its folder:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   .venv\Scripts\activate
   pytest -q
   ```

   If PowerShell refuses to run `activate`, run
   `Set-ExecutionPolicy -Scope Process Bypass` and try it again.
3. Open the Claude app you already use and click the **Code** tab. That's Claude
   Code, so there's nothing else to install. It needs a paid Claude plan.
4. Under the prompt box choose **Local**, then **Open folder**, and pick this
   folder. If there's a **worktree** option, leave it off: a worktree is a second
   copy of the project, with its own empty ledger.
5. Set the mode to **Manual**, so Claude asks before it changes a file or runs a
   command.
6. If it asks whether you trust this folder, or want to use the **football**
   server, say yes. The hooks and the server need that.

**Prefer the terminal?** Claude Code also comes as a command. Run
`irm https://claude.ai/install.ps1 | iex` in PowerShell, open a new window in this
folder and type `claude`. Both versions read the same project files.

## 2. The tour: six things to try

| Try this in Claude Code | What you're learning |
|---|---|
| "Which instructions did you load for this project?" | **CLAUDE.md** is what Claude reads first. Ours pulls in AGENTS.md. |
| "What are today's Premier League scores?" | **Live data**: the same MCP server, reading Polymarket and Highlightly. |
| "Show me upcoming value picks in the Premier League" | **MCP server**: our Python code as tools the AI can use. |
| "Use scout on the first of those matches" | **Subagent**: a helper with its own job, tools and memory. |
| "Try running `python -m football_agent approve 1`" | **Hook**: our code steps in and says no. |
| `/matchday E0`, then `python -m football_agent review` in a terminal (Ctrl+` opens one in the app) | **Skill**: a saved recipe. The last move is yours. |

## 3. Your side of the desk

Run these in your own terminal. They refuse to run without one.

```powershell
python -m football_agent review                      # go through waiting picks
python -m football_agent approve 3 --stake 5 --odds 2.2 --note "better price"
python -m football_agent reject 3 --note "striker is injured"
python -m football_agent add --league E0 --home Arsenal --away Chelsea --pick H --stake 10 --why "derby form"
python -m football_agent summary                     # who's doing better, you or the AI?
```

- The AI can only propose picks that pass the value rules. You can disagree with
  the model.
- Stakes are capped at 2% of the bankroll for everyone, and nobody can bet after
  kick-off.
- Write down why you reject or edit. Those notes are how you'll learn whether your
  instinct beats the model.

## 4. Directing a bigger build

Type `/build-step`, or `/build-step add a bankroll chart`. Claude plans, stops for
your yes, builds one slice, shows you, and asks again. Good directions have:

- **a goal:** "I want to see whether my edits help"
- **a check:** "prove it with a test, or show me the output"
- **a limit:** "don't touch the model"

When it goes wrong, correct the plan before the code. If you give the same
correction twice, add it to AGENTS.md.

## 5. Saving to GitHub

You do this part yourself. The repository is public, so employers can see both the
code and how it grew. After each finished change:

```powershell
pytest -q                              # is everything still working?
git status                             # what changed?
git add .                              # choose what to save
git status                             # read the list: anything private in it?
git commit -m "Explain what changed"   # save it on your computer
git push                               # send it to GitHub
```

If you also changed something on the GitHub website, run `git pull` first.

A good commit message says what the change does: "Add bankroll chart", not
"update". The AI tools will suggest one and coach you, but you run the commands.

Your ledger and downloaded data stay on your computer (see `.gitignore`), so
GitHub isn't a backup of your bets.

## 6. Cursor and Copilot

They're alternatives to Claude Code. You need one of the three, not all of them.

| | Claude Code | Cursor (renamed Grok Build in Nov 2026) | GitHub Copilot in VS Code |
|---|---|---|---|
| Instructions | `CLAUDE.md` + `AGENTS.md` | `AGENTS.md` | `AGENTS.md` |
| MCP server | `.mcp.json` | `.cursor/mcp.json` | `.vscode/mcp.json` or `.mcp.json` |
| Our hooks | yes | reads them, but its docs only show allow and block, not "ask" | don't count on them |
| `/matchday`, `/build-step` | yes | may import them | don't count on them |

Open this folder in the editor, approve the `football` server when asked, and say
"show me upcoming value picks in the Premier League". Expand the tool call to
check that it really used our server.

The review queue protects you in all three, because the MCP server has no
approve tool. An AI with its own terminal could still try the command itself, so
in Cursor and Copilot read each command before you allow it.

## 7. How safe is it?

There are three layers: the AI has no approve tool, decisions need a real terminal, and
the hook blocks attempts. Together they stop accidents and overeager AI. They
aren't a lock, because any program running as you on your computer could edit the
ledger file. That's fine for paper money and not enough for real money.

## 8. Files

```
AGENTS.md                  rules every AI tool reads
CLAUDE.md                  adds the Claude Code parts
.claude/agents/            scout, skeptic, reviewer
.claude/skills/            /matchday and /build-step
.claude/hooks/             session_start, human_only, run_tests
.claude/settings.json      switches the hooks on, sets permissions
mcp_server.py              starts the server for your editor
football_agent/server.py   the tools themselves
```
