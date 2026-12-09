"""Tests for gb map — join rules, no-pin skip, inset overlap QA, PNG width."""

from __future__ import annotations

import csv
import os
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

from gb.mapcmd import export_map, png_pixel_width
from gb.mapdata import (
    MapError,
    NumberedCampus,
    load_dataset,
    load_legend_csv,
    parse_legend_n,
    parse_tagged_states,
)
from gb.mapdraw import (
    InsetSpec,
    _in_box,
    overlapping_pairs,
    parse_inset_list,
    parse_inset_spec,
    place_badges_in_axes,
    plan_insets,
)

# Public US city fixtures for tests — not product defaults.
TEST_TAGGED_STATES = frozenset(
    {
        "OH",
        "IL",
        "IN",
        "IA",
        "WI",
        "MI",
        "MN",
        "MO",
        "ND",
        "SD",
        "NE",
        "KS",
        "KY",
        "MT",
        "WY",
        "CO",
    }
)
TEST_INSETS = [
    InsetSpec("alpha_front", "Alpha Front", -105.40, -104.40, 39.48, 41.38),
    InsetSpec("chicago", "Chicago", -88.60, -87.15, 41.40, 43.50),
    InsetSpec("ohio", "Ohio · New Albany / Columbus", -83.35, -82.40, 39.78, 40.32),
]
CLI_INSET_ARGS = [
    "--inset",
    "alpha_front:Alpha Front:-105.40,-104.40,39.48,41.38",
    "--inset",
    "chicago:Chicago:-88.60,-87.15,41.40,43.50",
    "--inset",
    "ohio:Ohio · New Albany / Columbus:-83.35,-82.40,39.78,40.32",
]

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


