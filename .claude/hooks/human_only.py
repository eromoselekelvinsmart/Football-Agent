"""PreToolUse hook: keeps the human decisions human.

Runs before Claude uses a shell or edits a file. It can answer "deny" (blocked,
and Claude is told why) or "ask" (you get a yes/no prompt). Printing nothing
means "no opinion", and the normal permission rules apply.

It catches slips, not sabotage. A determined program could get around it.
"""
import json
import re
import sys

DECIDE = re.compile(r"football_agent\b[^\n;|&]*\s(review|approve|reject|add)\b")
LEDGER = re.compile(r"ledger\.sqlite|\breview\.(approve|reject|add_human_pick)\b|\bledger\.place\b")
SEARCH_ONLY = re.compile(r"\s*(git (diff|log|show|grep|status)|grep|rg|ls|dir)\b[^;|&<>`$\n]*")
GUARDRAILS = re.compile(r"(football_agent/config\.py|\.claude/settings[^/]*\.json|\.claude/hooks/[^/]+)$")


def decide(tool: str, args: dict) -> tuple[str, str] | None:
    command = args.get("command")
    if isinstance(command, str):
        if SEARCH_ONLY.fullmatch(command):
            return None
        if DECIDE.search(command):
            return "deny", ("Decisions on picks belong to the person. Ask them to run this in their own terminal: "
                            "python -m football_agent review")
        if LEDGER.search(command):
            return "deny", "Don't touch the ledger directly. Use the football MCP tools to read it or propose a pick."
        return None
    path = str(args.get("file_path", "")).replace("\\", "/")
    if path.endswith(".sqlite"):
        return "deny", "Don't touch the ledger directly."
    if GUARDRAILS.search(path):
        return "ask", "This file holds the betting rules or the safety hooks. Check the change before you say yes."
    return None


if __name__ == "__main__":
    event = json.load(sys.stdin)
    answer = decide(event.get("tool_name", ""), event.get("tool_input") or {})
    if answer:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": answer[0],
            "permissionDecisionReason": answer[1],
        }}))
