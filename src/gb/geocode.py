"""Fail-closed Nominatim geocoder for site-level hits (`gb geocode`).

Upstream: geopy (MIT) → Nominatim / OpenStreetMap. Custom User-Agent required.
No API keys. Polite rate limit: 1 request/second.

Hypothesis (verified against fixture-shaped Nominatim JSON): raw
``addresstype`` + OSM ``class``/``type`` + bounding-box span is enough to
reject city/admin centroids without extra reverse-geocode calls.
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from geopy.exc import GeocoderServiceError, GeocoderTimedOut
from geopy.geocoders import Nominatim

DEFAULT_USER_AGENT = "grokbot-comptools/gb-geocode"
SOURCE = "nominatim"
PUBLIC_NOMINATIM_DOMAIN = "nominatim.openstreetmap.org"
PUBLIC_NOMINATIM_SCHEME = "https"
MIN_INTERVAL_SEC = 1.0
# If set to anything other than Nominatim/OSM, refuse — no paid/API-key geocoders.
_PROVIDER_ENV = ("GB_GEOCODER", "GB_GEOCODE_PROVIDER", "GB_GEOCODE_DOMAIN")
_PROVIDER_ALLOWED = frozenset(
    {"", "nominatim", "osm", "openstreetmap", PUBLIC_NOMINATIM_DOMAIN}
)

# Either bbox dimension (km) at or above this is metro/city scale.
MAX_SITE_SPAN_KM = 8.0
# Area at or above this is metro/city scale even if one side is short.
MAX_SITE_AREA_KM2 = 40.0

# Deny: settlement / admin / coarse place types. Never return their centroids.
DENY_ADDRESSTYPES = frozenset(
    {
        "administrative",
        "borough",
        "city",
        "city_district",
        "continent",
        "country",
        "county",
        "district",
        "hamlet",
        "locality",
        "municipality",
        "neighborhood",
        "neighbourhood",
        "postcode",
        "province",
        "quarter",
        "region",
        "state",
        "state_district",
        "town",
        "village",
    }
)

# Suburb is city-scale unless OSM class/type is a precise site (see allow lists).
SUBURB_ADDRESSTYPES = frozenset({"suburb", "subdivision", "city_district"})

DENY_CLASS_TYPES = frozenset(
    {
        ("boundary", "administrative"),
        ("place", "borough"),
        ("place", "city"),
        ("place", "city_district"),
        ("place", "country"),
        ("place", "county"),
        ("place", "district"),
        ("place", "hamlet"),
        ("place", "locality"),
        ("place", "municipality"),
        ("place", "neighbourhood"),
        ("place", "neighborhood"),
        ("place", "quarter"),
        ("place", "state"),
        ("place", "suburb"),
        ("place", "town"),
        ("place", "village"),
    }
)

DENY_CLASSES = frozenset({"boundary"})

ALLOW_ADDRESSTYPES = frozenset(
    {
        "building",
        "commercial",
        "craft",
        "factory",
        "highway",
        "house",
        "industrial",
        "man_made",
        "office",
        "retail",
        "road",
        "shop",
        "warehouse",
    }
)

# OSM class → allowed type values. "*" means any type under that class.
ALLOW_CLASS_TYPES: dict[str, frozenset[str]] = {
    "amenity": frozenset({"campus", "college", "data_center", "research_institute", "university"}),
    "building": frozenset({"*"}),
    "craft": frozenset({"*"}),
    "highway": frozenset({"*"}),
    "industrial": frozenset({"*"}),
    "landuse": frozenset({"commercial", "industrial", "retail"}),
    "man_made": frozenset({"*"}),
    "office": frozenset({"*"}),
    "place": frozenset({"house"}),
    "shop": frozenset({"*"}),
}

ROAD_CLASSES = frozenset({"highway"})
ROAD_ADDRESSTYPES = frozenset({"road", "highway"})

_last_request_mono = 0.0


@dataclass(frozen=True)
class ClassifyResult:
    ok: bool
    reason: str
    addresstype: str
    osm_class: str
    osm_type_tag: str
    max_span_km: float | None
    area_km2: float | None


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def bbox_metrics(bbox: object) -> tuple[float | None, float | None]:
    """Return (max_span_km, area_km2) from Nominatim [south, north, west, east]."""
    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None, None
    try:
        south, north, west, east = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    except (TypeError, ValueError):
        return None, None
    lat_km = abs(north - south) * 111.32
    mid_lat = (north + south) / 2.0
    lon_km = abs(east - west) * 111.32 * max(0.0, math.cos(math.radians(mid_lat)))
    return max(lat_km, lon_km), lat_km * lon_km


def _class_type_allowed(osm_class: str, osm_type_tag: str) -> bool:
    allowed = ALLOW_CLASS_TYPES.get(osm_class)
    if allowed is None:
        return False
    return "*" in allowed or osm_type_tag in allowed


def _has_road_name(raw: Mapping[str, Any]) -> bool:
    if _norm(raw.get("name")):
        return True
    named = raw.get("namedetails")
    if isinstance(named, Mapping) and any(_norm(v) for v in named.values()):
        return True
    address = raw.get("address")
    if isinstance(address, Mapping):
        for key in ("road", "highway", "pedestrian"):
            if _norm(address.get(key)):
                return True
    display = _norm(raw.get("display_name"))
    return bool(display) and "," in display


def classify_nominatim(raw: Mapping[str, Any]) -> ClassifyResult:
    """Decide whether a Nominatim hit is site-level. Fail closed on doubt."""
    addresstype = _norm(raw.get("addresstype"))
    osm_class = _norm(raw.get("class") or raw.get("category"))
    osm_type_tag = _norm(raw.get("type"))
    max_span_km, area_km2 = bbox_metrics(raw.get("boundingbox"))

    if max_span_km is not None and max_span_km >= MAX_SITE_SPAN_KM:
        return ClassifyResult(
            False,
            (
                f"bounding box is metro/city scale "
                f"(max span {max_span_km:.1f} km >= {MAX_SITE_SPAN_KM:.0f} km); "
                "refusing city/metro centroid"
            ),
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )
    if area_km2 is not None and area_km2 >= MAX_SITE_AREA_KM2:
        return ClassifyResult(
            False,
            (
                f"bounding box is metro/city scale "
                f"(area {area_km2:.1f} km² >= {MAX_SITE_AREA_KM2:.0f} km²); "
                "refusing city/metro centroid"
            ),
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    if addresstype in DENY_ADDRESSTYPES:
        return ClassifyResult(
            False,
            f"addresstype {addresstype!r} is on the deny list (city/admin); refusing centroid",
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    pair = (osm_class, osm_type_tag)
    if osm_class in DENY_CLASSES or pair in DENY_CLASS_TYPES:
        return ClassifyResult(
            False,
            f"OSM {osm_class}/{osm_type_tag} is on the deny list (city/admin); refusing centroid",
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    suburb_as_city = addresstype in SUBURB_ADDRESSTYPES and not _class_type_allowed(
        osm_class, osm_type_tag
    )
    if suburb_as_city:
        return ClassifyResult(
            False,
            (
                f"addresstype {addresstype!r} treated as suburb-as-city "
                f"(class/type {osm_class}/{osm_type_tag} is not a site-level hit)"
            ),
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    if osm_class == "amenity" or addresstype == "amenity":
        if osm_type_tag in ALLOW_CLASS_TYPES["amenity"]:
            return ClassifyResult(
                True,
                f"site-level amenity ({osm_type_tag})",
                addresstype,
                osm_class,
                osm_type_tag,
                max_span_km,
                area_km2,
            )
        return ClassifyResult(
            False,
            (
                f"amenity type {osm_type_tag!r} is not campus/data_center "
                "(or similar); fail closed"
            ),
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    is_road = addresstype in ROAD_ADDRESSTYPES or osm_class in ROAD_CLASSES
    if is_road:
        if not _has_road_name(raw):
            return ClassifyResult(
                False,
                "road/intersection hit has no specific name (not a named pad)",
                addresstype,
                osm_class,
                osm_type_tag,
                max_span_km,
                area_km2,
            )
        if addresstype in ALLOW_ADDRESSTYPES or _class_type_allowed(osm_class, osm_type_tag):
            return ClassifyResult(
                True,
                "site-level road/intersection with a named pad",
                addresstype,
                osm_class,
                osm_type_tag,
                max_span_km,
                area_km2,
            )

    if addresstype in ALLOW_ADDRESSTYPES or _class_type_allowed(osm_class, osm_type_tag):
        return ClassifyResult(
            True,
            "site-level OSM type",
            addresstype,
            osm_class,
            osm_type_tag,
            max_span_km,
            area_km2,
        )

    return ClassifyResult(
        False,
        (
            f"unrecognized OSM type addresstype={addresstype!r} "
            f"class/type={osm_class}/{osm_type_tag}; fail closed"
        ),
        addresstype,
        osm_class,
        osm_type_tag,
        max_span_km,
        area_km2,
    )


def _throttle(min_interval: float) -> None:
    global _last_request_mono
    if min_interval <= 0:
        return
    now = time.monotonic()
    wait = min_interval - (now - _last_request_mono)
    if wait > 0:
        time.sleep(wait)
    _last_request_mono = time.monotonic()


def refuse_non_public_geocoder() -> None:
    """Public Nominatim/OSM only. No API keys, no Google/Mapbox/Here/Bing."""
    for key in _PROVIDER_ENV:
        raw = (os.environ.get(key) or "").strip()
        if raw.lower() not in _PROVIDER_ALLOWED:
            raise ValueError(
                f"{key}={raw!r} is not allowed; public Nominatim/OSM only "
                "(no API keys or paid geocoders)"
            )


def nominatim_geocode(
    query: str,
    *,
    user_agent: str,
    timeout: float = 10.0,
    min_interval: float = MIN_INTERVAL_SEC,
) -> dict[str, Any] | None:
    """One public Nominatim search. Tests monkeypatch this to avoid the network."""
    refuse_non_public_geocoder()
    if not (user_agent or "").strip():
        raise ValueError("Nominatim requires a custom user_agent")
    _throttle(min_interval)
    geolocator = Nominatim(
        user_agent=user_agent.strip(),
        timeout=timeout,
        domain=PUBLIC_NOMINATIM_DOMAIN,
        scheme=PUBLIC_NOMINATIM_SCHEME,
    )
    location = geolocator.geocode(query, exactly_one=True, addressdetails=True)
    if location is None:
        return None
    raw = getattr(location, "raw", None)
    if not isinstance(raw, dict):
        return None
    return raw


def success_payload(raw: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "lat": float(raw["lat"]),
        "lon": float(raw["lon"]),
        "display_name": raw.get("display_name") or "",
        "addresstype": raw.get("addresstype") or "",
        "osm_type": raw.get("osm_type") or "",
        "osm_id": raw.get("osm_id"),
        "source": SOURCE,
    }


def fail_payload(reason: str, raw: Mapping[str, Any] | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "error": "not_site_level",
        "reason": reason,
        "source": SOURCE,
    }
    if raw:
        payload["rejected"] = {
            "display_name": raw.get("display_name") or "",
            "addresstype": raw.get("addresstype") or "",
            "class": raw.get("class") or raw.get("category") or "",
            "type": raw.get("type") or "",
            "osm_type": raw.get("osm_type") or "",
            "osm_id": raw.get("osm_id"),
        }
    return payload


def _stdin_is_tty() -> bool:
    isatty = getattr(sys.stdin, "isatty", None)
    if not callable(isatty):
        return False
    try:
        return bool(isatty())
    except Exception:
        return False


def read_query(address_args: Sequence[str], stdin_text: str | None = None) -> str:
    joined = " ".join(address_args).strip()
    if joined:
        return joined
    if stdin_text is None:
        if _stdin_is_tty():
            return ""
        stdin_text = sys.stdin.read()
    return (stdin_text or "").strip()


def cmd_geocode(args: object) -> int:
    query = read_query(getattr(args, "address", []) or [])
    if not query:
        print("gb geocode: address required (args or stdin)", file=sys.stderr)
        return 1

    user_agent = (
        getattr(args, "user_agent", None)
        or os.environ.get("GB_NOMINATIM_USER_AGENT")
        or DEFAULT_USER_AGENT
    )
    timeout = float(getattr(args, "timeout", 10.0))
    min_interval = float(os.environ.get("GB_GEOCODE_MIN_INTERVAL", MIN_INTERVAL_SEC))

    try:
        refuse_non_public_geocoder()
        raw = nominatim_geocode(
            query,
            user_agent=user_agent,
            timeout=timeout,
            min_interval=min_interval,
        )
    except ValueError as exc:
        print(f"gb geocode: {exc}", file=sys.stderr)
        return 1
    except (GeocoderTimedOut, GeocoderServiceError, OSError) as exc:
        print(f"gb geocode: Nominatim request failed: {exc}", file=sys.stderr)
        return 1

    if raw is None:
        reason = "no Nominatim hit"
        print(f"gb geocode: fail-closed: {reason}", file=sys.stderr)
        print(json.dumps(fail_payload(reason, None), indent=2))
        return 2

    decision = classify_nominatim(raw)
    if not decision.ok:
        print(f"gb geocode: fail-closed: {decision.reason}", file=sys.stderr)
        print(json.dumps(fail_payload(decision.reason, raw), indent=2))
        return 2

    try:
        payload = success_payload(raw)
    except (KeyError, TypeError, ValueError) as exc:
        print(f"gb geocode: malformed Nominatim payload: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(payload, indent=2))
    return 0
