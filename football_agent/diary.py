"""The player diary: what every player did, match by match, and under which manager.

    during a season   every XI and every player's minutes, xG and xA are stored, and after each
                      10 matches of a team they are summed up in a block
    after a season    each player's totals under each manager are kept for good, and that season's
                      matches and blocks are deleted

It lives in data/diary.sqlite, apart from the ledger. The deleting only touches this file. The lineup
download in data/lineups/ keeps its own five seasons, because the forecasts and `history` need them.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from . import config, lineups, managers, matchdata, teams

BLOCK = 10
MAY_MISS = 2
KEEP = ["matches", "starts", "minutes", "xg", "xa", "team_xg_started", "conceded_xg_started"]
SCHEMA = """
CREATE TABLE IF NOT EXISTS player_matches (
    season TEXT, div TEXT, team TEXT, match_id INTEGER, match_date TEXT, opponent TEXT, venue TEXT, score TEXT,
    match_no INTEGER,                 -- the team's 1st, 2nd, ... league match of the season
    manager TEXT, player_id INTEGER, player TEXT, position TEXT, started INTEGER, minutes INTEGER,
    xg REAL, xa REAL,                 -- NULL when the match has no xG yet
    team_xg REAL, conceded_xg REAL,
    PRIMARY KEY (div, match_id, team, player_id)
);
CREATE TABLE IF NOT EXISTS blocks (
    season TEXT, div TEXT, team TEXT, block INTEGER, first_date TEXT, last_date TEXT,
    manager TEXT, player_id INTEGER, player TEXT, position TEXT,
    matches INTEGER, starts INTEGER, minutes INTEGER, xg REAL, xa REAL, team_xg_started REAL, conceded_xg_started REAL,
    PRIMARY KEY (season, div, team, block, manager, player_id)
);
CREATE TABLE IF NOT EXISTS manager_records (
    season TEXT, div TEXT, team TEXT, manager TEXT, first_date TEXT, last_date TEXT,
    player_id INTEGER, player TEXT, position TEXT,
    matches INTEGER, starts INTEGER, minutes INTEGER, xg REAL, xa REAL,
    team_xg_started REAL,             -- the team's xG per match when he started
    conceded_xg_started REAL,
    PRIMARY KEY (season, div, team, manager, player_id)
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = path or config.DATA_DIR / "diary.sqlite"
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _rows(div: str, d: dict, who: managers.Managers) -> pd.DataFrame:
    """One row per player per match, for every season in the lineup data."""
    m = d["matches"].sort_values(["date", "match_id"])
    sides = pd.concat([
        pd.DataFrame({"match_id": m["match_id"], "date": m["date"], "team": m[own], "opponent": m[opp], "venue": own,
                      "score": [f"{int(a)}-{int(b)}" for a, b in zip(m[f"{own[0]}g"], m[f"{opp[0]}g"])],
                      "team_xg": m[f"{own[0]}x"], "conceded_xg": m[f"{opp[0]}x"]})
        for own, opp in (("home", "away"), ("away", "home"))]).sort_values(["date", "match_id"])
    sides["season"] = [config.season_code(x.date()) for x in sides["date"]]
    sides["match_no"] = sides.groupby(["season", "team"]).cumcount() + 1
    sides["manager"] = [who.on(t, x) for t, x in zip(sides["team"], sides["date"])]
    a = d["apps"].rename(columns={"name": "player", "grp": "position"})
    # Substitutes have no position listed, so they get the one they usually start in.
    usual = a.dropna(subset=["position"]).groupby("player_id")["position"].agg(lambda s: s.value_counts().idxmax())
    a["position"] = a["position"].fillna(a["player_id"].map(usual))
    out = a.merge(sides, on=["match_id", "team"])
    out["match_date"], out["div"] = out["date"].dt.date.astype(str), div
    return out[["season", "div", "team", "match_id", "match_date", "opponent", "venue", "score", "match_no", "manager", "player_id",
                "player", "position", "started", "minutes", "xg", "xa", "team_xg", "conceded_xg"]]


def _sum_up(rows: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Totals per player for each group in `by`."""
    r = rows.assign(t=rows["team_xg"].where(rows["started"] == 1), c=rows["conceded_xg"].where(rows["started"] == 1))
    g = r.groupby([*by, "player_id"], sort=False)
    out = g.agg(player=("player", "last"), position=("position", "last"), matches=("started", "size"), starts=("started", "sum"),
                minutes=("minutes", "sum"), xg=("xg", "sum"), xa=("xa", "sum"), team_xg_started=("t", "mean"),
                conceded_xg_started=("c", "mean")).reset_index()
    span = rows.groupby(by).agg(first_date=("match_date", "min"), last_date=("match_date", "max")).reset_index()
    out = out.merge(span, on=by)
    return out.round({"xg": 3, "xa": 3, "team_xg_started": 3, "conceded_xg_started": 3})


def _finished(rows: pd.DataFrame, season: str, now: str) -> bool:
    """Is all of a past season in the data? A play-off can add a match, and one decided by the league
    instead of on the pitch is never listed, so two matches may be missing. After another year we stop waiting."""
    played = rows.groupby("team")["match_no"].max()
    missing = (2 * (len(played) - 1) - played).clip(lower=0).sum() / 2
    return season < config.previous_season(now) or missing <= MAY_MISS


def _write(con: sqlite3.Connection, table: str, df: pd.DataFrame) -> None:
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    clean = df[cols].astype(object).where(df[cols].notna(), None)
    con.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    clean.itertuples(index=False, name=None))


def update(con: sqlite3.Connection, div: str) -> dict:
    """Bring a league's diary up to date, and close every season that has ended.

    Closing a season writes the manager records first and deletes the details after, in one step: if
    anything fails, nothing changes. Running it twice gives the same result.
    """
    rows = _rows(div, matchdata.load(div), managers.load())
    now = config.season_code()
    done = {"league": div, "season": now, "matches": 0, "blocks": 0, "closed": [], "waiting": []}
    with con:
        for season, r in rows.groupby("season"):
            if season < now and _finished(r, season, now):
                records = _sum_up(r, ["season", "div", "team", "manager"])
                if records["minutes"].sum() != r["minutes"].sum() or records["matches"].sum() != len(r):
                    raise RuntimeError(f"The {season} totals don't add up, so nothing was deleted.")
                con.execute("DELETE FROM manager_records WHERE div=? AND season=?", (div, season))
                _write(con, "manager_records", records)
                con.execute("DELETE FROM player_matches WHERE div=? AND season=?", (div, season))
                con.execute("DELETE FROM blocks WHERE div=? AND season=?", (div, season))
                done["closed"].append(season)
                continue
            if season < now:
                done["waiting"].append(season)  # its last matches aren't in the data yet, so it stays as it is
            con.execute("DELETE FROM player_matches WHERE div=? AND season=?", (div, season))
            con.execute("DELETE FROM blocks WHERE div=? AND season=?", (div, season))
            _write(con, "player_matches", r)
            r = r.assign(block=(r["match_no"] - 1) // BLOCK + 1)
            full = r[r["block"] * BLOCK <= r.groupby("team")["match_no"].transform("max")]
            if len(full):
                _write(con, "blocks", _sum_up(full, ["season", "div", "team", "block", "manager"]))
            if season == now:
                done |= {"matches": r["match_id"].nunique(), "blocks": len(full[["team", "block"]].drop_duplicates())}
    done["no_manager"] = sorted({(r.team, r.season) for r in rows[rows["manager"] == managers.UNKNOWN].itertuples()})
    return done


def blocks(con: sqlite3.Connection, div: str, team: str, player_id: int | None = None) -> pd.DataFrame:
    """This season's 10-match blocks for a team."""
    q, args = "SELECT * FROM blocks WHERE div=? AND team=?", [div, team]
    if player_id is not None:
        q, args = q + " AND player_id=?", [*args, player_id]
    return pd.read_sql(q + " ORDER BY season, block, minutes DESC", con, params=args)


def by_manager(con: sqlite3.Connection, div: str, team: str, player_id: int | None = None) -> pd.DataFrame:
    """Each player's record under each manager of a team: the closed seasons plus the one being played."""
    where, args = "div=? AND team=?" + (" AND player_id=?" if player_id is not None else ""), [div, team]
    if player_id is not None:
        args.append(player_id)
    kept = pd.read_sql(f"SELECT * FROM manager_records WHERE {where}", con, params=args)
    live = pd.read_sql(f"SELECT * FROM player_matches WHERE {where}", con, params=args)
    parts = [kept] + ([_sum_up(live, ["season", "div", "team", "manager"])] if len(live) else [])
    df = pd.concat([p for p in parts if len(p)], ignore_index=True) if any(len(p) for p in parts) else kept
    if df.empty:
        return df
    # Averages are weighted by starts when seasons are added together.
    df["weight"] = df["starts"].where(df["team_xg_started"].notna(), 0)
    for c in ("team_xg_started", "conceded_xg_started"):
        df[c] = df[c].astype(float) * df["starts"]
    out = df.sort_values("last_date").groupby(["manager", "player_id"], sort=False).agg(
        player=("player", "last"), position=("position", "last"), first_date=("first_date", "min"), last_date=("last_date", "max"),
        weight=("weight", "sum"), **{c: (c, "sum") for c in KEEP}).reset_index()
    for c in ("team_xg_started", "conceded_xg_started"):
        out[c] = (out[c] / out["weight"].where(out["weight"] > 0)).round(2)
    out["xg_xa_per90"] = ((out["xg"] + out["xa"]) / out["minutes"].where(out["minutes"] > 0) * 90).round(2)
    return out.drop(columns="weight").round({"xg": 1, "xa": 1}).sort_values(["last_date", "minutes"], ascending=False).reset_index(drop=True)


def show(con: sqlite3.Connection, div: str, team: str, player: str | None = None) -> dict:
    """The stored blocks and manager records of a team, or of one player there. Doesn't update anything."""
    known = {r[0] for t in ("player_matches", "manager_records") for r in con.execute(f"SELECT DISTINCT team FROM {t} WHERE div=?", (div,))}
    if not known:
        raise ValueError(f"The {div} diary is empty. Fill it first: python -m football_agent diary --leagues {div}")
    name = team if team in known else teams.standard_name(team)
    if name not in known:
        raise ValueError(f"Unknown team: {team}. Known teams: {', '.join(sorted(known))}")
    records = by_manager(con, div, name)
    who = None
    if player:
        squad = dict(zip(records["player_id"], records["player"]))
        who = lineups.find_player(player, squad)
        if who is None:
            raise ValueError(f"No single {name} player called {player!r} in the diary. Try the full name.")
        records = records[records["player_id"] == who].reset_index(drop=True)
    return {"team": name, "blocks": blocks(con, div, name, who), "by_manager": records}
