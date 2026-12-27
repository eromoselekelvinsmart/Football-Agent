"""Paper-trading ledger in SQLite. No real money, ever."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config, markets

SCHEMA = """
CREATE TABLE IF NOT EXISTS bets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    book          TEXT NOT NULL,          -- 'live' or a backtest name
    placed_at     TEXT NOT NULL,
    match_date    TEXT NOT NULL,
    div           TEXT NOT NULL,
    home          TEXT NOT NULL,
    away          TEXT NOT NULL,
    market        TEXT NOT NULL,
    selection     TEXT NOT NULL,
    odds          REAL NOT NULL,
    p_model       REAL,
    p_market      REAL,
    p             REAL,
    ev            REAL,
    stake         REAL NOT NULL,
    status        TEXT NOT NULL DEFAULT 'open',   -- open / won / lost
    score         TEXT,
    pnl           REAL,
    closing_odds  REAL,                           -- bookmakers, or Polymarket's middle price
    clv           REAL,                           -- odds / closing_odds - 1
    reasoning     TEXT,
    UNIQUE (book, match_date, home, away, market, selection)
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = path or config.DB_PATH
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def bankroll(con: sqlite3.Connection, book: str = "live") -> float:
    """Starting bankroll + settled P&L - money tied up in open bets."""
    row = con.execute(
        "SELECT COALESCE(SUM(pnl),0) AS pnl, "
        "COALESCE(SUM(CASE WHEN status='open' THEN stake END),0) AS open_stake "
        "FROM bets WHERE book=?", (book,)).fetchone()
    return config.STARTING_BANKROLL + row["pnl"] - row["open_stake"]


def place(con: sqlite3.Connection, *, book: str, match_date, div: str, home: str, away: str,
          market: str, selection: str, odds: float, stake: float, p_model=None, p_market=None,
          p=None, ev=None, closing_odds=None, reasoning: str | None = None,
          placed_at: str | None = None, commit: bool = True) -> int | None:
    """Record a bet. Returns its id, or None if this exact bet already exists."""
    if not stake > 0:
        raise ValueError("Stake must be positive.")
    if stake > bankroll(con, book) * config.MAX_STAKE_PCT + 0.01:
        raise ValueError(f"Stake {stake} breaks the {config.MAX_STAKE_PCT:.0%} max-stake rule.")
    cur = con.execute(
        "INSERT OR IGNORE INTO bets (book, placed_at, match_date, div, home, away, market, selection,"
        " odds, p_model, p_market, p, ev, stake, closing_odds, reasoning)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (book, placed_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
         str(pd.Timestamp(match_date).date()), div, home, away, market, selection, odds,
         p_model, p_market, p, ev, stake, closing_odds, reasoning))
    if commit:
        con.commit()
    return cur.lastrowid if cur.rowcount else None


def settle_from_results(con: sqlite3.Connection, results: pd.DataFrame, book: str = "live") -> int:
    """Settle open bets using finished matches (and record closing odds/CLV)."""
    open_bets = pd.read_sql("SELECT * FROM bets WHERE status='open' AND book=?", con, params=(book,))
    if open_bets.empty or results.empty:
        return 0
    res = results.copy()
    res["match_date"] = res["date"].dt.date.astype(str)
    merged = open_bets.merge(res, on=["match_date", "home", "away"], how="inner", suffixes=("", "_r"))
    n = 0
    for _, r in merged.iterrows():
        won = markets.settle(r["market"], r["selection"], int(r["hg"]), int(r["ag"]))
        pnl = r["stake"] * (r["odds"] - 1) if won else -r["stake"]
        col = {("1X2", "H"): "close_h", ("1X2", "D"): "close_d", ("1X2", "A"): "close_a",
               ("OU2.5", "Over"): "close_over", ("OU2.5", "Under"): "close_under"}[(r["market"], r["selection"])]
        close = r.get(col)
        close = float(close) if pd.notna(close) else (r["closing_odds"] if pd.notna(r["closing_odds"]) else None)
        clv = (r["odds"] / close - 1) if close else None
        con.execute("UPDATE bets SET status=?, score=?, pnl=?, closing_odds=?, clv=? WHERE id=?",
                    ("won" if won else "lost", f"{int(r['hg'])}-{int(r['ag'])}", round(pnl, 2),
                     close, clv, int(r["id"])))
        n += 1
    con.commit()
    return n


def bets(con: sqlite3.Connection, book: str = "live") -> pd.DataFrame:
    return pd.read_sql("SELECT * FROM bets WHERE book=? ORDER BY match_date, id", con, params=(book,))


def books(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("SELECT DISTINCT book FROM bets ORDER BY book")]


def summary(con: sqlite3.Connection, book: str = "live") -> dict:
    df = bets(con, book)
    settled = df[df["status"] != "open"]
    staked = settled["stake"].sum()
    pnl = settled["pnl"].sum()
    return {
        "book": book,
        "bets_total": int(len(df)),
        "bets_open": int((df["status"] == "open").sum()),
        "bets_settled": int(len(settled)),
        "won": int((settled["status"] == "won").sum()),
        "hit_rate": round(float((settled["status"] == "won").mean()), 3) if len(settled) else None,
        "staked": round(float(staked), 2),
        "pnl": round(float(pnl), 2),
        "roi": round(float(pnl / staked), 4) if staked else None,
        "avg_odds": round(float(settled["odds"].mean()), 2) if len(settled) else None,
        "avg_ev_at_bet": round(float(settled["ev"].mean()), 4) if len(settled) else None,
        "avg_clv": round(float(settled["clv"].dropna().mean()), 4) if settled["clv"].notna().any() else None,
        "beat_close_rate": round(float((settled["clv"].dropna() > 0).mean()), 3) if settled["clv"].notna().any() else None,
        "bankroll": round(bankroll(con, book), 2),
        "starting_bankroll": config.STARTING_BANKROLL,
    }
