"""One name per team.

Every source spells teams its own way: "Paris Saint-Germain FC", "Paris SG".
The model learned the football-data.co.uk spelling, so everything is turned
into that. A team we don't know is reported, never guessed: a wrong match would
quietly give one team another team's rating.
"""
from __future__ import annotations

import re
import unicodedata

# football-data.co.uk name: other spellings, without accents, numbers or club words like "FC".
SPELLINGS = {
    # England
    "Arsenal": [], "Aston Villa": [], "Bournemouth": [], "Brentford": [], "Burnley": [], "Chelsea": [],
    "Brighton": ["brighton hove albion"], "Coventry": ["coventry city"], "Crystal Palace": [], "Everton": [],
    "Fulham": [], "Hull": ["hull city"], "Ipswich": ["ipswich town"], "Leeds": ["leeds united"],
    "Leicester": ["leicester city"], "Liverpool": [], "Luton": ["luton town"], "Man City": ["manchester city"],
    "Man United": ["manchester united"], "Newcastle": ["newcastle united"], "Nott'm Forest": ["nottingham forest"],
    "Sheffield United": ["sheffield utd"], "Southampton": [], "Sunderland": [],
    "Tottenham": ["tottenham hotspur"], "West Ham": ["west ham united"], "Wolves": ["wolverhampton wanderers"],
    # Spain
    "Alaves": ["deportivo alaves"], "Almeria": [], "Ath Bilbao": ["athletic", "athletic bilbao"],
    "Ath Madrid": ["atletico madrid", "atletico de madrid"], "Barcelona": [], "Betis": ["real betis", "real betis balompie"],
    "Cadiz": [], "Celta": ["celta vigo", "celta de vigo"], "Elche": [], "Espanol": ["espanyol", "espanyol de barcelona"],
    "Getafe": [], "Girona": [], "Granada": [], "La Coruna": ["deportivo", "deportivo a coruna", "deportivo la coruna", "deportivo de la coruna"],
    "Las Palmas": [], "Leganes": [], "Levante": [], "Malaga": [], "Mallorca": [], "Osasuna": [], "Oviedo": ["real oviedo"],
    "Real Madrid": [], "Santander": ["real racing", "racing santander"], "Sevilla": [],
    "Sociedad": ["real sociedad", "real sociedad de futbol"], "Valencia": [], "Valladolid": ["real valladolid"],
    "Vallecano": ["rayo vallecano", "rayo vallecano de madrid"], "Villarreal": [],
    # Italy
    "Atalanta": [], "Bologna": [], "Cagliari": [], "Como": [], "Cremonese": [], "Empoli": [], "Fiorentina": [],
    "Frosinone": [], "Genoa": [], "Inter": ["internazionale", "internazionale milano", "inter milan"], "Juventus": [],
    "Lazio": [], "Lecce": [], "Milan": [], "Monza": [], "Napoli": [], "Parma": [], "Pisa": [], "Roma": [],
    "Salernitana": [], "Sampdoria": [], "Sassuolo": [], "Spezia": [], "Torino": [], "Udinese": [], "Venezia": [], "Verona": ["hellas verona"],
    # Germany
    "Augsburg": [], "Bayern Munich": ["bayern munchen"], "Bochum": [], "Darmstadt": [],
    "Dortmund": ["borussia dortmund"], "Ein Frankfurt": ["eintracht frankfurt"], "Elversberg": [], "FC Koln": ["cologne"],
    "Freiburg": [], "Hamburg": ["hamburger"], "Heidenheim": [], "Hertha": ["hertha berlin", "hertha bsc"], "Hoffenheim": [], "Holstein Kiel": [],
    "Leverkusen": ["bayer leverkusen"], "M'gladbach": ["borussia monchengladbach", "monchengladbach"], "Mainz": [],
    "Paderborn": [], "RB Leipzig": ["leipzig"], "Schalke 04": [], "St Pauli": [], "Stuttgart": [], "Union Berlin": [],
    "Werder Bremen": [], "Wolfsburg": [],
    # France
    "Ajaccio": [], "Angers": [], "Auxerre": [], "Brest": ["stade brestois"], "Clermont": ["clermont foot"], "Le Havre": [],
    "Le Mans": [], "Lens": ["racing de lens"], "Lille": [], "Lorient": [], "Lyon": ["olympique lyonnais"],
    "Marseille": ["olympique de marseille", "olympique marseille"], "Metz": [], "Monaco": [], "Montpellier": [], "Nantes": [],
    "Nice": [], "Paris FC": [], "Paris SG": ["paris saint germain"], "Reims": ["stade de reims"],
    "Rennes": ["stade rennais"], "St Etienne": ["saint etienne"], "Strasbourg": ["strasbourg alsace"], "Toulouse": [],
    "Troyes": [],
}
CLUB_WORDS = {"fc", "afc", "cf", "ac", "acf", "as", "ss", "ssc", "us", "bc", "cfc", "ca", "cd", "rc", "rcd", "ud", "sd", "sc",
              "sv", "sco", "aj", "es", "ogc", "osc", "losc", "tsg", "vfb", "vfl", "fsv", "bv", "club", "calcio", "the"}


def _simple(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().replace("'", "").replace(".", "")
    words = [w for w in re.findall(r"[a-z]+", plain) if w not in CLUB_WORDS]
    return " ".join(words)


_LOOKUP = {_simple(s): name for name, others in SPELLINGS.items() for s in (name, *others)}


def standard_name(name: str) -> str | None:
    """The football-data.co.uk spelling, or None if we don't know the team."""
    return name if name in SPELLINGS else _LOOKUP.get(_simple(name))
