"""Stop hook: Claude can't call it finished while the tests are failing.

Runs when Claude is about to end its turn, and only if Python files changed
since the last pass. Exit code 2 sends the failure back to Claude to fix.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from mcp_server import project_python  # noqa: E402

STAMP = ROOT / ".claude" / ".tests_passed"

event = json.load(sys.stdin)
if event.get("stop_hook_active"):
    sys.exit(0)  # we already sent Claude back once; don't loop forever

files = [ROOT / "mcp_server.py", *(ROOT / "football_agent").glob("*.py"), *(ROOT / "tests").glob("*.py"),
         *(ROOT / ".claude" / "hooks").glob("*.py")]
newest = max(f.stat().st_mtime for f in files)
if STAMP.exists() and STAMP.stat().st_mtime >= newest:
    sys.exit(0)

result = subprocess.run([project_python(), "-m", "pytest", "-q"], cwd=ROOT, capture_output=True,
                        encoding="utf-8", errors="replace")
if result.returncode == 0:
    STAMP.touch()
    sys.exit(0)
print("Tests are failing, so this isn't finished yet:\n" + (result.stdout + result.stderr)[-3000:], file=sys.stderr)
sys.exit(2)
