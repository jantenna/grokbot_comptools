"""Load sqlite + legend CSV and classify sites for `gb map`.

Never invents coordinates. Numbered badges come only from integer legend
``n`` values joined to sqlite rows that already have valid US lon/lat.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


PIPELINE_STATUSES = frozenset(
    {"announced", "entitled", "under_construction", "fit_out", "paused"}
)

STATUS_CANON = {
    "announced": "announced",
    "announce": "announced",
    "planned": "announced",
    "proposed": "announced",
    "entitled": "entitled",
    "entitlement": "entitled",
    "under_construction": "under_construction",
    "under construction": "under_construction",
    "uc": "under_construction",
    "construction": "under_construction",
    "building": "under_construction",
    "fit_out": "fit_out",
    "fit-out": "fit_out",
    "fitout": "fit_out",
    "fit out": "fit_out",
    "paused": "paused",
    "on hold": "paused",
    "hold": "paused",
    "stalled": "paused",
    "operational": "operational",
    "operating": "operational",
    "live": "operational",
    "online": "operational",
    "active": "operational",
    "in service": "operational",
}

PROJECT_ALIASES = (
    "project_name",
    "project",
    "campus",
    "campus_name",
    "site_name",
    "site",
    "name",
)
LAT_ALIASES = ("lat", "latitude", "y")
LON_ALIASES = ("lon", "lng", "long", "longitude", "x")
STATUS_ALIASES = ("status", "stage", "pipeline_status", "phase")
STATE_ALIASES = ("state", "state_abbr", "st", "state_code")
CITY_ALIASES = ("city", "locality", "metro")
PIN_ALIASES = ("pin", "has_pin", "pin_ok", "geocode")
N_ALIASES = ("n", "number", "num", "badge")

NO_PIN_TOKENS = frozenset(
    {"", "no pin", "nopin", "no-pin", "none", "na", "n/a", "null", "-", "false", "0"}
)

# CONUS plot window. Broader box used only to accept "valid US" coords.
CONUS_LON = (-125.0, -66.5)
CONUS_LAT = (24.4, 49.5)
US_LON = (-180.0, -64.0)
US_LAT = (17.5, 72.0)

NAME_TO_ABBR = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}

STATES_GEOJSON = Path(__file__).resolve().parent / "data" / "us_states.geojson"

USPS_ABBR = frozenset(NAME_TO_ABBR.values())


class MapError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Site:
    project_name: str
    lat: float | None
    lon: float | None
    status: str
    state: str | None
    city: str


@dataclass(frozen=True)
class LegendRow:
    n: int | None
    project_name: str
    no_pin: bool
    raw: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class NumberedCampus:
    n: int
    project_name: str
    lat: float
    lon: float
    status: str
    state: str | None
    city: str
    omit_reason: str | None = None


@dataclass(frozen=True)
class StatusDot:
    lat: float
    lon: float
    status: str
    operational: bool
    project_name: str


@dataclass
class MapDataset:
    numbered: list[NumberedCampus]
    dots: list[StatusDot]
    legend_rows: list[LegendRow]
    omitted: list[NumberedCampus]
    sites: list[Site]


def norm_name(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def normalize_status(value: object) -> str:
    key = re.sub(r"\s+", " ", str(value or "")).strip().lower().replace("/", " ")
    key = key.replace("  ", " ")
    return STATUS_CANON.get(key, "unknown")


def normalize_state(value: object) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if len(raw) == 2 and raw.isalpha():
        return raw.upper()
    return NAME_TO_ABBR.get(raw.lower())


def parse_tagged_states(value: object) -> frozenset[str] | None:
    """Parse comma-separated USPS abbreviations. None/blank → no region filter."""
    if value is None:
        return None
    if isinstance(value, (set, frozenset, list, tuple)):
        parts = [str(item).strip().upper() for item in value if str(item).strip()]
    else:
        text = str(value).strip()
        if not text:
            return None
        parts = [p.strip().upper() for p in text.split(",") if p.strip()]
    if not parts:
        return None
    unknown = sorted({p for p in parts if p not in USPS_ABBR})
    if unknown:
        raise MapError(f"unknown USPS abbreviation(s): {', '.join(unknown)}")
    return frozenset(parts)


def parse_legend_n(value: object) -> int | None:
    """Integers only. ``no pin`` / blanks / non-integers → None (never numbered)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer() or value <= 0:
            return None
        return int(value)
    text = str(value).strip()
    if text.casefold() in NO_PIN_TOKENS:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if not math.isfinite(number) or not number.is_integer() or number <= 0:
        return None
    return int(number)


def is_no_pin_token(value: object) -> bool:
    return str(value or "").strip().casefold() in NO_PIN_TOKENS


def is_valid_us(lon: float, lat: float) -> bool:
    return US_LON[0] <= lon <= US_LON[1] and US_LAT[0] <= lat <= US_LAT[1]


def is_conus(lon: float, lat: float) -> bool:
    return CONUS_LON[0] <= lon <= CONUS_LON[1] and CONUS_LAT[0] <= lat <= CONUS_LAT[1]


