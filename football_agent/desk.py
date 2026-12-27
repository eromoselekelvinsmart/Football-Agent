"""The review screen: what you see when you run `python -m football_agent review`."""
from __future__ import annotations

import sqlite3
import sys

from . import config, ledger, review

NAMES = {"H": "home win", "D": "draw", "A": "away win", "Over": "over 2.5 goals", "Under": "under 2.5 goals"}


def require_person() -> None:
    """Decisions need a real terminal. AI tools usually run commands without one.

    This stops accidents, not a determined program. The hooks in .claude/ are
    the other half of the protection.
    """
    if not sys.stdin.isatty():
        raise SystemExit("This one is for a person. Open your own terminal and run it there.")


def describe(p: dict) -> str:
    return (f"#{p['id']}  {p['match_date']}  {p['home']} v {p['away']}  ({config.LEAGUES.get(p['div'], p['div'])})\n"
            f"    Pick: {NAMES[p['selection']]} at {p['odds']}, stake {p['stake']:.2f}, from {p['source']}\n"
            f"    Chance: model {p['p_model']:.0%}, bookmakers {p['p_market']:.0%}, blended {p['p']:.0%}. "
            f"EV {p['ev']:+.1%}\n"
            f"    Why: {p['reasoning']}")


def _number(prompt: str, default: float) -> float:
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            return float(raw)
        except ValueError:
            print("  Type a number, or press Enter to keep it.")


def run(con: sqlite3.Connection) -> None:
    picks = review.pending(con)
    if not picks:
        print("Nothing waiting for you. The queue is empty.")
        return
    print(f"{len(picks)} waiting. Bankroll {ledger.bankroll(con):.2f}. You have the final say.\n")
    for p in picks:
        print(describe(p))
        while True:
            choice = input("    [a]pprove  [e]dit  [r]eject  [s]kip  [q]uit > ").strip().lower()[:1]
            if choice == "q":
                return
            if choice == "s":
                break
            try:
                if choice == "r":
                    review.reject(con, p["id"], input("    Why not? (optional) ").strip() or None)
                    print("    Rejected.")
                elif choice in ("a", "e"):
                    stake, odds = p["stake"], p["odds"]
                    if choice == "e":
                        stake, odds = _number("    Stake", stake), _number("    Odds", odds)
                    note = input("    Note to self? (optional) ").strip() or None
                    done = review.approve(con, p["id"], stake=stake, odds=odds, note=note)
                    print(f"    In the ledger: {done['stake']:.2f} at {done['odds']}.")
                else:
                    continue
            except ValueError as exc:
                print(f"    {exc}")
                continue
            break
        print()
