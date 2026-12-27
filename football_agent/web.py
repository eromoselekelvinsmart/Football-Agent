"""Fetch JSON from a web API, with a short-lived copy on disk so we ask politely.

Live data must never be quietly out of date, so unlike data.py this does not
fall back to an old copy when a request fails. It says what went wrong.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

USER_AGENT = "football-agent/0.2 (paper-trading research)"


def get_json(url: str, params: dict | None = None, headers: dict | None = None, max_age: float = 60):
    """GET a JSON document. A copy younger than max_age seconds is reused."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    host = urllib.parse.urlsplit(url).netloc
    cached = config.DATA_DIR / "live" / f"{hashlib.sha256(url.encode()).hexdigest()[:24]}.json.gz"
    if cached.exists() and time.time() - cached.stat().st_mtime < max_age:
        return json.loads(gzip.decompress(cached.read_bytes()))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
        out = json.loads(body)
    except urllib.error.HTTPError as exc:
        why = {401: "it didn't accept the API key", 403: "it refused access (check the API key)",
               429: "the request limit is used up, try later"}.get(exc.code, f"error {exc.code}")
        raise RuntimeError(f"{host}: {why}.") from exc
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Could not get live data from {host}: {exc}") from exc
    cached.parent.mkdir(parents=True, exist_ok=True)
    for old in cached.parent.glob("*"):  # these are big and pile up quickly
        if time.time() - old.stat().st_mtime > 3600:
            old.unlink(missing_ok=True)
    cached.write_bytes(gzip.compress(json.dumps(out).encode()))
    return out
