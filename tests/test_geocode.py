"""Tests for gb geocode — mocked Nominatim JSON only (no live network)."""

from __future__ import annotations

import io
import json
import sys

from gb.cli import main
from gb.geocode import (
    PUBLIC_NOMINATIM_DOMAIN,
    PUBLIC_NOMINATIM_SCHEME,
    classify_nominatim,
    fail_payload,
    refuse_non_public_geocoder,
    success_payload,
)

# Representative Nominatim search payloads (shape from public output docs).
CITY_HIT = {
    "place_id": 100149,
    "osm_type": "relation",
    "osm_id": 113314,
    "boundingbox": ["30.098", "30.516", "-97.938", "-97.568"],
    "lat": "30.2672",
    "lon": "-97.7431",
    "display_name": "Austin, Travis County, Texas, United States",
    "class": "place",
    "type": "city",
    "addresstype": "city",
    "address": {"city": "Austin", "state": "Texas", "country": "United States"},
}

BUILDING_HIT = {
    "place_id": 200001,
    "osm_type": "way",
    "osm_id": 32619803,
    "boundingbox": ["30.26810", "30.26840", "-97.74290", "-97.74240"],
    "lat": "30.26825",
    "lon": "-97.74265",
    "display_name": "1200 Industrial Campus Drive, Austin, Texas, United States",
    "class": "building",
    "type": "industrial",
    "addresstype": "building",
    "name": "Industrial Campus Building 1",
    "address": {
        "house_number": "1200",
        "road": "Industrial Campus Drive",
        "city": "Austin",
        "state": "Texas",
    },
}

ROAD_HIT = {
    "place_id": 200002,
    "osm_type": "way",
    "osm_id": 444001,
    "boundingbox": ["30.27000", "30.27120", "-97.75000", "-97.74880"],
    "lat": "30.27060",
    "lon": "-97.74940",
    "display_name": "Industrial Campus Drive, Austin, Texas, United States",
    "class": "highway",
    "type": "residential",
    "addresstype": "road",
    "name": "Industrial Campus Drive",
    "address": {"road": "Industrial Campus Drive", "city": "Austin", "state": "Texas"},
}

SUBURB_AS_CITY = {
    "place_id": 200003,
    "osm_type": "relation",
    "osm_id": 555,
    "boundingbox": ["30.200", "30.280", "-97.820", "-97.740"],
    "lat": "30.240",
    "lon": "-97.780",
    "display_name": "East Riverside, Austin, Texas, United States",
    "class": "place",
    "type": "suburb",
    "addresstype": "suburb",
    "address": {"suburb": "East Riverside", "city": "Austin"},
}

AMENITY_CAMPUS = {
    "place_id": 200004,
    "osm_type": "way",
    "osm_id": 777,
    "boundingbox": ["30.2600", "30.2650", "-97.7600", "-97.7540"],
    "lat": "30.2625",
    "lon": "-97.7570",
    "display_name": "Industrial Campus, Austin, Texas, United States",
    "class": "amenity",
    "type": "campus",
    "addresstype": "amenity",
    "name": "Industrial Campus",
}


def test_classify_city_denied() -> None:
    decision = classify_nominatim(CITY_HIT)
    assert decision.ok is False
    assert "city" in decision.reason


def test_classify_building_allowed() -> None:
    decision = classify_nominatim(BUILDING_HIT)
    assert decision.ok is True
    payload = success_payload(BUILDING_HIT)
    assert payload["lat"] == 30.26825
    assert payload["lon"] == -97.74265
    assert payload["addresstype"] == "building"
    assert payload["source"] == "nominatim"
    assert payload["osm_id"] == 32619803


def test_classify_named_road_allowed() -> None:
    decision = classify_nominatim(ROAD_HIT)
    assert decision.ok is True
    assert "road" in decision.reason