def _parse_coord(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _pick_key(keys: Iterable[str], aliases: Sequence[str]) -> str | None:
    lookup = {str(k).strip().casefold(): k for k in keys}
    for alias in aliases:
        if alias in lookup:
            return lookup[alias]
    return None


def _ring_contains(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    inside = False
    count = len(ring)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if (yi > lat) != (yj > lat):
            denom = (yj - yi) if yj != yi else 1e-30
            x_cross = (xj - xi) * (lat - yi) / denom + xi
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def point_in_geometry(lon: float, lat: float, geom: Mapping[str, Any]) -> bool:
    kind = str(geom.get("type") or "")
    coords = geom.get("coordinates")
    if kind == "Polygon" and isinstance(coords, list) and coords:
        if not _ring_contains(lon, lat, coords[0]):
            return False
        for hole in coords[1:]:
            if _ring_contains(lon, lat, hole):
                return False
        return True
    if kind == "MultiPolygon" and isinstance(coords, list):
        for poly in coords:
            if point_in_geometry(lon, lat, {"type": "Polygon", "coordinates": poly}):
                return True
        return False
    return False


@lru_cache(maxsize=1)
def load_state_features(path: str | None = None) -> tuple[tuple[str, dict[str, Any]], ...]:
    geo_path = Path(path) if path else STATES_GEOJSON
    payload = json.loads(geo_path.read_text(encoding="utf-8"))
    features: list[tuple[str, dict[str, Any]]] = []
    for feat in payload.get("features", []):
        props = feat.get("properties") or {}
        abbr = normalize_state(props.get("stusps") or props.get("name"))
        geom = feat.get("geometry")
        if abbr and isinstance(geom, dict):
            features.append((abbr, geom))
    return tuple(features)


def state_for_point(lon: float, lat: float) -> str | None:
    for abbr, geom in load_state_features():
        if point_in_geometry(lon, lat, geom):
            return abbr
    return None


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _sqlite_tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return [str(r[0]) for r in rows]


def _table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [str(r[1]) for r in con.execute(f"PRAGMA table_info({_quote_ident(table)})")]


def _score_table(columns: Sequence[str]) -> int:
    keys = [c.casefold() for c in columns]
    score = 0
    if _pick_key(keys, PROJECT_ALIASES):
        score += 3
    if _pick_key(keys, LAT_ALIASES):
        score += 3
    if _pick_key(keys, LON_ALIASES):
        score += 3
    if _pick_key(keys, STATUS_ALIASES):
        score += 1
    if _pick_key(keys, STATE_ALIASES):
        score += 1
    return score


def choose_site_table(con: sqlite3.Connection) -> tuple[str, dict[str, str]]:
    tables = _sqlite_tables(con)
    if not tables:
        raise MapError("sqlite file has no tables")
    ranked: list[tuple[int, str, list[str]]] = []
    for table in tables:
        cols = _table_columns(con, table)
        ranked.append((_score_table(cols), table, cols))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    score, table, cols = ranked[0]
    if score < 9:
        raise MapError(
            f"no sqlite table with project_name + lat + lon columns (looked at {tables})"
        )
    mapping = {
        "project_name": _pick_key(cols, PROJECT_ALIASES),
        "lat": _pick_key(cols, LAT_ALIASES),
        "lon": _pick_key(cols, LON_ALIASES),
        "status": _pick_key(cols, STATUS_ALIASES),
        "state": _pick_key(cols, STATE_ALIASES),
        "city": _pick_key(cols, CITY_ALIASES),
    }
    if not mapping["project_name"] or not mapping["lat"] or not mapping["lon"]:
        raise MapError("sqlite table is missing project_name/lat/lon")
    return table, {k: v for k, v in mapping.items() if v}


def load_sqlite_sites(path: Path) -> list[Site]:
    if not path.is_file():
        raise MapError(f"sqlite not found: {path}")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        table, cols = choose_site_table(con)
        rows = con.execute(f"SELECT * FROM {_quote_ident(table)}").fetchall()
    finally:
        con.close()

    sites: list[Site] = []
    for row in rows:
        mapping = {k.casefold(): row[k] for k in row.keys()}
        name = str(mapping.get(cols["project_name"].casefold()) or "").strip()
        if not name:
            continue
        lat = _parse_coord(mapping.get(cols["lat"].casefold()))
        lon = _parse_coord(mapping.get(cols["lon"].casefold()))
        status = normalize_status(
            mapping.get(cols["status"].casefold()) if "status" in cols else ""
        )
        state = normalize_state(
            mapping.get(cols["state"].casefold()) if "state" in cols else None
        )
        city = str(mapping.get(cols["city"].casefold()) if "city" in cols else "" or "").strip()
        sites.append(
            Site(
                project_name=name,
                lat=lat,
                lon=lon,
                status=status,
                state=state,
                city=city,
            )
        )
    return sites


def load_legend_csv(path: Path) -> list[LegendRow]:
    if not path.is_file():
        raise MapError(f"legend csv not found: {path}")
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise MapError("legend csv has no header row")
        n_key = _pick_key(reader.fieldnames, N_ALIASES)
        name_key = _pick_key(reader.fieldnames, PROJECT_ALIASES)
        pin_key = _pick_key(reader.fieldnames, PIN_ALIASES)
        if not n_key or not name_key:
            raise MapError("legend csv must have an n column and a project_name column")
        rows: list[LegendRow] = []
        for raw in reader:
            cleaned = {str(k): ("" if v is None else str(v)) for k, v in raw.items()}
            n_val = cleaned.get(n_key, "")
            pin_val = cleaned.get(pin_key, "") if pin_key else ""
            no_pin = is_no_pin_token(n_val) or (
                bool(pin_key) and str(pin_val).strip().casefold() in {"no pin", "nopin", "no-pin", "false", "0"}
            )
            rows.append(
                LegendRow(
                    n=None if no_pin else parse_legend_n(n_val),
                    project_name=cleaned.get(name_key, "").strip(),
                    no_pin=no_pin or parse_legend_n(n_val) is None,
                    raw=cleaned,
                )
            )
    if not rows:
        raise MapError("legend csv has no data rows")
    return rows


def _usable_coords(site: Site) -> tuple[float, float] | None:
    if site.lat is None or site.lon is None:
        return None
    if not is_valid_us(site.lon, site.lat):
        return None
    return site.lon, site.lat


def join_dataset(
    sites: Sequence[Site],
    legend: Sequence[LegendRow],
    tagged_states: frozenset[str] | None = None,
) -> MapDataset:
    by_name: dict[str, Site] = {}
    for site in sites:
        key = norm_name(site.project_name)
        if key and key not in by_name:
            by_name[key] = site

    numbered: list[NumberedCampus] = []
    omitted: list[NumberedCampus] = []
    numbered_keys: set[str] = set()

    for row in legend:
        if row.n is None:
            continue
        site = by_name.get(norm_name(row.project_name))
        if site is None:
            omitted.append(
                NumberedCampus(
                    n=row.n,
                    project_name=row.project_name,
                    lat=0.0,
                    lon=0.0,
                    status="unknown",
                    state=None,
                    city="",
                    omit_reason="no matching sqlite row",
                )
            )
            continue
        coords = _usable_coords(site)
        if coords is None:
            omitted.append(
                NumberedCampus(
                    n=row.n,
                    project_name=site.project_name,
                    lat=0.0,
                    lon=0.0,
                    status=site.status,
                    state=site.state,
                    city=site.city,
                    omit_reason="no valid US lon/lat in sqlite",
                )
            )
            continue
        lon, lat = coords
        if not is_conus(lon, lat):
            omitted.append(
                NumberedCampus(
                    n=row.n,
                    project_name=site.project_name,
                    lat=lat,
                    lon=lon,
                    status=site.status,
                    state=site.state,
                    city=site.city,
                    omit_reason="coordinates are outside the CONUS figure",
                )
            )
            continue
        if site.status == "operational":
            omitted.append(
                NumberedCampus(
                    n=row.n,
                    project_name=site.project_name,
                    lat=lat,
                    lon=lon,
                    status=site.status,
                    state=site.state,
                    city=site.city,
                    omit_reason="operational is context-only (not numbered)",
                )
            )
            continue
        state = site.state or state_for_point(lon, lat)
        if tagged_states and (state is None or state not in tagged_states):
            omitted.append(
                NumberedCampus(
                    n=row.n,
                    project_name=site.project_name,
                    lat=lat,
                    lon=lon,
                    status=site.status,
                    state=state,
                    city=site.city,
                    omit_reason="not in caller-supplied tagged-states list",
                )
            )
            continue
        numbered.append(
            NumberedCampus(
                n=row.n,
                project_name=site.project_name,
                lat=lat,
                lon=lon,
                status=site.status if site.status in PIPELINE_STATUSES else "announced",
                state=state,
                city=site.city,
            )
        )
        numbered_keys.add(norm_name(site.project_name))

    numbered.sort(key=lambda item: item.n)

    dots: list[StatusDot] = []
    for site in sites:
        coords = _usable_coords(site)
        if coords is None:
            continue
        lon, lat = coords
        if not is_conus(lon, lat):
            continue
        operational = site.status == "operational"
        status = site.status if (operational or site.status in PIPELINE_STATUSES) else "announced"
        dots.append(
            StatusDot(
                lat=lat,
                lon=lon,
                status=status,
                operational=operational,
                project_name=site.project_name,
            )
        )

    return MapDataset(
        numbered=numbered,
        dots=dots,
        legend_rows=list(legend),
        omitted=omitted,
        sites=list(sites),
    )


def load_dataset(
    sqlite_path: Path,
    legend_path: Path,
    tagged_states: frozenset[str] | None = None,
) -> MapDataset:
    return join_dataset(
        load_sqlite_sites(sqlite_path),
        load_legend_csv(legend_path),
        tagged_states=tagged_states,
    )
