"""Starts the MCP server for an editor, using the project's .venv if there is one.

Editors start this with whichever Python they find first, which often isn't the
one with our packages. Only the standard library is used here for that reason.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def project_python() -> str:
    for p in (ROOT / ".venv" / "Scripts" / "python.exe", ROOT / ".venv" / "bin" / "python"):
        if p.exists():
            return str(p)
    return sys.executable


if __name__ == "__main__":
    try:
        sys.exit(subprocess.call([project_python(), "-m", "football_agent", "serve", *sys.argv[1:]], cwd=ROOT))
    except KeyboardInterrupt:
        pass
