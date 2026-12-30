import sqlite3
from types import SimpleNamespace

import pandas as pd
import pytest

from football_agent import config, diary, managers

A, B, C = "Arsenal", "Chelsea", "Everton"


class Boss:
    """Arsenal change manager in the middle of the past season."""

    def on(self, team, day):
        return team + (" new" if team == A and pd.Timestamp(day) >= pd.Timestamp("2025-12-01") else " boss")


def season(start: str, rounds: int = 1, first_id: int = 1) -> dict:
    """Three teams who all meet home and away, `rounds` times over, one match a week."""
    pairs = [(h, a) for h in (A, B, C) for a in (A, B, C) if h != a] * rounds
    m = pd.DataFrame([{"match_id": first_id + i, "date": pd.Timestamp(start) + pd.Timedelta(weeks=4 * i // rounds), "home": h, "away": a,
                       "hg": 2, "ag": 1, "hx": 1.5, "ax": 0.5} for i, (h, a) in enumerate(pairs)])
    apps = []
    for g in m.itertuples():
        for t in (g.home, g.away):
            base = (A, B, C).index(t) * 10
            apps.append((g.match_id, t, base, f"{t} Starter", "forward", 1, 60, 0.4, 0.1))
            apps.append((g.match_id, t, base + 1, f"{t} Sub", None, 0, 30, 0.2, 0.0))
    return {"matches": m, "apps": pd.DataFrame(apps, columns=["match_id", "team", "player_id", "name", "grp", "started", "minutes", "xg", "xa"])}


def join(*parts):
    return {k: pd.concat([p[k] for p in parts], ignore_index=True) for k in ("matches", "apps")}


@pytest.fixture
def world(monkeypatch):
    now = SimpleNamespace(data=None)
    monkeypatch.setattr(config, "season_code", lambda d=None, real=config.season_code: real(d) if d else "2627")
    monkeypatch.setattr(managers, "load", Boss)
    monkeypatch.setattr(diary.matchdata, "load", lambda div: now.data)
    now.con = diary.connect(":memory:")
    now.count = lambda table, s: now.con.execute(f"SELECT COUNT(*) FROM {table} WHERE season=?", (s,)).fetchone()[0]
    return now


def test_a_block_is_stored_after_10_matches(world):
    world.data = season("2026-08-15", rounds=3)  # 12 matches each
    r = diary.update(world.con, "E0")
    assert r["matches"] == 18 and r["blocks"] == 3 and not r["closed"]
    b = diary.blocks(world.con, "E0", A, 0)
    assert set(b["block"]) == {1} and b["matches"].sum() == 10 and b["xg"].sum() == pytest.approx(4.0)
    world.data["matches"] = world.data["matches"].iloc[:12]  # 8 each
    assert diary.update(world.con, "E0")["blocks"] == 0


def test_a_finished_season_keeps_only_the_manager_records(world):
    old, new = season("2025-09-01"), season("2026-08-15", first_id=100)
    world.data = join(old, new)
    for _ in range(2):  # running it twice changes nothing
        assert diary.update(world.con, "E0")["closed"] == ["2526"]
        assert world.count("player_matches", "2526") == world.count("blocks", "2526") == 0
        assert world.count("player_matches", "2627") == len(new["apps"])
    kept = pd.read_sql("SELECT * FROM manager_records WHERE team='Arsenal' AND player_id=0", world.con)
    assert set(kept["manager"]) == {"Arsenal boss", "Arsenal new"} and kept["minutes"].sum() == 4 * 60
    both = diary.by_manager(world.con, "E0", A, 0).set_index("manager")
    assert both["matches"].sum() == 8  # last season's record plus this season's matches
    assert both.loc["Arsenal boss", "xg_xa_per90"] == pytest.approx(0.75)


def test_the_records_outlive_the_download(world):
    world.data = join(season("2025-09-01"), season("2026-08-15", first_id=100))
    diary.update(world.con, "E0")
    world.data = season("2026-08-15", first_id=100)  # the old season has left the lineup data
    diary.update(world.con, "E0")
    assert world.count("manager_records", "2526") > 0


def test_a_season_with_missing_matches_is_not_deleted(world):
    old = season("2025-09-01")
    old["matches"] = old["matches"].iloc[:-3]
    world.data = join(old, season("2026-08-15", first_id=100))
    r = diary.update(world.con, "E0")
    assert r["waiting"] == ["2526"] and not r["closed"]
    assert world.count("player_matches", "2526") > 0 and world.count("manager_records", "2526") == 0


def test_an_awarded_match_does_not_block_closing(world):
    old = season("2025-09-01")
    old["matches"] = old["matches"].iloc[1:]  # decided by the league, so never listed
    world.data = join(old, season("2026-08-15", first_id=100))
    assert diary.update(world.con, "E0")["closed"] == ["2526"]


def test_a_failure_while_closing_deletes_nothing(world, monkeypatch):
    old = season("2025-09-01")
    part = {"matches": old["matches"].iloc[:-3], "apps": old["apps"]}
    world.data = part
    diary.update(world.con, "E0")
    before = world.count("player_matches", "2526")
    world.data = old
    monkeypatch.setattr(diary, "_write", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("disk full")))
    with pytest.raises(sqlite3.OperationalError):
        diary.update(world.con, "E0")
    assert world.count("player_matches", "2526") == before


def test_one_player_can_be_looked_up(world):
    world.data = season("2026-08-15", rounds=3)
    with pytest.raises(ValueError, match="empty"):
        diary.show(world.con, "E0", A)
    diary.update(world.con, "E0")
    r = diary.show(world.con, "E0", "Arsenal FC", "arsenal sub")
    assert r["team"] == A and set(r["by_manager"]["player"]) == {"Arsenal Sub"}
    with pytest.raises(ValueError, match="No single"):
        diary.show(world.con, "E0", A, "Nobody")


def table(*rows):
    return pd.DataFrame(rows, columns=managers.COLUMNS)


def test_managers_by_day():
    m = managers.Managers(table((A, "Old", "2024-01-01", "2025-01-10"), (A, "New", "2025-01-10", None), (B, "One", "2025-01-01", None), (B, "Two", "2025-01-01", None)),
                          table((A, "Caretaker", "2025-03-01", "2025-03-07")))
    assert [m.on(A, d) for d in ("2024-06-01", "2025-01-10", "2025-03-03", "2025-03-08")] == ["Old", "New", "Caretaker", "New"]
    assert m.on(A, "2023-06-01") == m.on(B, "2025-02-01") == m.on("Leeds", "2025-02-01") == managers.UNKNOWN


def test_rough_dates_are_read_carefully():
    assert managers._day("2025-06-01T00:00:00Z", "10", True) == "2025-06-30"
    assert managers._day("2025-06-01T00:00:00Z", "10", False) == "2025-07-01"
    assert managers._day("2025-01-01T00:00:00Z", "9", True) == "2025-01-01"
    assert managers._day("2025-01-01T00:00:00Z", "9", False) == "2026-01-01"
    assert managers._day("2025-06-07T00:00:00Z", "11", False) == "2025-06-07" and managers._day(None, None, True) is None


def test_our_managers_file_is_valid(monkeypatch):
    monkeypatch.setattr(managers, "_wikidata", lambda: table())
    monkeypatch.setattr(managers, "corrections_path", lambda: managers.Path(__file__).parent.parent / "managers.csv")
    assert managers.load().on("Ath Bilbao", "2024-05-01") == "Ernesto Valverde"
