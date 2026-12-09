"""firecrawl-local first for ``gb fetch``, with trafilatura fallback.

Uses a stub binary on PATH — no real firecrawl-local, no network scrape.
"""

from __future__ import annotations

import json
import os
import stat
import textwrap
from pathlib import Path

from gb.cli import main
from gb.fetch import (
    FIRECRAWL_BIN,
    FetchError,
    fallback_enabled,
    firecrawl_improves,
    firecrawl_usable,
    needs_firecrawl_fallback,
    scrape_firecrawl_local,
    strip_firecrawl_noise,
    thin_extraction,
)
from gb.publicweb import FetchResult

URL = "https://example.com/js-app"

JS_SHELL = (
    "<!doctype html><html><head><title>App</title><script>"
    + "var bundle='"
    + "x" * 3000
    + "';</script></head>"
    "<body><div id=\"root\"></div>"
    "<noscript>You need to enable JavaScript to run this app.</noscript>"
    "</body></html>"
)

RICH_ARTICLE = (
    "<html><head><title>Long article about topics</title></head><body><article>"
    "<h1>Long article about topics</h1>"
    + "".join(
        f"<p>Section {i} discusses topic{i} with enough words to count as real prose.</p>"
        for i in range(20)
    )
    + "</article></body></html>"
)

STUB_MARKDOWN = (
    "# Rendered quotes\n\n"
    + ("The only way to do great work is to love what you do. " * 20)
    + "\n"
)
SHORT_STUB = "Loading...\n"
# Below THIN_BARE_TEXT_CHARS (200) so firecrawl_usable rejects it.
THIN_STUB = "Almost nothing here.\n"


def _patch_html(monkeypatch, html: str, url: str = URL) -> None:
    res = FetchResult(
        body=html.encode(),
        content_type="text/html",
        final_url=url,
        status=200,
        headers={"Content-Type": "text/html"},
    )
    monkeypatch.setattr("gb.fetch.fetch_public", lambda u, **k: res)


