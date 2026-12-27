"""Past matches from football-data.co.uk (free, no API key), and the upcoming ones.

Every season file has results, shots and odds from many bookmakers, both at
the time of publishing ("opening") and just before kick-off ("closing").
The model learns from these files. Upcoming matches and their odds come live from
Polymarket (polymarket.py) unless ODDS_SOURCE is set to "csv".
"""
from __future__ import annotations

import io
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, polymarket

USER_AGENT = "football-agent/0.1 (paper-trading research)"


def _download(url: str, dest: Path, max_age_hours: float | None) -> Path:
    """Fetch url into dest unless a fresh enough copy is cached."""
    if dest.exists():
        age_h = (time.time() - dest.stat().st_mtime) / 3600
        if max_age_hours is None or age_h < max_age_hours:
            return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
    except Exception as exc:  # network down: fall back to a stale cache if we have one
        if dest.exists():
            return dest
        raise RuntimeError(f"Could not download {url}: {exc}") from exc
    dest.write_bytes(body)
    return dest


def _read_csv(path: Path) -> pd.DataFrame:
    raw = path.read_bytes().decode("utf-8-sig", errors="replace")
    df = pd.read_csv(io.StringIO(raw), on_bad_lines="skip")
    df.columns = [c.strip() for c in df.columns]
    return df.dropna(how="all")


def _first(df: pd.DataFrame, *cols: str) -> pd.Series:
    """First non-null value across candidate columns (bookmakers differ by season)."""
    out = pd.Series(np.nan, index=df.index, dtype=float)
    for c in cols:
        if c in df.columns:
            out = out.fillna(pd.to_numeric(df[c], errors="coerce"))
    return out


def tidy(df: pd.DataFrame, season: str | None = None) -> pd.DataFrame:
    """Map football-data.co.uk columns to one stable schema."""
    out = pd.DataFrame(
        {
            "date": pd.to_datetime(df["Date"], dayfirst=True, errors="coerce"),
            "div": df["Div"].astype(str).str.strip(),
            "home": df["HomeTeam"].astype(str).str.strip(),
            "away": df["AwayTeam"].astype(str).str.strip(),
            "hg": pd.to_numeric(df.get("FTHG"), errors="coerce"),
            "ag": pd.to_numeric(df.get("FTAG"), errors="coerce"),
            "hs": pd.to_numeric(df.get("HS"), errors="coerce"),
            "as": pd.to_numeric(df.get("AS"), errors="coerce"),
            "hst": pd.to_numeric(df.get("HST"), errors="coerce"),
            "ast": pd.to_numeric(df.get("AST"), errors="coerce"),
            # Odds we "bet" at: market average when published, else Bet365.
            "odds_h": _first(df, "AvgH", "B365H", "PSH"),
            "odds_d": _first(df, "AvgD", "B365D", "PSD"),
            "odds_a": _first(df, "AvgA", "B365A", "PSA"),
            "odds_over": _first(df, "Avg>2.5", "B365>2.5", "P>2.5"),
            "odds_under": _first(df, "Avg<2.5", "B365<2.5", "P<2.5"),
            # Closing odds: the sharpest estimate of the truth. Pinnacle first.
            "close_h": _first(df, "PSCH", "AvgCH", "B365CH"),
            "close_d": _first(df, "PSCD", "AvgCD", "B365CD"),
            "close_a": _first(df, "PSCA", "AvgCA", "B365CA"),
            "close_over": _first(df, "PC>2.5", "AvgC>2.5", "B365C>2.5"),
            "close_under": _first(df, "PC<2.5", "AvgC<2.5", "B365C<2.5"),
        }
    )
    if "Time" in df.columns:
        out["time"] = df["Time"].astype(str)
    out["season"] = season
    out = out.dropna(subset=["date", "home", "away"])
    return out.sort_values("date").reset_index(drop=True)


def load_season(div: str, season: str, refresh: bool = False) -> pd.DataFrame:
    """Finished matches for one league season."""
    current = season == config.season_code()
    dest = config.DATA_DIR / "raw" / season / f"{div}.csv"
    max_age = 0 if refresh else (6 if current else None)
    path = _download(config.SEASON_URL.format(season=season, div=div), dest, max_age)
    df = tidy(_read_csv(path), season)
    return df.dropna(subset=["hg", "ag"]).reset_index(drop=True)


def load_history(div: str, seasons: list[str], refresh: bool = False) -> pd.DataFrame:
    frames = []
    for s in seasons:
        try:
            frames.append(load_season(div, s, refresh=refresh))
        except RuntimeError as exc:
            print(f"note: skipping {div} {s} ({str(exc)[:80]})", file=sys.stderr)
    if not frames:
        raise RuntimeError(f"No data for {div} {seasons}")
    return pd.concat(frames, ignore_index=True).sort_values("date").reset_index(drop=True)


def recent_seasons(n: int = 3, current: str | None = None) -> list[str]:
    s = current or config.season_code()
    out = [s]
    for _ in range(n - 1):
        out.append(config.previous_season(out[-1]))
    return list(reversed(out))


def load_fixtures(divs: list[str] | None = None, refresh: bool = False) -> pd.DataFrame:
    """Upcoming matches with current odds: live, or from football-data.co.uk/fixtures.csv."""
    if config.ODDS_SOURCE == "polymarket":
        return polymarket.fixtures(divs or list(polymarket.SERIES))
    if config.ODDS_SOURCE != "csv":
        raise ValueError(f"ODDS_SOURCE must be polymarket or csv, not {config.ODDS_SOURCE!r}.")
    dest = config.DATA_DIR / "raw" / "fixtures.csv"
    path = _download(config.FIXTURES_URL, dest, 0 if refresh else 3)
    df = tidy(_read_csv(path))
    if divs:
        df = df[df["div"].isin(divs)]
    today = pd.Timestamp.today().normalize()
    return df[df["date"] >= today].reset_index(drop=True)
