"""The human desk: every pick waits here until a person decides.

    AI or rules  --propose-->  pending  --person approves-->  paper ledger
                                        --person rejects--->  kept, never bet

The AI can only add to the queue. Approving, editing, rejecting and adding a
pick of your own are for a person, through the command line. Some rules hold
for everyone, people included: stakes are capped, and nobody can bet on a match
that has already kicked off.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from . import config, ledger, markets, pipeline

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL,
    source        TEXT NOT NULL,          -- ai / rules / human
    match_date    TEXT NOT NULL,
    kickoff       TEXT,                   -- UTC, NULL when the data has no time
    div           TEXT NOT NULL,
    home          TEXT NOT NULL,
    away          TEXT NOT NULL,
    market        TEXT NOT NULL,
    selection     TEXT NOT NULL,
    odds          REAL NOT NULL,          -- as proposed; the ledger has what was bet
    p_model       REAL,
    p_market      REAL,
    p             REAL,
    ev            REAL,
    stake         REAL NOT NULL,
    reasoning     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending / approved / rejected
    decided_at    TEXT,
    decision_note TEXT,
    edited        INTEGER NOT NULL DEFAULT 0,
    bet_id        INTEGER REFERENCES bets(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_pick ON proposals
    (match_date, home, away, market, selection) WHERE status = 'pending';
"""

UK = ZoneInfo("Europe/London")  # football-data.co.uk lists kick-offs in UK time


def connect(path=None) -> sqlite3.Connection:
    con = ledger.connect(path)
    con.executescript(SCHEMA)
    return con


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _kickoff(match_date, time) -> str | None:
    try:
        clock = datetime.strptime(str(time).strip(), "%H:%M").time()
    except ValueError:
        return None
    local = datetime.combine(pd.Timestamp(match_date).date(), clock, tzinfo=UK)
    return local.astimezone(timezone.utc).isoformat(timespec="minutes")


def has_started(match_date: str, kickoff: str | None) -> bool:
    """With no kick-off time, only days before the match count as safe."""
    if kickoff:
        return _now() >= datetime.fromisoformat(kickoff)
    return _now().astimezone(UK).date().isoformat() >= match_date


def _find(cands: pd.DataFrame, home: str, away: str, market: str, selection: str) -> dict:
    if not cands.empty:
        hit = cands[(cands["home"] == home) & (cands["away"] == away)
                    & (cands["market"] == market) & (cands["selection"] == selection)]
        if not hit.empty:
            return hit.iloc[0].to_dict()
    raise ValueError(f"No upcoming fixture with odds for {home} v {away}, {market} {selection}. "
                     "Names must match the scan exactly.")


def _queue(con: sqlite3.Connection, c: dict, source: str, stake: float, reasoning: str) -> int:
    match_date = str(pd.Timestamp(c["date"]).date())
    kickoff = _kickoff(match_date, c.get("time"))
    if has_started(match_date, kickoff):
        raise ValueError(f"{c['home']} v {c['away']} has started, or is today with no kick-off time listed.")
    key = (match_date, c["home"], c["away"], c["market"], c["selection"])
    same_pick = "match_date=? AND home=? AND away=? AND market=? AND selection=?"
    # A person may change their mind. The AI and the rules may not ask twice.
    states = "('pending','approved')" if source == "human" else "('pending','approved','rejected')"
    old = con.execute(f"SELECT id, status FROM proposals WHERE {same_pick} AND status IN {states}", key).fetchone()
    if old:
        raise ValueError(f"This pick is already #{old['id']} ({old['status']}).")
    if con.execute(f"SELECT 1 FROM bets WHERE book='live' AND {same_pick}", key).fetchone():
        raise ValueError("This bet is already in the ledger.")
    cur = con.execute(
        "INSERT INTO proposals (created_at, source, match_date, kickoff, div, home, away, market, selection,"
        " odds, p_model, p_market, p, ev, stake, reasoning) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (_now().isoformat(timespec="seconds"), source, match_date, kickoff, c["div"], c["home"], c["away"],
         c["market"], c["selection"], c["odds"], c["p_model"], c["p_market"], c["p"], c["ev"], stake, reasoning))
    con.commit()
    return cur.lastrowid


def propose(con: sqlite3.Connection, div: str, home: str, away: str, market: str, selection: str,
            reasoning: str, candidates: pd.DataFrame | None = None) -> dict:
    """The AI's way in. It picks and explains; odds, EV and stake come from our own numbers.

    candidates replaces the usual scan, for example with numbers that know the lineups.
    """
    if not reasoning.strip():
        raise ValueError("Give a reason, so the person reviewing has something to judge.")
    if candidates is None:
        candidates = pipeline.scan([div], ledger.bankroll(con))
    c = _find(candidates, home, away, market, selection)
    if not c["value"] or c["stake"] <= 0:
        raise ValueError(f"Not a value pick: EV is {c['ev']:+.1%} at odds {c['odds']}. The rules need EV of at "
                         f"least {config.MIN_EDGE:.0%} and odds up to {config.MAX_ODDS:g}.")
    return get(con, _queue(con, c, "ai", c["stake"], reasoning.strip()))