def test_classify_suburb_as_city_denied() -> None:
    decision = classify_nominatim(SUBURB_AS_CITY)
    assert decision.ok is False
    assert "metro/city" in decision.reason or "suburb" in decision.reason


def test_classify_amenity_campus_allowed() -> None:
    assert classify_nominatim(AMENITY_CAMPUS).ok is True


def test_classify_amenity_restaurant_denied() -> None:
    raw = dict(AMENITY_CAMPUS)
    raw["type"] = "restaurant"
    raw["addresstype"] = "amenity"
    decision = classify_nominatim(raw)
    assert decision.ok is False
    assert "campus/data_center" in decision.reason


def test_classify_unnamed_road_denied() -> None:
    raw = dict(ROAD_HIT)
    raw["name"] = ""
    raw["display_name"] = "Unnamed"
    raw["address"] = {"city": "Austin"}
    decision = classify_nominatim(raw)
    assert decision.ok is False
    assert "named" in decision.reason


def test_fail_payload_shape() -> None:
    payload = fail_payload("no Nominatim hit", None)
    assert payload["ok"] is False
    assert payload["error"] == "not_site_level"


def test_cli_building_hit(monkeypatch, capsys) -> None:
    def _fake(query: str, **kwargs: object) -> dict:
        assert "Industrial Campus" in query
        return BUILDING_HIT

    monkeypatch.setattr("gb.geocode.nominatim_geocode", _fake)
    monkeypatch.setenv("GB_GEOCODE_MIN_INTERVAL", "0")
    code = main(["geocode", "1200 Industrial Campus Drive, Austin TX"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["display_name"].startswith("1200 Industrial Campus")
    assert data["source"] == "nominatim"
    assert data["lat"] == 30.26825


def test_cli_city_hit_exit_2(monkeypatch, capsys) -> None:
    monkeypatch.setattr("gb.geocode.nominatim_geocode", lambda *a, **k: CITY_HIT)
    monkeypatch.setenv("GB_GEOCODE_MIN_INTERVAL", "0")
    code = main(["geocode", "Austin, Texas"])
    captured = capsys.readouterr()
    assert code == 2, captured.err
    assert "fail-closed" in captured.err
    data = json.loads(captured.out)
    assert data["ok"] is False
    assert data["rejected"]["addresstype"] == "city"
    assert "lat" not in data


def test_cli_road_hit(monkeypatch, capsys) -> None:
    monkeypatch.setattr("gb.geocode.nominatim_geocode", lambda *a, **k: ROAD_HIT)
    monkeypatch.setenv("GB_GEOCODE_MIN_INTERVAL", "0")
    monkeypatch.setattr(sys, "stdin", io.StringIO("Industrial Campus Drive & Pad A, Austin TX\n"))
    code = main(["geocode"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["addresstype"] == "road"
    assert data["osm_type"] == "way"


def test_cli_missing_address(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = main(["geocode"])
    captured = capsys.readouterr()
    assert code == 1
    assert "address required" in captured.err


def test_public_nominatim_constants() -> None:
    assert PUBLIC_NOMINATIM_DOMAIN == "nominatim.openstreetmap.org"
    assert PUBLIC_NOMINATIM_SCHEME == "https"


def test_refuse_paid_geocoder_env(monkeypatch) -> None:
    refuse_non_public_geocoder()
    monkeypatch.setenv("GB_GEOCODER", "google")
    try:
        refuse_non_public_geocoder()
    except ValueError as exc:
        assert "public Nominatim" in str(exc)
        assert "API" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_cli_refuses_paid_provider(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GB_GEOCODE_PROVIDER", "mapbox")
    monkeypatch.setattr("gb.geocode.nominatim_geocode", lambda *a, **k: BUILDING_HIT)
    code = main(["geocode", "1200 Industrial Campus Drive"])
    captured = capsys.readouterr()
    assert code == 1
    assert "paid" in captured.err or "Nominatim" in captured.err
