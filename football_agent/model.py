"""Dixon-Coles style Poisson model.

Each team gets an attack strength and a defensive weakness. Expected goals:

    home xG = base * home_adv * attack[home] * weakness[away]
    away xG = base *            attack[away] * weakness[home]

Older matches count less (exponential time decay), and every team is pulled
gently toward a prior (average, or a bit below average for newly promoted
teams) so a few lucky results don't make a team look elite. The Dixon-Coles
"rho" term fixes the plain Poisson model's habit of underrating 0-0 and 1-1.

Fitting uses simple closed-form updates repeated until they settle. No scipy
needed, and every line is readable: a good model to tinker with.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import lgamma, log

import numpy as np
import pandas as pd

MAX_GOALS = 10


@dataclass
class TeamRatings:
    attack: dict[str, float]
    weakness: dict[str, float]
    base: float
    home_adv: float
    rho: float
    fitted_on: pd.Timestamp
    n_matches: int
    promoted: set[str] = field(default_factory=set)

    def expected_goals(self, home: str, away: str) -> tuple[float, float]:
        a_h = self.attack.get(home, PROMOTED_PRIOR[0])
        a_a = self.attack.get(away, PROMOTED_PRIOR[0])
        d_h = self.weakness.get(home, PROMOTED_PRIOR[1])
        d_a = self.weakness.get(away, PROMOTED_PRIOR[1])
        return self.base * self.home_adv * a_h * d_a, self.base * a_a * d_h

    def score_matrix(self, home: str, away: str) -> np.ndarray:
        lh, la = self.expected_goals(home, away)
        return score_matrix(lh, la, self.rho)

    def predict(self, home: str, away: str) -> dict:
        return {"home": home, "away": away, **outcome_probs(*self.expected_goals(home, away), self.rho)}

    def table(self) -> pd.DataFrame:
        """Team ratings, best first. Net > 1 means better than an average side."""
        rows = [
            {"team": t, "attack": self.attack[t], "defence_weakness": self.weakness[t],
             "net": self.attack[t] / self.weakness[t]}
            for t in self.attack
        ]
        return pd.DataFrame(rows).sort_values("net", ascending=False).reset_index(drop=True)


AVERAGE_PRIOR = (1.0, 1.0)
PROMOTED_PRIOR = (0.82, 1.18)  # newly promoted sides are usually below average


def _pois(k: np.ndarray, lam: float) -> np.ndarray:
    return np.exp(k * log(lam) - lam - np.array([lgamma(x + 1) for x in k]))


def score_matrix(lh: float, la: float, rho: float) -> np.ndarray:
    k = np.arange(MAX_GOALS + 1)
    m = np.outer(_pois(k, lh), _pois(k, la))
    m[0, 0] *= 1 - lh * la * rho
    m[0, 1] *= 1 + lh * rho
    m[1, 0] *= 1 + la * rho
    m[1, 1] *= 1 - rho
    m = np.clip(m, 0, None)
    return m / m.sum()


def outcome_probs(lh: float, la: float, rho: float) -> dict:
    """Every probability we use, from the two sides' expected goals."""
    m = score_matrix(lh, la, rho)
    goals = np.add.outer(np.arange(MAX_GOALS + 1), np.arange(MAX_GOALS + 1))
    top = np.dstack(np.unravel_index(np.argsort(m.ravel())[::-1][:3], m.shape))[0]
    return {
        "xg_home": round(lh, 2),
        "xg_away": round(la, 2),
        "p_home": float(np.tril(m, -1).sum()),
        "p_draw": float(np.trace(m)),
        "p_away": float(np.triu(m, 1).sum()),
        "p_over": float(m[goals > 2.5].sum()),
        "p_under": float(m[goals < 2.5].sum()),
        "likely_scores": [f"{i}-{j} ({m[i, j]:.0%})" for i, j in top],
    }


