import numpy as np
import pandas as pd

from football_agent import markets, model


def _fake_league(n_weeks=30, seed=0):
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(10)]
    strength = {t: s for t, s in zip(teams, np.linspace(0.7, 1.4, 10))}
    rows = []
    for w in range(n_weeks):
        order = rng.permutation(teams)
        for h, a in zip(order[::2], order[1::2]):
            rows.append({"date": pd.Timestamp("2025-08-01") + pd.Timedelta(days=7 * w), "home": h, "away": a,
                         "hg": rng.poisson(1.5 * strength[h] / strength[a] ** 0.5),
                         "ag": rng.poisson(1.1 * strength[a] / strength[h] ** 0.5),
                         "hst": np.nan, "ast": np.nan})
    return pd.DataFrame(rows), strength


def test_model_ranks_strong_teams_higher():
    df, strength = _fake_league()
    r = model.fit(df)
    table = r.table()
    assert table.iloc[0]["team"] in ("T9", "T8", "T7")
    assert table.iloc[-1]["team"] in ("T0", "T1", "T2")


def test_probabilities_sum_to_one():
    df, _ = _fake_league()
    p = model.fit(df).predict("T9", "T0")
    assert abs(p["p_home"] + p["p_draw"] + p["p_away"] - 1) < 1e-9
    assert abs(p["p_over"] + p["p_under"] - 1) < 1e-9
    assert p["p_home"] > p["p_away"]


def test_fair_probs_remove_margin():
    fair = markets.fair_probs([2.0, 3.4, 3.8])
    assert abs(sum(fair) - 1) < 1e-9


def test_kelly_zero_without_edge():
    assert markets.kelly_fraction(0.5, 1.9) == 0
    assert markets.kelly_fraction(0.6, 2.0) > 0


def test_settle():
    assert markets.settle("1X2", "H", 2, 1)
    assert not markets.settle("1X2", "D", 2, 1)
    assert markets.settle("OU2.5", "Over", 2, 1)
    assert markets.settle("OU2.5", "Under", 1, 1)