def propose_by_rules(con: sqlite3.Connection, divs: list[str]) -> tuple[list[dict], list[str]]:
    """Queue every value pick, no AI involved. Returns (queued, reasons for skipping)."""
    return queue_value(con, pipeline.scan(divs, ledger.bankroll(con)), "Passes the value rules.")


def queue_value(con: sqlite3.Connection, cands: pd.DataFrame, reasoning: str) -> tuple[list[dict], list[str]]:
    """Queue the candidates that pass the value rules, for a person to decide."""
    queued, skipped = [], []
    if cands.empty:
        return queued, skipped
    for _, c in cands[cands["value"] & (cands["stake"] > 0)].sort_values("ev", ascending=False).iterrows():
        try:
            queued.append(get(con, _queue(con, c.to_dict(), "rules", c["stake"], reasoning)))
        except ValueError as exc:
            skipped.append(f"{c['home']} v {c['away']} {c['market']} {c['selection']}: {exc}")
    return queued, skipped


def add_human_pick(con: sqlite3.Connection, div: str, home: str, away: str, market: str, selection: str,
                   stake: float, reasoning: str, odds: float | None = None) -> dict:
    """Your own pick goes straight to the ledger. It may go against the model: that's the point."""
    c = _find(pipeline.scan([div], ledger.bankroll(con)), home, away, market, selection)
    pid = _queue(con, c, "human", stake, reasoning.strip() or "My own pick.")
    try:
        return approve(con, pid, odds=odds)
    except ValueError:
        con.execute("DELETE FROM proposals WHERE id=? AND status='pending'", (pid,))
        con.commit()
        raise


def get(con: sqlite3.Connection, proposal_id: int) -> dict:
    row = con.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
    if row is None:
        raise ValueError(f"There is no pick #{proposal_id}.")
    return dict(row)


def pending(con: sqlite3.Connection) -> list[dict]:
    """Picks still waiting for a person. Ones whose match has started are left out."""
    rows = con.execute("SELECT * FROM proposals WHERE status='pending' ORDER BY match_date, kickoff, id")
    return [dict(r) for r in rows if not has_started(r["match_date"], r["kickoff"])]


def approve(con: sqlite3.Connection, proposal_id: int, stake: float | None = None,
            odds: float | None = None, note: str | None = None) -> dict:
    """Move a pick into the ledger, with your stake or odds if you changed them."""
    pick = get(con, proposal_id)
    if pick["status"] != "pending":
        raise ValueError(f"Pick #{proposal_id} is already {pick['status']}.")
    if has_started(pick["match_date"], pick["kickoff"]):
        raise ValueError(f"Too late: {pick['home']} v {pick['away']} has started, "
                         "or is today with no kick-off time listed.")
    final_stake = pick["stake"] if stake is None else stake
    final_odds = pick["odds"] if odds is None else odds
    if not 1 < final_odds < 1000:
        raise ValueError("Decimal odds must be above 1.")
    edited = final_stake != pick["stake"] or final_odds != pick["odds"]
    try:
        # Claim the pick first, so two approvals at once can't both place a bet.
        claimed = con.execute("UPDATE proposals SET status='approved', decided_at=?, decision_note=?, edited=?"
                              " WHERE id=? AND status='pending'",
                              (_now().isoformat(timespec="seconds"), note, int(edited), proposal_id)).rowcount
        if not claimed:
            raise ValueError(f"Pick #{proposal_id} was just decided somewhere else.")
        bet_id = ledger.place(
            con, book="live", match_date=pick["match_date"], div=pick["div"], home=pick["home"],
            away=pick["away"], market=pick["market"], selection=pick["selection"], odds=final_odds,
            stake=final_stake, p_model=pick["p_model"], p_market=pick["p_market"], p=pick["p"],
            ev=round(pick["p"] * final_odds - 1, 4), commit=False,
            reasoning=f"{pick['source']}: {pick['reasoning']}" + (f" | me: {note}" if note else ""))
        if bet_id is None:
            raise ValueError("This bet is already in the ledger.")
        con.execute("UPDATE proposals SET bet_id=? WHERE id=?", (bet_id, proposal_id))
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {**get(con, proposal_id), "stake": final_stake, "odds": final_odds,
            "ev": round(pick["p"] * final_odds - 1, 4)}


def reject(con: sqlite3.Connection, proposal_id: int, note: str | None = None) -> dict:
    n = con.execute("UPDATE proposals SET status='rejected', decided_at=?, decision_note=?"
                    " WHERE id=? AND status='pending'",
                    (_now().isoformat(timespec="seconds"), note, proposal_id)).rowcount
    con.commit()
    pick = get(con, proposal_id)
    if not n:
        raise ValueError(f"Pick #{proposal_id} is already {pick['status']}.")
    return pick


def scoreboard(con: sqlite3.Connection) -> list[dict]:
    """How approved picks are doing, split by who came up with them."""
    rows = con.execute(
        "SELECT p.source, COUNT(*) AS bets, SUM(b.status!='open') AS settled, SUM(b.status='won') AS won,"
        " ROUND(SUM(b.pnl), 2) AS pnl, ROUND(AVG(b.clv), 4) AS avg_clv, SUM(p.edited) AS edited_by_you"
        " FROM proposals p JOIN bets b ON b.id = p.bet_id GROUP BY p.source ORDER BY p.source")
    return [dict(r) for r in rows]
