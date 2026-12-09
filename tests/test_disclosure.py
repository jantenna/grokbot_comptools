"""Silent loss is a defect: thin extraction and truncation must be announced."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from jsfixtures import build_html_js_board, build_html_js_catalog, build_html_js_shell
from gb.cli import main
from gb.digest import parse_truncation, select_sections, truncation_note
from gb.fetch import EXIT_THIN, EXIT_TRUNCATED, thin_extraction, with_headline
from gb.publicweb import FetchResult
from pdfwrite import write_text_pdf

JS_PHRASE = "looks like a JavaScript page; data not in HTML; use a browser"

URL = "https://example.com/page"

JS_SHELL = (
    "<!doctype html><html><head><title>App</title><script>"
    + "var bundle='" + "x" * 3000 + "';</script></head>"
    "<body><div id=\"root\"></div><noscript>You need to enable JavaScript to run this app.</noscript></body></html>"
)


def _article(paragraphs: int = 60) -> str:
    body = "".join(
        f"<p>Section {i} discusses topic{i} with enough words to count as real prose for the page.</p>"
        for i in range(paragraphs)
    )
    return (
        "<html><head><title>Long article about topics</title></head><body><article>"
        f"<h1>Long article about topics</h1>{body}</article></body></html>"
    )


def _patch(monkeypatch, html: str) -> None:
    res = FetchResult(
        body=html.encode(), content_type="text/html", final_url=URL, status=200,
        headers={"Content-Type": "text/html"},
    )
    monkeypatch.setattr("gb.fetch.fetch_public", lambda url, **k: res)


def _run(args: list[str], tmp_path: Path, capsys) -> tuple[int, str, str]:
    code = main([*args, "--out-dir", str(tmp_path)])
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def test_thin_extraction_flags_js_shell_not_short_static_page() -> None:
    assert thin_extraction(JS_SHELL, "")["thin"] is True
    short = "<html><body><h1>Example Domain</h1><p>This domain is for use in examples.</p></body></html>"
    assert thin_extraction(short, "Example Domain This domain is for use in examples.")["thin"] is False


def test_fetch_warns_on_js_shell(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, JS_SHELL)
    # --no-fallback: this test asserts the thin/JS warning path, not the browser rescue.
    code, out, err = _run(["fetch", URL, "--json", "--no-fallback"], tmp_path, capsys)
    assert code == 0  # warn by default, fail only under --strict
    assert "WARNING" in err and "browser" in err.lower()
    data = json.loads(out)
    assert data["extraction"]["thin"] is True
    assert data["extraction"]["js_page"] is True
    assert any(JS_PHRASE in w for w in data["warnings"])


def test_fetch_strict_exit_codes(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, JS_SHELL)
    code, _, _ = _run(["fetch", URL, "--strict", "--no-fallback"], tmp_path, capsys)
    assert code == EXIT_THIN == 4
    _patch(monkeypatch, _article())
    code, out, err = _run(["fetch", URL, "--max-chars", "800", "--strict"], tmp_path, capsys)
    assert code == EXIT_TRUNCATED == 5
    assert "truncated" in err
    code, _, _ = _run(["fetch", URL, "--max-chars", "999999", "--strict"], tmp_path, capsys)
    assert code == 0


def test_fetch_reports_truncation_amount(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, _article())
    code, out, err = _run(["fetch", URL, "--max-chars", "800", "--json"], tmp_path, capsys)
    assert code == 0
    data = json.loads(out)
    assert data["truncated"] is True
    assert data["chars_cut"] > 0 and data["chars_total"] > 800
    note = next(w for w in data["warnings"] if w.startswith("truncated:"))
    assert f"{data['chars_cut']} cut" in note and "--query" in note and "--max-chars" in note
    digest = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "- warnings:" in digest


def test_fetch_full_page_has_no_warnings(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, _article(5))
    code, out, err = _run(["fetch", URL, "--json"], tmp_path, capsys)
    data = json.loads(out)
    assert code == 0 and data["warnings"] == [] and data["truncated"] is False and "WARNING" not in err


def test_fetch_human_output_prints_warning_line(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, _article())
    _, out, _ = _run(["fetch", URL, "--max-chars", "800"], tmp_path, capsys)
    assert "warning: truncated:" in out


def test_fetch_query_on_thin_page_says_why(monkeypatch, tmp_path: Path, capsys) -> None:
    _patch(monkeypatch, JS_SHELL)
    code, _, err = _run(["fetch", URL, "--query", "price", "--no-fallback"], tmp_path, capsys)
    assert code != 0 and JS_PHRASE in err


@pytest.mark.parametrize("builder", [build_html_js_shell, build_html_js_catalog, build_html_js_board])
def test_fetch_js_fixtures_warn_and_strict_exits_4(monkeypatch, tmp_path: Path, capsys, builder) -> None:
    html, url = builder()
    _patch(monkeypatch, html)
    code, out, err = _run(["fetch", url, "--no-fallback"], tmp_path, capsys)
    assert code == 0
    assert JS_PHRASE in out and JS_PHRASE in err
    code, _out, _err = _run(["fetch", url, "--strict", "--json", "--no-fallback"], tmp_path, capsys)
    assert code == EXIT_THIN == 4


def test_with_headline_prepends_missing_title_only() -> None:
    html = "<html><head><title>Big Contract Award Announced</title></head><body><p>Body.</p></body></html>"
    assert with_headline(html, "Body text only.").startswith("# Big Contract Award Announced")
    already = "Big Contract Award Announced\n\nBody text only."
    assert with_headline(html, already) == already


def test_truncation_note_roundtrip() -> None:
    note = truncation_note(100, 400, detail="Pages shown: 1.")
    assert "300 cut, 75%" in note and "Pages shown: 1." in note
    assert parse_truncation(["other", note]) == (100, 400)
    assert parse_truncation(["nothing"]) is None


def test_select_sections_all_words_fallback_and_line_cut() -> None:
    text = "intro block\n\nthe quick brown fox\n\nunrelated\n\nbrown things and a quick one"
    kept, _, _ = select_sections(text, "quick fox")
    assert "quick brown fox" in kept and "unrelated" not in kept
    big = "\n".join(f"line {i} filler filler filler filler" for i in range(400)) + "\nline 400 ERROR boom\n" + "tail\n" * 50
    kept, _, _ = select_sections(big, "ERROR")
    assert "ERROR boom" in kept and len(kept) < len(big) / 10


def test_doc_log_is_read_as_plain_text(tmp_path: Path, capsys) -> None:
    log = tmp_path / "svc.log"
    log.write_text("2026-01-01 INFO start, ok\n2026-01-01 ERROR db down, retrying\n", encoding="utf-8")
    code, out, _ = _run(["doc", str(log), "--json"], tmp_path / "o", capsys)
    assert code == 0
    digest = Path(json.loads(out)["digest_path"]).read_text(encoding="utf-8")
    assert "ERROR db down, retrying" in digest and "| 2026" not in digest


def test_doc_pdf_truncation_lists_pages(tmp_path: Path, capsys) -> None:
    pdf = tmp_path / "r.pdf"
    write_text_pdf(pdf, "\n\n".join(f"Page marker {i} " + "word " * 200 for i in range(12)))
    code, out, _ = _run(["doc", str(pdf), "--max-chars", "1500", "--json"], tmp_path / "o", capsys)
    data = json.loads(out)
    assert code == 0 and data["truncated"] is True and data["chars_cut"] > 0
    assert any("truncated:" in w for w in data["warnings"])


def test_table_discloses_head_rows_and_sheets(tmp_path: Path, capsys) -> None:
    csv = tmp_path / "big.csv"
    pd.DataFrame({"id": range(500), "v": [i * 1.5 for i in range(500)]}).to_csv(csv, index=False)
    code, out, _ = _run(["table", str(csv), "--json"], tmp_path / "o", capsys)
    digest = Path(json.loads(out)["digest_path"]).read_text(encoding="utf-8")
    assert code == 0 and "of 500 rows" in digest

    xlsx = tmp_path / "b.xlsx"
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        pd.DataFrame({"a": [1]}).to_excel(w, sheet_name="One", index=False)
        pd.DataFrame({"b": [2]}).to_excel(w, sheet_name="Two", index=False)
    code, out, _ = _run(["table", str(xlsx), "--json"], tmp_path / "o2", capsys)
    digest = Path(json.loads(out)["digest_path"]).read_text(encoding="utf-8")
    assert "sheets: One (shown), Two" in digest and "--sheet" in digest


def test_table_stats_has_aggregates(tmp_path: Path, capsys) -> None:
    csv = tmp_path / "t.csv"
    pd.DataFrame({"id": range(100), "total": [1.0] * 99 + [9876.54], "cat": ["a", "b"] * 50}).to_csv(csv, index=False)
    code, out, _ = _run(["table", str(csv), "--stats", "--head", "0", "--json"], tmp_path / "o", capsys)
    digest = Path(json.loads(out)["digest_path"]).read_text(encoding="utf-8")
    assert code == 0 and "9876.54" in digest and "min" in digest.lower()


@pytest.mark.parametrize("flag", ["--strict", "--no-fallback"])
def test_fetch_help_mentions_strict(flag: str, capsys) -> None:
    with pytest.raises(SystemExit):
        main(["fetch", "--help"])
    assert flag in capsys.readouterr().out
