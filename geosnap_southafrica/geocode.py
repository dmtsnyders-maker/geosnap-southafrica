"""Turn addresses into points, so a spreadsheet of addresses can go straight into the coverage tools.

The default geocoder is OpenStreetMap's Nominatim. Its usage policy allows light use only: at most one request a
second, an identifying user agent, and caching results so the same address is never looked up twice. This module
does all three. For thousands of addresses use a commercial geocoder instead: pass any function as ``geocoder=``
that takes an address string and returns ``(lat, lon, matched_name)`` or ``None``.
Results (c) OpenStreetMap contributors, ODbL.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_ADDRESS = ("address", "full_address", "street_address", "physical_address", "address_line", "addr", "location")
_PARTS = ("street", "street_address", "address_1", "address1", "suburb", "town", "city", "municipality",
          "postal_code", "postcode", "code", "province")


def _norm(c) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(c).strip().lower()).strip("_")


def _address_series(df: pd.DataFrame, address_col: str | None) -> pd.Series:
    if address_col:
        if address_col not in df.columns:
            raise ValueError(f"address column {address_col!r} not found. Columns: {list(df.columns)}")
        return df[address_col].astype(str).str.strip()
    norm = {_norm(c): c for c in df.columns}
    for n in _ADDRESS:
        if n in norm:
            return df[norm[n]].astype(str).str.strip()
    parts = [norm[n] for n in _PARTS if n in norm]
    if parts:
        return df[parts].astype(str).apply(lambda r: ", ".join(v.strip() for v in r if v and v.strip() not in
                                                                   ("", "nan", "None")), axis=1)
    raise ValueError("Could not find an address column. Name it 'address' (or pass address_col=...). "
                     f"Columns found: {list(df.columns)}")


def nominatim(user_agent: str, *, email: str | None = None, country: str = "za", session=None):
    """A geocoder function for :func:`geocode_addresses` that asks OSM Nominatim (one request at a time)."""
    import requests

    s = session or requests.Session()
    s.headers.update({"User-Agent": user_agent})

    def lookup(address: str):
        params = {"q": address, "format": "jsonv2", "limit": 1, "countrycodes": country}
        if email:
            params["email"] = email
        r = s.get(NOMINATIM_URL, params=params, timeout=30)
        r.raise_for_status()
        hits = r.json()
        if not hits:
            return None
        h = hits[0]
        return float(h["lat"]), float(h["lon"]), h.get("display_name", "")
    return lookup


def geocode_addresses(table, *, address_col: str | None = None, geocoder=None, user_agent: str | None = None,
                      email: str | None = None, country: str = "za", suffix: str = ", South Africa",
                      cache: str | Path | None = "geocode_cache.csv", pause_s: float = 1.1) -> pd.DataFrame:
    """Add ``lat``, ``lon``, ``geocode_match`` and ``geocode_status`` ("ok", "not found", "error") to a table.

    ``table`` is a CSV / Excel path or a DataFrame. The address comes from an ``address`` column, or is built
    from street / suburb / city / postal code columns. ``suffix`` is added to each query (unless already there)
    to keep matches in South Africa. Every answer is stored in ``cache`` and reused, so re-running is free.
    """
    from .coverage import _read_table

    df = _read_table(table).copy()
    addr = _address_series(df, address_col)
    queries = addr.where(addr.str.lower().str.contains("south africa") | (suffix == ""), addr + suffix)

    cache_path = Path(cache) if cache else None
    known: dict[str, tuple] = {}
    if cache_path and cache_path.exists():
        c = pd.read_csv(cache_path, dtype={"query": str})
        known = {q: (la, lo, m, st) for q, la, lo, m, st in c[["query", "lat", "lon", "match", "status"]].itertuples(
            index=False, name=None)}
    if geocoder is None:
        from . import __version__
        ua = user_agent or f"geosnap-southafrica/{__version__} (+https://github.com/dmtsnyders-maker/geosnap-southafrica)"
        geocoder = nominatim(ua, email=email, country=country)
        polite = True
    else:
        polite = False

    todo = [q for q in dict.fromkeys(queries) if q not in known and q.strip(", ")]
    if todo:
        log.info("Geocoding %d new address(es)%s ...", len(todo), " (1 per second, Nominatim policy)" if polite else "")
    new_rows = []
    for n, q in enumerate(todo):
        try:
            hit = geocoder(q)
            known[q] = (hit[0], hit[1], hit[2], "ok") if hit else (None, None, "", "not found")
        except Exception as exc:  # noqa: BLE001 - keep going, report per row
            log.warning("Geocoding failed for %r: %s", q, exc)
            known[q] = (None, None, "", "error")
        if known[q][3] != "error":
            new_rows.append({"query": q, "lat": known[q][0], "lon": known[q][1], "match": known[q][2],
                             "status": known[q][3]})
        if polite and n < len(todo) - 1:
            time.sleep(pause_s)
    if cache_path and new_rows:
        add = pd.DataFrame(new_rows)
        add.to_csv(cache_path, mode="a", header=not cache_path.exists(), index=False)

    res = [known.get(q, (None, None, "", "not found")) for q in queries]
    df["lat"] = pd.to_numeric([r[0] for r in res], errors="coerce")
    df["lon"] = pd.to_numeric([r[1] for r in res], errors="coerce")
    df["geocode_match"] = [r[2] if isinstance(r[2], str) else "" for r in res]
    df["geocode_status"] = [r[3] for r in res]
    ok = (df["geocode_status"] == "ok").sum()
    log.info("Geocoded %d of %d addresses", ok, len(df))
    return df
