"""Tests for gb table digests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


@pytest.fixture()
def sample_csv(tmp_path: Path) -> Path:
    path = tmp_path / "sales.csv"
    df = pd.DataFrame(
        {
            "Region": ["EU", "US", "EU", "APAC", "US"],
            "Amount": [10, 200, 15, 5, 90],
            "Note": ["ok", "rush", "cold-chain delay", "ok", "hold"],
        }
    )
    df.to_csv(path, index=False)
    return path


@pytest.fixture()
def sample_xlsx(tmp_path: Path) -> Path:
    path = tmp_path / "book.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        pd.DataFrame({"A": [1, 2], "B": ["x", "y"]}).to_excel(
            writer, sheet_name="Alpha", index=False
        )
        pd.DataFrame({"Sku": ["Z1", "Z2"], "Qty": [3, 9]}).to_excel(
            writer, sheet_name="Inventory", index=False
        )
    return path


def test_table_schema_and_contains(tmp_path: Path, sample_csv: Path) -> None:
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "table",
            str(sample_csv),
            "--contains",
            "cold-chain",
            "--head",
            "5",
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
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "Schema" in body
    assert "cold-chain" in body.lower()
    assert "rush" not in body.lower()
    assert data["bytes_in"] > data["bytes_out"] or data["chars_out"] < 5000


def test_table_where(tmp_path: Path, sample_csv: Path) -> None:
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "table",
            str(sample_csv),
            "--where",
            "Amount > 50",
            "--columns",
            "Region,Amount",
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
    body = Path(json.loads(proc.stdout)["digest_path"]).read_text(encoding="utf-8")
    assert "200" in body
    assert "90" in body
    assert "Note" not in body.split("## Head")[-1] or "Note" not in body


def test_table_list_sheets(tmp_path: Path, sample_xlsx: Path) -> None:
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "table",
            str(sample_xlsx),
            "--list-sheets",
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
    body = Path(json.loads(proc.stdout)["digest_path"]).read_text(encoding="utf-8")
    assert "Alpha" in body and "Inventory" in body


def test_table_sheet_select(tmp_path: Path, sample_xlsx: Path) -> None:
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "table",
            str(sample_xlsx),
            "--sheet",
            "Inventory",
            "--head",
            "5",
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
    body = Path(json.loads(proc.stdout)["digest_path"]).read_text(encoding="utf-8")
    assert "Sku" in body and "Z1" in body
