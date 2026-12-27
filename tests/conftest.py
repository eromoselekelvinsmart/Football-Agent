"""A tiny made-up league served from local files, so tests need no internet."""
from datetime import timedelta

import numpy as np
import pandas as pd
import pytest

from football_agent import config, pipeline

TEAMS = [f"T{i}" for i in range(10)]


@pytest.fixture
def league(tmp_path, monkeypatch):
    """Division E0: two seasons of results, and T9 v T0 in two days at generous odds."""
    rng = np.random.default_rng(0)
    today = pd.Timestamp.today().normalize()
    for season in (config.season_code(), config.previous_season(config.season_code())):
        old = season != config.season_code()
        rows = []
        for w in range(1, 21):
            order = rng.permutation(10)
            for h, a in zip(order[::2], order[1::2]):
                rows.append({"Div": "E0", "Date": (today - timedelta(days=7 * w + 365 * old)).strftime("%d/%m/%Y"),
                             "HomeTeam": TEAMS[h], "AwayTeam": TEAMS[a],
                             "FTHG": rng.poisson(0.6 + 0.25 * h), "FTAG": rng.poisson(0.5 + 0.2 * a),
                             "HST": rng.poisson(2 + h / 2), "AST": rng.poisson(2 + a / 2)})
        (tmp_path / season).mkdir()
        pd.DataFrame(rows).to_csv(tmp_path / season / "E0.csv", index=False)

    def fixture(days, home, away, time="15:00"):
        return {"Div": "E0", "Date": (today + timedelta(days=days)).strftime("%d/%m/%Y"), "Time": time,
                "HomeTeam": home, "AwayTeam": away, "AvgH": 3.0, "AvgD": 3.4, "AvgA": 2.4,
                "Avg>2.5": 1.9, "Avg<2.5": 1.9}

    pd.DataFrame([fixture(2, "T9", "T0"), fixture(0, "T8", "T1", "00:00")]).to_csv(tmp_path / "fixtures.csv", index=False)
    monkeypatch.setattr(config, "ODDS_SOURCE", "csv")
    monkeypatch.setattr(config, "SEASON_URL", tmp_path.as_uri() + "/{season}/{div}.csv")
    monkeypatch.setattr(config, "FIXTURES_URL", (tmp_path / "fixtures.csv").as_uri())
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.sqlite")
    pipeline._ratings.cache_clear()
    yield tmp_path
    pipeline._ratings.cache_clear()
