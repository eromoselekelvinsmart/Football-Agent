"""Who managed a team on a given day.

Two sources, best first:
    1. managers.csv in the project folder: corrections by a person. These always win.
    2. Wikidata (https://www.wikidata.org, public domain), kept in data/managers.csv for a week.

A day nobody covers, or that two people cover, is "unknown". It is never guessed.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd

from . import config, teams, web

SPARQL = "https://query.wikidata.org/sparql"
MAX_AGE_DAYS = 7
UNKNOWN = "unknown"
COLUMNS = ["team", "manager", "from", "to"]
QUERY = """
SELECT DISTINCT ?club ?coach ?name ?start ?startDetail ?end ?endDetail WHERE {
  VALUES ?club { %s }
  ?club p:P286 ?s.
  ?s ps:P286 ?coach; pqv:P580 [wikibase:timeValue ?start; wikibase:timePrecision ?startDetail].
  OPTIONAL { ?s pqv:P582 [wikibase:timeValue ?end; wikibase:timePrecision ?endDetail]. }
  OPTIONAL { ?coach rdfs:label ?en. FILTER(lang(?en) = "en") }
  OPTIONAL { ?coach rdfs:label ?mul. FILTER(lang(?mul) = "mul") }
  BIND(COALESCE(?en, ?mul) AS ?name)
}
"""
CLUBS = {  # our name -> Wikidata item (a few clubs have two)
    "Ajaccio": "Q270051", "Alaves": "Q223620", "Almeria": "Q10407", "Angers": "Q845137", "Arsenal": "Q9617",
    "Aston Villa": "Q18711", "Atalanta": "Q1886", "Ath Bilbao": "Q8687", "Ath Madrid": "Q8701", "Augsburg": "Q97905916",
    "Auxerre": "Q182876", "Barcelona": "Q7156", "Bayern Munich": "Q15789", "Betis": "Q8723", "Bochum": "Q105861",
    "Bologna": "Q1893", "Bournemouth": "Q19568", "Brentford": "Q19571", "Brest": "Q218372", "Brighton": "Q19453",
    "Burnley": "Q19458", "Cadiz": "Q460448", "Cagliari": "Q1900", "Celta": "Q8749", "Chelsea": "Q9616",
    "Clermont": "Q870182", "Como": "Q1120838", "Coventry": "Q19580", "Cremonese": "Q759482", "Crystal Palace": "Q19467",
    "Darmstadt": "Q479351", "Dortmund": "Q41420", "Ein Frankfurt": "Q38245", "Elche": "Q10512", "Elversberg": "Q692691",
    "Empoli": "Q6703", "Espanol": "Q8780", "Everton": "Q5794", "FC Koln": "Q104770", "Fiorentina": "Q2052",
    "Freiburg": "Q106394", "Frosinone": "Q845043", "Fulham": "Q18708", "Genoa": "Q2074", "Getafe": "Q8806",
    "Girona": "Q11945", "Granada": "Q8812", "Hamburg": "Q51974 Q97905930", "Heidenheim": "Q162251", "Hertha": "Q102720",
    "Hoffenheim": "Q22707", "Holstein Kiel": "Q157828", "Hull": "Q19477", "Inter": "Q631", "Ipswich": "Q9653",
    "Juventus": "Q1422", "La Coruna": "Q8760", "Las Palmas": "Q11979", "Lazio": "Q2609", "Le Havre": "Q328658",
    "Le Mans": "Q210864", "Lecce": "Q13391", "Leeds": "Q1128631", "Leganes": "Q856119", "Leicester": "Q19481",
    "Lens": "Q191843", "Levante": "Q8823", "Leverkusen": "Q104761", "Lille": "Q19516", "Liverpool": "Q1130849",
    "Lorient": "Q48911", "Luton": "Q18520", "Lyon": "Q704", "M'gladbach": "Q101959", "Mainz": "Q105254", "Malaga": "Q8857",
    "Mallorca": "Q8835", "Man City": "Q50602", "Man United": "Q18656", "Marseille": "Q132885", "Metz": "Q221525",
    "Milan": "Q1543", "Monaco": "Q180305", "Montpellier": "Q19513", "Monza": "Q289482", "Nantes": "Q192071",
    "Napoli": "Q2641", "Newcastle": "Q18716", "Nice": "Q185163", "Nott'm Forest": "Q19490", "Osasuna": "Q10286",
    "Oviedo": "Q271574", "Paderborn": "Q160532", "Paris FC": "Q1051013", "Paris SG": "Q483020", "Parma": "Q2693",
    "Pisa": "Q289613", "RB Leipzig": "Q702455", "Real Madrid": "Q8682", "Reims": "Q208228", "Rennes": "Q19509",
    "Roma": "Q2739", "Salernitana": "Q847587", "Sampdoria": "Q1457", "Santander": "Q12236", "Sassuolo": "Q8603",
    "Schalke 04": "Q32494", "Sevilla": "Q10329", "Sheffield United": "Q19607", "Sociedad": "Q10315",
    "Southampton": "Q18732", "Spezia": "Q8615", "St Etienne": "Q19521", "St Pauli": "Q6463", "Strasbourg": "Q126334",
    "Stuttgart": "Q4512", "Sunderland": "Q18739", "Torino": "Q2768", "Tottenham": "Q18741", "Toulouse": "Q19518 Q2422417",
    "Troyes": "Q501693", "Udinese": "Q2798", "Union Berlin": "Q141971", "Valencia": "Q10333", "Valladolid": "Q10319",
    "Vallecano": "Q10300", "Venezia": "Q501245", "Verona": "Q8639", "Villarreal": "Q12297", "Werder Bremen": "Q51976",
    "West Ham": "Q18747", "Wolfsburg": "Q101859", "Wolves": "Q19500",
}


def corrections_path() -> Path:
    return config.ROOT / "managers.csv"


def _day(value: str | None, detail: str | None, leaving: bool) -> str | None:
    """Wikidata may only know the month or the year. A start then counts from the first day we can
    be sure of. An end in a known month runs to the month's last day (seasons end in May or June),
    unless the next manager had already started; an end in a known year counts from 1 January."""
    if not value:
        return None
    day = pd.Period(value[:10], "D")
    if detail == "10":
        return str(day.asfreq("M").end_time.date()) if leaving else str((day.asfreq("M") + 1).start_time.date())
    if detail == "9":
        return f"{day.year}-01-01" if leaving else f"{day.year + 1}-01-01"
    return str(day)


def _fetch() -> pd.DataFrame:
    team_of = {item: team for team, items in CLUBS.items() for item in items.split()}
    query = QUERY % " ".join(f"wd:{item}" for item in team_of)
    rows = []
    for r in web.get_json(SPARQL, {"query": query, "format": "json"}, max_age=3600)["results"]["bindings"]:
        value = {k: v["value"] for k, v in r.items()}
        if "name" in value and value["startDetail"] in ("9", "10", "11"):
            rows.append({"team": team_of[value["club"].rsplit("/", 1)[-1]], "manager": value["name"],
                         "from": _day(value["start"], value["startDetail"], False),
                         "to": _day(value.get("end"), value.get("endDetail"), True)})
    df = pd.DataFrame(rows, columns=COLUMNS).drop_duplicates()
    df = df[df["to"].isna() | ((df["to"] >= "2015-01-01") & (df["to"] >= df["from"]))]
    return df.sort_values(["team", "from"])


def _wikidata() -> pd.DataFrame:
    path = config.DATA_DIR / "managers.csv"
    if not path.exists() or time.time() - path.stat().st_mtime > MAX_AGE_DAYS * 86400:
        try:
            got = _fetch()
            if got.empty:
                raise RuntimeError("Wikidata returned no managers.")
            path.parent.mkdir(parents=True, exist_ok=True)
            got.to_csv(path, index=False)
        except RuntimeError as exc:
            if not path.exists():
                raise
            print(f"note: {exc} Using last week's list of managers.", file=sys.stderr)
    return pd.read_csv(path)


def _dates(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(**{"from": pd.to_datetime(df["from"]), "to": pd.to_datetime(df["to"]).fillna(pd.Timestamp("2100-01-01"))})


class Managers:
    """Look up a team's manager by date."""

    def __init__(self, found: pd.DataFrame, corrections: pd.DataFrame):
        self.found = {t: g for t, g in _dates(found).groupby("team")}
        self.fixed = {t: g for t, g in _dates(corrections).groupby("team")}

    def on(self, team: str, day) -> str:
        day = pd.Timestamp(day)
        for source in (self.fixed, self.found):
            g = source.get(team)
            if g is None:
                continue
            names = set(g.loc[(g["from"] <= day) & (g["to"] >= day), "manager"])
            if len(names) > 1:
                # On a handover day, or when nobody wrote down that the old one left, the newest one counts.
                newest = g[(g["from"] <= day) & (g["to"] >= day)]["from"].max()
                names = set(g.loc[(g["from"] == newest) & (g["to"] >= day), "manager"])
            if len(names) == 1:
                return names.pop()
            if names:
                return UNKNOWN
        return UNKNOWN


def load() -> Managers:
    path = corrections_path()
    fixed = pd.read_csv(path, comment="#", encoding="utf-8") if path.exists() else pd.DataFrame(columns=COLUMNS)
    if list(fixed.columns) != COLUMNS:
        raise ValueError(f"{path.name} needs the columns {', '.join(COLUMNS)}.")
    for t in set(fixed["team"]):
        if t not in teams.SPELLINGS:
            raise ValueError(f"{path.name}: unknown team {t!r}. Use the spelling in teams.py.")
    return Managers(_wikidata(), fixed)