def _write_stub(bin_dir: Path, *, body: str, exit_code: int = 0, sleep_sec: float = 0) -> Path:
    """Install a stub ``firecrawl-local`` that records argv and prints markdown."""
    stub = bin_dir / FIRECRAWL_BIN
    marker = bin_dir / "firecrawl-called"
    script = textwrap.dedent(
        f"""\
        #!/usr/bin/env python3
        import json, sys, time
        from pathlib import Path
        Path({str(marker)!r}).write_text(
            json.dumps({{"argv": sys.argv[1:], "env_cloud": __import__("os").environ.get("FIRECRAWL_CLOUD")}}),
            encoding="utf-8",
        )
        if {sleep_sec!r}:
            time.sleep({sleep_sec!r})
        if {exit_code!r} != 0:
            sys.stderr.write("stub fail\\n")
            sys.exit({exit_code!r})
        sys.stdout.write({body!r})
        """
    )
    stub.write_text(script, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return marker


def _with_stub_path(monkeypatch, bin_dir: Path) -> None:
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    # Ensure firecrawl-first is on unless a test opts out.
    monkeypatch.delenv("GB_FETCH_FALLBACK", raising=False)


def test_needs_fallback_matches_thin_empty_js() -> None:
    stats = thin_extraction(JS_SHELL, "enable javascript")
    assert needs_firecrawl_fallback(stats, "enable javascript") is True
    assert needs_firecrawl_fallback({"thin": False, "js_page": False}, "") is True
    rich = thin_extraction(RICH_ARTICLE, "Long article " * 40)
    assert rich["thin"] is False
    assert needs_firecrawl_fallback(rich, "Long article " * 40) is False


def test_fallback_opt_out_flag_and_env(monkeypatch) -> None:
    assert fallback_enabled() is True
    assert fallback_enabled(no_fallback=True) is False
    monkeypatch.setenv("GB_FETCH_FALLBACK", "off")
    assert fallback_enabled() is False
    monkeypatch.setenv("GB_FETCH_FALLBACK", "0")
    assert fallback_enabled() is False


def test_normal_page_prefers_firecrawl_when_installed(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, RICH_ARTICLE)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "firecrawl-local"
    assert data["extraction"]["source"] == "firecrawl-local"
    assert marker.is_file()
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "love what you do" in body


def test_js_page_calls_stub_and_marks_source(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "firecrawl-local"
    assert data["extraction"]["source"] == "firecrawl-local"
    assert data["extraction"].get("thin") is False
    assert data["warnings"] == []
    body = Path(data["digest_path"]).read_text(encoding="utf-8")
    assert "love what you do" in body
    assert "firecrawl-local" in body
    assert marker.is_file()
    meta = json.loads(marker.read_text(encoding="utf-8"))
    assert meta["argv"][:3] == ["scrape", URL, "--markdown"]
    assert meta["argv"][3:5] == ["--browser", "auto"]
    assert "--public-only" not in meta["argv"]
    assert meta["env_cloud"] == "off"


def test_short_stub_markdown_falls_back_to_trafilatura(monkeypatch, tmp_path: Path, capsys) -> None:
    """Empty/thin firecrawl output must fall back to trafilatura."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=SHORT_STUB)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert marker.is_file()
    assert firecrawl_usable(SHORT_STUB) is False
    assert firecrawl_usable(THIN_STUB) is False
    assert firecrawl_usable(STUB_MARKDOWN) is True
    assert firecrawl_improves("enable javascript", SHORT_STUB) is False
    assert firecrawl_improves("enable javascript", STUB_MARKDOWN) is True


def test_strip_firecrawl_noise_drops_images_unwraps_links_and_nav() -> None:
    md = "\n".join(
        [
            "# Title",
            "![logo](https://example.com/a.png)",
            "- [Home](https://example.com/)",
            "- [Docs](https://example.com/docs)",
            "- [Blog](https://example.com/blog)",
            "- [About](https://example.com/about)",
            "See the [guide](https://example.com/guide) for details.",
            "Body paragraph stays.",
        ]
    )
    out = strip_firecrawl_noise(md)
    assert "![logo]" not in out
    assert "https://example.com/guide" not in out
    assert "guide" in out
    assert "Body paragraph stays." in out
    # Nav link-only runs: keep at most two unwrapped labels, then ellipsis.
    assert out.count("Home") <= 1
    assert "…" in out


def test_missing_binary_uses_trafilatura(monkeypatch, tmp_path: Path, capsys) -> None:
    # Empty PATH so which("firecrawl-local") fails; keep system bins out.
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    (tmp_path / "empty-bin").mkdir()
    monkeypatch.delenv("GB_FETCH_FALLBACK", raising=False)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert any("JavaScript" in w or "browser" in w for w in data["warnings"])


def test_stub_nonzero_falls_back(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN, exit_code=2)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert marker.is_file()


def test_opt_out_skips_firecrawl_even_when_installed(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, RICH_ARTICLE)

    code = main(
        ["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json", "--no-fallback"]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert not marker.exists(), "firecrawl-local must not run when opted out"


def test_env_opt_out_skips_firecrawl(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GB_FETCH_FALLBACK", "off")
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert not marker.exists()


def test_timeout_falls_back(monkeypatch, tmp_path: Path, capsys) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN, sleep_sec=2.0)
    _with_stub_path(monkeypatch, bin_dir)
    monkeypatch.setattr("gb.fetch.FIRECRAWL_TIMEOUT_SEC", 0.2)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert marker.is_file()


def test_scrape_firecrawl_local_unit_fail_open(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    (tmp_path / "empty").mkdir()
    assert scrape_firecrawl_local(URL) is None


def test_empty_html_main_text_still_tries_firecrawl(monkeypatch, tmp_path: Path, capsys) -> None:
    """Empty html_main_text must still attempt firecrawl-local first."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = _write_stub(bin_dir, body=STUB_MARKDOWN)
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, "<html><body></body></html>")

    def _boom(_html: str) -> str:
        raise FetchError("trafilatura produced empty main text")

    monkeypatch.setattr("gb.fetch.html_main_text", _boom)
    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "firecrawl-local"
    assert data["extraction"]["source"] == "firecrawl-local"
    assert marker.is_file()


def test_broken_firecrawl_stdout_keeps_trafilatura(monkeypatch, tmp_path: Path, capsys) -> None:
    """Broken firecrawl stdout must keep the trafilatura path, not crash."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Emit invalid UTF-8 via a binary that writes bytes then exits 0 — stub uses text.
    # Nonzero path already covered; here return empty after "success".
    marker = _write_stub(bin_dir, body="")
    _with_stub_path(monkeypatch, bin_dir)
    _patch_html(monkeypatch, JS_SHELL)

    code = main(["fetch", URL, "--out-dir", str(tmp_path / "out"), "--json"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    data = json.loads(captured.out)
    assert data["engine"] == "trafilatura"
    assert data["extraction"]["thin"] is True
    assert marker.is_file()


def test_decode_failure_kills_process(monkeypatch, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / FIRECRAWL_BIN
    stub.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys, time\n"
        "sys.stdout.buffer.write(b'\\xff\\xfe not utf8')\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.delenv("GB_FETCH_FALLBACK", raising=False)
    monkeypatch.setattr("gb.fetch.FIRECRAWL_TIMEOUT_SEC", 1.0)

    killed: list[int] = []

    def _track_kill(proc) -> None:
        killed.append(proc.pid)
        try:
            os.killpg(proc.pid, 9)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.communicate(timeout=1)
        except Exception:
            pass

    monkeypatch.setattr("gb.fetch._kill_firecrawl_process", _track_kill)
    assert scrape_firecrawl_local(URL) is None
    assert killed, "decode failure must tear down the firecrawl process"


def test_lock_busy_fail_open(monkeypatch, tmp_path: Path) -> None:
    import tempfile
    from pathlib import Path as P

    from gb.fetch import FIRECRAWL_LOCK_NAME

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir, body=STUB_MARKDOWN)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    lock_path = P(tempfile.gettempdir()) / FIRECRAWL_LOCK_NAME
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert scrape_firecrawl_local(URL, timeout=0.2) is None
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)
