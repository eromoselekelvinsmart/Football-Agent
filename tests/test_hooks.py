import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).parents[1] / ".claude" / "hooks" / "human_only.py"


def ask_hook(**tool_input):
    out = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_name": "Any", "tool_input": tool_input}),
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else None


@pytest.mark.parametrize("command", [
    "python -m football_agent approve 3",
    "cd x && python -m football_agent reject 3 --note no",
    "echo a | python -m football_agent review",
    "sqlite3 data/ledger.sqlite 'update bets set pnl=1'",
    "python -c 'from football_agent import review; review.approve(con, 1)'",
    "git log; python -m football_agent approve 3",
])
def test_blocks_deciding_for_you(command):
    assert ask_hook(command=command) == "deny"


@pytest.mark.parametrize("command", [
    "python -m football_agent scan --leagues E0", "python -m football_agent pending",
    "python -m football_agent propose", "pytest -q tests/test_review.py", "git diff football_agent/review.py",
    "git add football_agent/review.py", "grep -rn ledger.place football_agent",
])
def test_leaves_normal_work_alone(command):
    assert ask_hook(command=command) is None


def test_guardrail_edits_ask_first():
    assert ask_hook(file_path="C:\\me\\football-agent\\football_agent\\config.py") == "ask"
    assert ask_hook(file_path="/x/.claude/hooks/human_only.py") == "ask"
    assert ask_hook(file_path="/x/data/ledger.sqlite") == "deny"
    assert ask_hook(file_path="/x/football_agent/model.py") is None
