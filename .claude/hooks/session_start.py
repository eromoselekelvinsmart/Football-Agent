"""SessionStart hook: tell Claude where we are, and what's waiting for a person.

Whatever this prints is added to Claude's context when a session opens.
"""
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding="utf-8")

roadmap = (ROOT / "OBJECTIVES.md").read_text(encoding="utf-8")
step = re.search(r"\*\*Current step: (.+?)\*\*", roadmap)
if step:
    print(f"Roadmap position (OBJECTIVES.md): step {step.group(1)}")

db = ROOT / "data" / "ledger.sqlite"
if db.exists():
    try:
        with closing(sqlite3.connect(db)) as con:
            n = con.execute("SELECT COUNT(*) FROM proposals WHERE status='pending'").fetchone()[0]
        if n:
            print(f"Undecided picks: {n}. The person reviews them with: python -m football_agent review")
    except sqlite3.OperationalError:
        pass  # no picks have been proposed yet