def fit(
    matches: pd.DataFrame,
    as_of: pd.Timestamp | None = None,
    half_life_days: float = 300.0,
    prior_strength: float = 5.0,
    shots_weight: float = 0.5,
    iterations: int = 150,
) -> TeamRatings:
    """Fit ratings on matches played strictly before `as_of`.

    shots_weight blends real goals with "shot-based goals" (shots on target x
    the league's conversion rate). Shots are less noisy than goals, so a
    team that dominates but doesn't score is still rated well. 0 = goals only.
    """
    df = matches.dropna(subset=["hg", "ag"])
    as_of = pd.Timestamp(as_of) if as_of is not None else df["date"].max() + pd.Timedelta(days=1)
    df = df[df["date"] < as_of]
    if len(df) < 30:
        raise ValueError("Need at least 30 finished matches to fit the model.")

    teams = sorted(set(df["home"]) | set(df["away"]))
    idx = {t: i for i, t in enumerate(teams)}
    h = df["home"].map(idx).to_numpy()
    a = df["away"].map(idx).to_numpy()
    hg_real = df["hg"].to_numpy(float)
    ag_real = df["ag"].to_numpy(float)
    hg, ag = hg_real, ag_real
    if shots_weight > 0 and df[["hst", "ast"]].notna().all().all():
        hst, ast = df["hst"].to_numpy(float), df["ast"].to_numpy(float)
        conv = (hg_real.sum() + ag_real.sum()) / max(hst.sum() + ast.sum(), 1)
        hg = (1 - shots_weight) * hg_real + shots_weight * conv * hst
        ag = (1 - shots_weight) * ag_real + shots_weight * conv * ast
    age = (as_of - df["date"]).dt.days.to_numpy(float)
    w = np.exp(-np.log(2) * age / half_life_days)
    n = len(teams)

    # Teams that only show up in the latest season are treated as promoted.
    latest_season_start = df["date"].max() - pd.Timedelta(days=300)
    first_seen = pd.concat([df[["home", "date"]].rename(columns={"home": "t"}),
                            df[["away", "date"]].rename(columns={"away": "t"})]).groupby("t")["date"].min()
    has_older_data = df["date"].min() < latest_season_start - pd.Timedelta(days=60)
    promoted = {t for t, d in first_seen.items() if has_older_data and d > latest_season_start}
    prior_att = np.array([PROMOTED_PRIOR[0] if t in promoted else 1.0 for t in teams])
    prior_wk = np.array([PROMOTED_PRIOR[1] if t in promoted else 1.0 for t in teams])

    att = prior_att.copy()
    wk = prior_wk.copy()
    base, home_adv = 1.3, 1.15
    k = prior_strength
    scored = np.bincount(h, w * hg, n) + np.bincount(a, w * ag, n)
    conceded = np.bincount(h, w * ag, n) + np.bincount(a, w * hg, n)

    for _ in range(iterations):
        exp_att = np.bincount(h, w * base * home_adv * wk[a], n) + np.bincount(a, w * base * wk[h], n)
        att = (scored + k * prior_att) / (exp_att + k)
        exp_wk = np.bincount(a, w * base * home_adv * att[h], n) + np.bincount(h, w * base * att[a], n)
        wk = (conceded + k * prior_wk) / (exp_wk + k)
        home_adv = (w * hg).sum() / (w * base * att[h] * wk[a]).sum()
        base = (w * (hg + ag)).sum() / (w * (home_adv * att[h] * wk[a] + att[a] * wk[h])).sum()

    lam_h = base * home_adv * att[h] * wk[a]
    lam_a = base * att[a] * wk[h]
    rho = _fit_rho(hg_real, ag_real, lam_h, lam_a, w)

    return TeamRatings(
        attack={t: float(att[i]) for t, i in idx.items()},
        weakness={t: float(wk[i]) for t, i in idx.items()},
        base=float(base),
        home_adv=float(home_adv),
        rho=rho,
        fitted_on=as_of,
        n_matches=len(df),
        promoted=promoted,
    )


def _fit_rho(hg, ag, lh, la, w) -> float:
    best, best_ll = 0.0, -np.inf
    for rho in np.arange(-0.25, 0.101, 0.01):
        tau = np.ones_like(lh)
        tau = np.where((hg == 0) & (ag == 0), 1 - lh * la * rho, tau)
        tau = np.where((hg == 0) & (ag == 1), 1 + lh * rho, tau)
        tau = np.where((hg == 1) & (ag == 0), 1 + la * rho, tau)
        tau = np.where((hg == 1) & (ag == 1), 1 - rho, tau)
        if (tau <= 0).any():
            continue
        ll = (w * np.log(tau)).sum()
        if ll > best_ll:
            best, best_ll = float(rho), ll
    return round(best, 3)


def log_loss(p: dict, hg: int, ag: int) -> float:
    key = "p_home" if hg > ag else "p_draw" if hg == ag else "p_away"
    return -log(max(p[key], 1e-9))


__all__ = ["TeamRatings", "fit", "score_matrix", "outcome_probs", "log_loss"]
