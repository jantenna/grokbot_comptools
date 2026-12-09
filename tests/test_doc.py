"""Tests for gb doc digests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pdfwrite import write_graphics_only_pdf, write_text_pdf

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


def _make_pdf(path: Path, pages: list[str]) -> None:
    write_text_pdf(path, pages, font_size=12)


def _make_image_only_pdf(path: Path) -> None:
    write_graphics_only_pdf(path)


@pytest.fixture()
def text_pdf(tmp_path: Path) -> Path:
    path = tmp_path / "brief.pdf"
    _make_pdf(
        path,
        [
            "Page one about apples and logistics.",
            "Page two about bananas.",
            "CRITICAL: cold-chain breach on lot 99.",
        ],
    )
    return path


def test_doc_digest_to_file(tmp_path: Path, text_pdf: Path) -> None:
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "doc",
            str(text_pdf),
            "--query",
            "cold-chain",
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
    assert Path(data["digest_path"]).is_file()
    assert data["chars_out"] < 5000
    assert data["citations"]
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "cold-chain" in body.lower()
    assert "bananas" not in body.lower()


def test_image_only_pdf_fails_loud(tmp_path: Path) -> None:
    path = tmp_path / "scan.pdf"
    _make_image_only_pdf(path)
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "doc", str(path), "--out-dir", str(tmp_path / "d")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 2
    combined = proc.stderr + proc.stdout
    assert "OCR" in combined or "text layer" in combined or "extractable text" in combined


def test_doc_html_uses_main_text(tmp_path: Path) -> None:
    html = tmp_path / "note.html"
    html.write_text(
        "<html><body><h1>Title</h1><p>Alpha secret sauce.</p>"
        "<p>Beta filler.</p></body></html>",
        encoding="utf-8",
    )
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "doc",
            str(html),
            "--query",
            "secret",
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
    assert "secret" in body.lower()
    assert "<p>" not in body
    assert data["engine"] == "trafilatura"


@pytest.mark.parametrize(
    ("name", "hint"),
    [("deck.pptx", "soffice --headless --convert-to pdf"), ("memo.docx", "soffice"), ("book.xlsx", "gb table")],
)
def test_doc_refuses_office_with_hint(tmp_path: Path, name: str, hint: str) -> None:
    f = tmp_path / name
    f.write_bytes(b"PK\x03\x04 not really office")
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "doc", str(f), "--out-dir", str(tmp_path / "d")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode != 0
    assert hint in proc.stderr + proc.stdout


def test_doc_human_stdout_is_path_and_preview(tmp_path: Path, text_pdf: Path) -> None:
    """Body stays in the digest file; stdout is the path plus a short preview."""
    out = tmp_path / "digests"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "gb",
            "doc",
            str(text_pdf),
            "--out-dir",
            str(out),
            "--preview-chars",
            "40",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    assert "digest:" in proc.stdout
    assert "preview:" in proc.stdout
    assert "token savings" not in proc.stdout.lower()
    digest_files = list(out.glob("*.md"))
    assert len(digest_files) == 1
    body = digest_files[0].read_text(encoding="utf-8")
    assert "bananas" in body.lower()
    assert "bananas" not in proc.stdout.lower()
    assert str(digest_files[0]) in proc.stdout


def test_doc_help_describes_digest_stdout() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "doc", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 0, proc.stderr
    lowered = proc.stdout.lower()
    assert "preview" in lowered
    assert "digest" in lowered
    assert "token savings" not in lowered
    assert "--stdout-full" in proc.stdout