def write_sqlite(path: Path, rows: list[tuple]) -> None:
    con = sqlite3.connect(path)
    con.execute(
        """
        CREATE TABLE campuses (
            project_name TEXT,
            lat REAL,
            lon REAL,
            status TEXT,
            state TEXT,
            city TEXT
        )
        """
    )
    con.executemany(
        "INSERT INTO campuses VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    con.commit()
    con.close()


def write_legend(path: Path, rows: list[dict[str, object]]) -> None:
    fieldnames = ["n", "project_name", "status", "city", "state", "pin"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def pileup_fixture(tmp_path: Path, *, count: int = 15) -> tuple[Path, Path]:
    """15-point Chicago pileup + isolated ND/KS + no-pin + no-coords + other US."""
    rows: list[tuple] = []
    legend: list[dict[str, object]] = []
    for i in range(count):
        name = f"Chicago Pad {i + 1}"
        rows.append(
            (
                name,
                41.88 + i * 0.0015,
                -87.63 + i * 0.0015,
                "under_construction" if i % 2 == 0 else "announced",
                "IL",
                "Chicago",
            )
        )
        legend.append(
            {
                "n": i + 1,
                "project_name": name,
                "status": "under_construction",
                "city": "Chicago",
                "state": "IL",
            }
        )
    rows.extend(
        [
            ("Fargo Campus", 46.877, -96.790, "entitled", "ND", "Fargo"),
            ("Wichita Campus", 37.687, -97.330, "fit_out", "KS", "Wichita"),
            ("Ghost Campus", None, None, "announced", "OH", "Columbus"),
            ("Austin No Pin", 30.267, -97.743, "announced", "TX", "Austin"),
            ("Houston Pipe", 29.760, -95.370, "announced", "TX", "Houston"),
            ("Santa Clara Ops", 37.354, -121.955, "operational", "CA", "Santa Clara"),
            ("New Albany One", 40.081, -82.809, "entitled", "OH", "New Albany"),
            ("New Albany Two", 40.095, -82.791, "under_construction", "OH", "New Albany"),
            ("Site Two", 41.140, -104.820, "announced", "WY", "Plains"),
            ("Site One", 39.739, -104.990, "paused", "CO", "Metro"),
        ]
    )
    legend.extend(
        [
            {"n": 20, "project_name": "Fargo Campus", "status": "entitled", "city": "Fargo", "state": "ND"},
            {"n": 21, "project_name": "Wichita Campus", "status": "fit_out", "city": "Wichita", "state": "KS"},
            {"n": 22, "project_name": "Ghost Campus", "status": "announced", "city": "Columbus", "state": "OH"},
            {
                "n": "no pin",
                "project_name": "Austin No Pin",
                "status": "announced",
                "city": "Austin",
                "state": "TX",
                "pin": "no pin",
            },
            {"n": 23, "project_name": "Houston Pipe", "status": "announced", "city": "Houston", "state": "TX"},
            {"n": 24, "project_name": "New Albany One", "status": "entitled", "city": "New Albany", "state": "OH"},
            {"n": 25, "project_name": "New Albany Two", "status": "under_construction", "city": "New Albany", "state": "OH"},
            {"n": 26, "project_name": "Site Two", "status": "announced", "city": "Plains", "state": "WY"},
            {"n": 27, "project_name": "Site One", "status": "paused", "city": "Metro", "state": "CO"},
        ]
    )
    sqlite = tmp_path / "pipeline.sqlite"
    csv_path = tmp_path / "legend.csv"
    write_sqlite(sqlite, rows)
    write_legend(csv_path, legend)
    return sqlite, csv_path


def test_parse_legend_n_integers_only() -> None:
    assert parse_legend_n(3) == 3
    assert parse_legend_n("12") == 12
    assert parse_legend_n("12.0") == 12
    assert parse_legend_n("no pin") is None
    assert parse_legend_n("") is None
    assert parse_legend_n("1.5") is None
    assert parse_legend_n("n/a") is None


def test_numbering_skips_no_pin_and_missing_coords(tmp_path: Path) -> None:
    sqlite, legend = pileup_fixture(tmp_path)
    dataset = load_dataset(sqlite, legend, tagged_states=TEST_TAGGED_STATES)
    numbers = {c.n for c in dataset.numbered}
    assert 1 in numbers
    assert 15 in numbers
    assert 20 in numbers
    assert 21 in numbers
    # no pin row never becomes a badge
    names = {c.project_name for c in dataset.numbered}
    assert "Austin No Pin" not in names
    # no coords → omitted, not numbered
    assert 22 not in numbers
    assert any(o.n == 22 and "lon/lat" in (o.omit_reason or "") for o in dataset.omitted)
    # Texas pipeline is outside the caller-supplied tagged states
    assert 23 not in numbers
    assert "Houston Pipe" not in names
    # legend CSV still contains the no-pin token
    raw_rows = load_legend_csv(legend)
    assert any(r.no_pin and r.project_name == "Austin No Pin" for r in raw_rows)


def test_numbering_without_tagged_states_includes_all_valid_us(tmp_path: Path) -> None:
    sqlite, legend = pileup_fixture(tmp_path)
    dataset = load_dataset(sqlite, legend)
    names = {c.project_name for c in dataset.numbered}
    assert "Houston Pipe" in names
    assert "Austin No Pin" not in names
    assert 22 not in {c.n for c in dataset.numbered}


def test_overlap_detector_flags_stack() -> None:
    from gb.mapdraw import BadgeCircle

    a = BadgeCircle(n=1, x=10, y=10, r=8, panel="national")
    b = BadgeCircle(n=2, x=12, y=10, r=8, panel="national")
    c = BadgeCircle(n=3, x=80, y=80, r=8, panel="chicago")
    hits = overlapping_pairs([a, b, c])
    assert len(hits) == 1
    assert {hits[0][0].n, hits[0][1].n} == {1, 2}


def test_fifteen_point_pileup_fails_without_insets(tmp_path: Path) -> None:
    sqlite, legend = pileup_fixture(tmp_path, count=15)
    png = tmp_path / "no.png"
    pdf = tmp_path / "no.pdf"
    code, render = export_map(
        sqlite,
        legend,
        png,
        pdf,
        enable_insets=False,
        insets=TEST_INSETS,
        tagged_states=TEST_TAGGED_STATES,
        as_of="2026-09-01",
        dpi=80,
    )
    assert code != 0
    assert render.overlaps
    assert not png.exists()
    assert not pdf.exists()
    render.fig.clf()


def test_fifteen_point_pileup_passes_with_insets(tmp_path: Path) -> None:
    sqlite, legend = pileup_fixture(tmp_path, count=15)
    png = tmp_path / "ok.png"
    pdf = tmp_path / "ok.pdf"
    code, render = export_map(
        sqlite,
        legend,
        png,
        pdf,
        enable_insets=True,
        insets=TEST_INSETS,
        tagged_states=TEST_TAGGED_STATES,
        as_of="2026-09-01",
        dpi=220,
    )
    try:
        assert code == 0, f"expected success, overlaps={render.overlaps}"
        assert overlapping_pairs(render.circles) == []
        assert png.is_file()
        assert pdf.is_file()
        width = png_pixel_width(png)
        assert width >= 3300, width
        inset_keys = {p.key for p in render.insets}
        assert inset_keys == {"chicago", "ohio", "alpha_front"}
        assert [p.letter for p in render.insets] == ["A", "B", "C"]
        assert not any(item.draw_leader for item in render.placed if item.panel == "national")
        chicago_circles = [c for c in render.circles if c.panel == "chicago"]
        assert overlapping_pairs(chicago_circles) == []
        from matplotlib.patches import ConnectionPatch

        assert not any(isinstance(artist, ConnectionPatch) for artist in render.fig.artists)
        from pypdf import PdfReader

        reader = PdfReader(str(pdf))
        pages = reader.pages
        assert len(pages) >= 2
        page1 = pages[0].extract_text() or ""
        assert "Numbered legend" not in page1
        assert "Names are never drawn" not in page1
        page2 = pages[1].extract_text() or ""
        assert "Numbered legend" in page2
        title = (reader.metadata.title if reader.metadata else "") or ""
        assert "2026-09-01" in title
    finally:
        render.fig.clf()


def _campus(n: int, lat: float, lon: float, state: str, city: str = "x") -> NumberedCampus:
    return NumberedCampus(
        n=n,
        project_name=f"Campus {n}",
        lat=lat,
        lon=lon,
        status="announced",
        state=state,
        city=city,
    )


def test_plan_insets_exactly_three_named_no_leftover_clusters() -> None:
    campuses = [
        _campus(1, 41.88, -87.63, "IL", "Chicago"),
        _campus(2, 41.89, -87.62, "IL", "Chicago"),
        _campus(3, 40.081, -82.809, "OH", "New Albany"),
        _campus(4, 40.095, -82.791, "OH", "New Albany"),
        _campus(5, 41.140, -104.820, "WY", "Plains"),
        _campus(6, 39.739, -104.990, "CO", "Metro"),
        _campus(7, 39.099, -94.578, "KS", "Kansas City"),
        _campus(8, 39.110, -94.560, "KS", "Kansas City"),
        _campus(9, 43.390, -87.875, "WI", "Port Washington"),
        _campus(10, 41.449, -82.708, "OH", "Sandusky"),
        _campus(11, 39.068, -83.014, "OH", "Piketon"),
    ]
    plans, isolated = plan_insets(campuses, TEST_INSETS, enable_insets=True)
    assert [p.key for p in plans] == ["alpha_front", "chicago", "ohio"]
    assert {p.key for p in plans} == {"chicago", "ohio", "alpha_front"}
    assert {c.n for c in isolated} == {7, 8, 10, 11}
    chicago = next(p for p in plans if p.key == "chicago")
    assert {c.n for c in chicago.campuses} == {1, 2, 9}


def test_plan_insets_none_keeps_all_on_national() -> None:
    campuses = [
        _campus(1, 41.88, -87.63, "IL", "Chicago"),
        _campus(2, 41.89, -87.62, "IL", "Chicago"),
    ]
    plans, isolated = plan_insets(campuses, [], enable_insets=True)
    assert plans == []
    assert {c.n for c in isolated} == {1, 2}


def test_named_geo_boxes_cover_metros_not_outliers() -> None:
    chicago_box = next(spec.box for spec in TEST_INSETS if spec.key == "chicago")
    ohio_box = next(spec.box for spec in TEST_INSETS if spec.key == "ohio")
    assert _in_box(-87.875, 43.39, chicago_box)
    assert _in_box(-82.809, 40.081, ohio_box)
    assert not _in_box(-82.708, 41.449, ohio_box)
    assert not _in_box(-83.014, 39.068, ohio_box)


def test_parse_tagged_states_and_insets() -> None:
    assert parse_tagged_states(None) is None
    assert parse_tagged_states("") is None
    assert parse_tagged_states("oh, il") == frozenset({"OH", "IL"})
    try:
        parse_tagged_states("OH,XX")
    except MapError as exc:
        assert "XX" in str(exc)
    else:
        raise AssertionError("expected MapError")
    spec = parse_inset_spec("chicago:Chicago:-88.60,-87.15,41.40,43.50")
    assert spec.key == "chicago"
    assert spec.title == "Chicago"
    assert spec.box == (-88.60, -87.15, 41.40, 43.50)
    try:
        parse_inset_list(["a:A:-1,0,0,1", "b:B:-2,0,0,1", "c:C:-3,0,0,1", "d:D:-4,0,0,1"])
    except MapError as exc:
        assert "at most 3" in str(exc)
    else:
        raise AssertionError("expected MapError")


def test_place_badges_packs_only_local_clusters_no_national_spokes() -> None:
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(8, 6), dpi=100)
    ax = fig.add_axes((0.1, 0.1, 0.8, 0.8))
    ax.set_xlim(-100, -80)
    ax.set_ylim(35, 48)
    fig.canvas.draw()
    campuses = [
        _campus(1, 41.0, -90.0, "IA"),
        _campus(2, 41.001, -90.001, "IA"),
        _campus(3, 46.8, -96.8, "ND"),
    ]
    placed = place_badges_in_axes(ax, campuses, panel="national", radius_px=20.0, pad_px=8.0)
    by_n = {item.campus.n: item for item in placed}
    assert by_n[3].packed is False
    assert by_n[3].lon == -96.8 and by_n[3].lat == 46.8
    assert by_n[1].packed and by_n[2].packed
    assert all(item.draw_leader is False for item in placed)
    fig.clf()
    plt.close(fig)


def test_cli_map_writes_outputs(tmp_path: Path) -> None:
    sqlite, legend = pileup_fixture(tmp_path, count=15)
    png = tmp_path / "cli.png"
    pdf = tmp_path / "cli.pdf"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "map",
            "--sqlite",
            str(sqlite),
            "--legend-csv",
            str(legend),
            "--png",
            str(png),
            "--pdf",
            str(pdf),
            "--as-of",
            "2026-09-01",
            "--tagged-states",
            "OH,IL,IN,IA,WI,MI,MN,MO,ND,SD,NE,KS,KY,MT,WY,CO",
            *CLI_INSET_ARGS,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert png.is_file()
    assert struct.unpack(">I", png.read_bytes()[16:20])[0] >= 3300
    assert pdf.is_file()
