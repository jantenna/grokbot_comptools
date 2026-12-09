"""Tests for gb fetch / gb web — mocked HTTP, no live network."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from gb.cli import main
from gb.fetch import html_main_text
from gb.publicweb import FetchResult, PublicWebError, fetch_public, looks_like_pdf
from pdfwrite import write_text_pdf

ROOT = Path(__file__).resolve().parents[1]

LONG_FILLER = (
    "This filler paragraph exists only so the page is long enough to prove "
    "stdout is a short preview, not the whole article. " * 80
)


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


def _html_page(*, unique: str = "COLD_CHAIN_UNIQUE_MARKER") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Cold chain warehouse brief</title></head>
<body>
<article>
  <h1>Cold chain warehouse operations</h1>
  <p>
    Site logistics for a cold chain warehouse on Industrial Campus Dr.
    Keep dock doors closed except during staged unloads.
  </p>
  <p>{unique}</p>
  <p>{LONG_FILLER}</p>
  <p>Banana pallet notes are unrelated filler for query tests.</p>
</article>
</body>
</html>
"""


def _html_fetch(
    html: str,
    url: str = "https://example.com/cold-chain-warehouse",
    content_type: str = "text/html",
) -> FetchResult:
    return FetchResult(
        body=html.encode("utf-8"),
        content_type=content_type,
        final_url=url,
        status=200,
        headers={"Content-Type": content_type},
    )


def test_looks_like_pdf_path_and_type() -> None:
    assert looks_like_pdf("https://example.com/a.pdf") is True
    assert looks_like_pdf("https://example.com/a", "application/pdf") is True
    assert looks_like_pdf("https://example.com/a", "text/html", b"%PDF-1.7") is True
    assert looks_like_pdf("https://example.com/a", "text/html", b"<html>") is False


def test_html_main_text_not_raw_html() -> None:
    html = _html_page()
    text = html_main_text(html)
    assert "cold chain warehouse" in text.lower()
    assert "Industrial Campus Dr" in text
    assert "<html" not in text.lower()


def test_fetch_html_short_stdout(monkeypatch, tmp_path: Path, capsys) -> None:
    html = _html_page()
    monkeypatch.setattr("gb.fetch.fetch_public", lambda url, **k: _html_fetch(html, url))
    # Force trafilatura path so this suite does not depend on a host firecrawl binary.
    code = main(
        [
            "fetch",
            "https://example.com/cold-chain-warehouse",
            "--out-dir",
            str(tmp_path),
            "--query",
            "cold chain warehouse",
            "--no-fallback",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "digest:" in captured.out
    assert "preview:" in captured.out
    assert "<html" not in captured.out.lower()
    assert LONG_FILLER.strip() not in captured.out
    assert len(captured.out) < len(html)
    digest_files = list(tmp_path.glob("*.md"))
    assert digest_files
    body = digest_files[0].read_text(encoding="utf-8")
    assert "https://example.com/cold-chain-warehouse" in body
    assert "cold chain warehouse" in body.lower()
    assert "trafilatura" in body


def test_html_main_text_keeps_identifiers_unescaped() -> None:
    """trafilatura 2.3.x backslash-escapes markdown punctuation in prose.

    That was the real reason test_fetch_json_and_web_alias failed there:
    `COLD_CHAIN_UNIQUE_MARKER` came out as `COLD\\_CHAIN\\_UNIQUE\\_MARKER`.
    gb now unescapes, so identifiers stay greppable on every supported version.
    """
    html = (
        "<html><body><article><h1>Title here</h1><p>" + ("Body sentence for the page. " * 30)
        + "</p><p>Call asyncio.to_thread or MY_CONST with a*b and [x].</p><p>"
        + ("Closing sentence for the page. " * 30) + "</p></article></body></html>"
    )
    text = html_main_text(html)
    assert "asyncio.to_thread" in text and "MY_CONST" in text
    assert "a*b" in text and "\\_" not in text


def test_unescape_markdown_unit() -> None:
    from gb.fetch import unescape_markdown

    assert unescape_markdown(r"to\_thread \*x\* \[y\] keep \n") == r"to_thread *x* [y] keep \n"


def test_fetch_json_and_web_alias(monkeypatch, tmp_path: Path, capsys) -> None:
    html = _html_page()
    monkeypatch.setattr("gb.fetch.fetch_public", lambda url, **k: _html_fetch(html, url))
    code = main(
        [
            "web",
            "https://example.com/cold-chain-warehouse",
            "--out-dir",
            str(tmp_path),
            "--json",
            "--no-fallback",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["source"] == "https://example.com/cold-chain-warehouse"
    assert Path(data["digest_path"]).is_file()
    assert data["chars_out"] < len(html)
    digest_text = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "COLD_CHAIN_UNIQUE_MARKER" in digest_text


def test_fetch_query_filters_sections(monkeypatch, tmp_path: Path, capsys) -> None:
    html = _html_page()
    monkeypatch.setattr("gb.fetch.fetch_public", lambda url, **k: _html_fetch(html, url))
    code = main(
        [
            "fetch",
            "https://example.com/ops",
            "--query",
            "banana",
            "--out-dir",
            str(tmp_path),
            "--json",
            "--no-fallback",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "banana" in body.lower()


def test_fetch_pdf_uses_pypdf(monkeypatch, tmp_path: Path, capsys) -> None:
    pdf = tmp_path / "src.pdf"
    write_text_pdf(
        pdf,
        ["Cold chain warehouse brief on Industrial Campus Dr. Lot 99 hold."],
    )
    raw = pdf.read_bytes()

    def _pdf(url: str, **k: object) -> FetchResult:
        return FetchResult(
            body=raw,
            content_type="application/pdf",
            final_url=url,
            status=200,
            headers={"Content-Type": "application/pdf"},
        )

    monkeypatch.setattr("gb.fetch.fetch_public", _pdf)
    out = tmp_path / "digests"
    code = main(
        [
            "fetch",
            "https://example.com/a.pdf",
            "--out-dir",
            str(out),
            "--query",
            "cold chain warehouse",
            "--json",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "pypdf"
    assert data["source"] == "https://example.com/a.pdf"
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "cold chain warehouse" in body.lower()
    assert "Industrial Campus Dr" in body


def test_fetch_login_wall_exit_3(monkeypatch, capsys) -> None:
    def _boom(url: str, **k: object) -> FetchResult:
        raise PublicWebError("login wall: page is a login wall", code=3)

    monkeypatch.setattr("gb.fetch.fetch_public", _boom)
    code = main(["fetch", "https://example.com/portal"])
    captured = capsys.readouterr()
    assert code == 3
    assert "login wall" in captured.err


def test_fetch_linkedin_refused() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "fetch", "https://www.linkedin.com/in/someone"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode == 3
    assert "LinkedIn" in proc.stderr


def test_fetch_public_rejects_credentials_in_url() -> None:
    try:
        fetch_public("https://user:secret@example.com/page")
    except PublicWebError as exc:
        assert exc.code == 3
        assert "credentials" in str(exc).lower() or "login" in str(exc).lower()
    else:
        raise AssertionError("expected PublicWebError")


def test_fetch_no_pdfurl_subcommand() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "gb", "pdfurl", "https://example.com/a.pdf"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )
    assert proc.returncode != 0
    combined = (proc.stdout + proc.stderr).lower()
    assert "invalid choice" in combined or "unrecognized" in combined or "pdfurl" in combined
