"""CLI smoke tests for gb."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from gb import __version__
from gb.doc import parse_pages

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


def test_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "--version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    assert __version__ in (proc.stdout + proc.stderr)


def test_help() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    assert "doc" in proc.stdout
    assert "table" in proc.stdout
    assert "geocode" in proc.stdout
    assert "bootstrap" in proc.stdout
    assert "map" in proc.stdout
    assert "fetch" in proc.stdout
    assert "web" in proc.stdout
    # Cut commands must not reappear as subcommands.
    for gone in (
        "search",
        "grep",
        "burn",
        "waste",
        "fleet",
        "skills",
        "bench",
        "doctor",
        "extract",
    ):
        assert "{" + gone not in proc.stdout and "," + gone not in proc.stdout, gone
    # Not a subcommand (documented only as “use fetch for PDF URLs”).
    assert "{pdfurl" not in proc.stdout
    assert ",pdfurl" not in proc.stdout


def test_fetch_help() -> None:
    fetch = subprocess.run(
        [sys.executable, "-m", "gb", "fetch", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert fetch.returncode == 0, fetch.stderr
    assert "--query" in fetch.stdout
    assert "--max-chars" in fetch.stdout
    assert "--json" in fetch.stdout
    assert "pypdf" in fetch.stdout.lower()
    assert "trafilatura" in fetch.stdout.lower()


def test_map_help_lists_caller_supplied_region_flags() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "map", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    assert "--tagged-states" in proc.stdout
    assert "--inset" in proc.stdout
    assert "--as-of" in proc.stdout


def test_doc_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "no-such.pdf"
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "doc", str(missing)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 1
    assert "not found" in (proc.stderr + proc.stdout).lower()


def test_table_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "no-such.csv"
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "table", str(missing)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 1
    assert "not found" in (proc.stderr + proc.stdout).lower()


def test_parse_pages_range_and_swap() -> None:
    assert parse_pages(None, 3) == [1, 2, 3]
    assert parse_pages("1-2,5", 5) == [1, 2, 5]
    assert parse_pages("4-2", 5) == [2, 3, 4]
    assert parse_pages("9", 3) == []


def test_doc_json_engine_is_pypdf(tmp_path: Path) -> None:
    from pdfwrite import write_text_pdf

    pdf = tmp_path / "one.pdf"
    write_text_pdf(pdf, ["hello pypdf extract"])
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "doc",
            str(pdf),
            "--out-dir",
            str(out),
            "--json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["engine"] == "pypdf"
    assert "hello pypdf extract" in Path(data["digest_path"]).read_text(encoding="utf-8")


def test_version_and_help_do_not_import_heavy_modules_and_start_quickly() -> None:
    script = """
import sys
blocked = {
    "pandas", "matplotlib", "trafilatura", "geopy",
    "reportlab", "pypdf", "openpyxl", "xlrd", "numpy",
}
class Finder:
    def find_spec(self, fullname, path, target=None):
        root = fullname.split(".", 1)[0]
        if root in blocked:
            raise ImportError(fullname)
        return None
sys.meta_path.insert(0, Finder())
from gb.cli import main
for args in (["--version"], ["--help"], ["bootstrap", "--help"]):
    try:
        code = main(args)
    except SystemExit as exc:
        code = exc.code
    if code not in (0, None):
        raise SystemExit(code or 1)
"""
    env = _env()
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    times: list[float] = []
    for _ in range(5):
        started = time.perf_counter()
        timed = subprocess.run(
            [sys.executable, "-m", "gb", "--version"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        times.append(time.perf_counter() - started)
    assert timed.returncode == 0, timed.stderr
    times.sort()
    assert times[2] < 0.3
