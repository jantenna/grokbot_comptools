"""URL → digest on disk (`gb fetch` / `gb web`).

Public-web only: cookie-less urllib + login-wall exit 3 (`gb.publicweb`).
HTML main text via trafilatura (Apache-2.0). PDF URLs are saved to a temp
file and run through the existing `gb doc` pypdf pipeline. There is no
`gb pdfurl` — pass a `.pdf` URL to `gb fetch`.

When the optional ``firecrawl-local`` binary is installed, ``gb fetch`` tries
it first (local scrape only; ``FIRECRAWL_CLOUD=off``), then falls back to
trafilatura if firecrawl is missing, fails, times out, or returns empty/thin
output. Opt out with ``--no-fallback`` or ``GB_FETCH_FALLBACK=off``.

Stdout is a short digest path + preview + citations, never the whole page.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import trafilatura

from gb.digest import (
    DigestResult,
    format_human,
    select_sections,
    slugify,
    truncation_note,
    write_digest,
)
from gb.doc import DocError, digest_pdf
from gb.publicweb import PublicWebError, fetch_public, looks_like_pdf


EXIT_THIN = 4  # --strict: extracted text is tiny next to the HTML
EXIT_TRUNCATED = 5  # --strict: the --max-chars cap cut the digest

# Thin-extraction rule (see `thin_extraction`): a page with a lot of HTML and
# almost no text is almost always JS-rendered or blocked.
THIN_TEXT_CHARS = 600
THIN_MIN_HTML_CHARS = 1500
THIN_BARE_TEXT_CHARS = 200
THIN_BARE_MIN_HTML_CHARS = 5000
_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)
_JS_HINT_RE = re.compile(
    r"enable javascript|requires javascript|javascript (?:is )?(?:disabled|required)"
    r"|id=[\"'](?:root|app|__next|__nuxt)[\"']",
    re.I,
)

FIRECRAWL_BIN = "firecrawl-local"
FIRECRAWL_TIMEOUT_SEC = 30
FIRECRAWL_LOCK_NAME = "gb-fetch-firecrawl.lock"
_IMAGE_ONLY_LINE_RE = re.compile(r"^\s*!\[.*?\]\(.*?\)\s*$")
_LINK_ONLY_LIST_RE = re.compile(r"^\s*[-*+]\s+\[[^\]]+\]\([^)]+\)\s*$")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BARE_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")


class FetchError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[: max_chars - 1] + "…", True


def url_slug(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.netloc or "page").split(":")[0]
    leaf = Path(parsed.path.rstrip("/")).name or host
    return slugify(leaf)


_MD_ESCAPE_RE = re.compile(r"\\([\\`*_\[\]<>~])")


def unescape_markdown(text: str) -> str:
    """Undo backslash escapes (``to\\_thread`` -> ``to_thread``).

    trafilatura 2.3.x escapes markdown punctuation in prose. That breaks exact
    identifier matches (``--query to_thread``) and costs extra tokens.
    """
    return _MD_ESCAPE_RE.sub(r"\1", text)


def html_main_text(html: str) -> str:
    """Main text via trafilatura. Prefer markdown; never return raw HTML."""
    extracted = trafilatura.extract(
        html,
        include_tables=True,
        include_comments=False,
        favor_recall=True,
        output_format="markdown",
    )
    if extracted and extracted.strip():
        return unescape_markdown(extracted.strip())
    extracted = trafilatura.extract(
        html,
        include_tables=True,
        include_comments=False,
        favor_recall=True,
    )
    if extracted and extracted.strip():
        return extracted.strip()
    fallback = trafilatura.html2txt(html)
    if fallback and fallback.strip():
        return fallback.strip()
    raise FetchError(
        "trafilatura produced empty main text (no readability fallback installed)"
    )


def filter_query(text: str, query: str | None) -> tuple[str, list[str]]:
    """Heading citations for a whole page (the query path is `select_sections`)."""
    citations: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            citations.append(line.lstrip("# ").strip()[:80])
            if len(citations) >= 12:
                break
    if not citations:
        citations.append("url:full")
    return text, citations


def thin_extraction(html: str, text: str) -> dict:
    """Compare extracted text with the HTML it came from.

    Returns stats plus ``thin``: True when there is a lot of HTML and almost no
    text (JS-rendered shell, bot wall, empty app root). Short real pages such as
    a 600-byte static page are not flagged.
    """
    html_chars, text_chars = len(html), len(text)
    script_chars = sum(len(m) for m in _SCRIPT_RE.findall(html))
    js_hint = bool(_JS_HINT_RE.search(html))
    thin = (
        html_chars >= THIN_MIN_HTML_CHARS
        and text_chars < THIN_TEXT_CHARS
        and (script_chars >= 2 * text_chars or js_hint)
    ) or (html_chars >= THIN_BARE_MIN_HTML_CHARS and text_chars < THIN_BARE_TEXT_CHARS)
    script_dominates = script_chars >= 400 and script_chars >= 2 * max(text_chars, 1)
    # A thin page whose body is a script, or that says it needs JavaScript, is a
    # shell. The useful data is not in the text gb can read.
    js_page = bool(thin and (js_hint or script_dominates))
    return {
        "html_chars": html_chars,
        "text_chars": text_chars,
        "script_chars": script_chars,
        "text_ratio": round(text_chars / html_chars, 4) if html_chars else 0.0,
        "thin": thin,
        "js_page": js_page,
    }


def thin_warning(stats: dict) -> str:
    if stats.get("js_page"):
        return (
            "looks like a JavaScript page; data not in HTML; use a browser "
            f"({stats['text_chars']} chars of text from {stats['html_chars']} chars of HTML)."
        )
    return (
        f"thin extraction: {stats['text_chars']} chars of text from {stats['html_chars']} chars of HTML "
        f"({stats['text_ratio']:.1%}). The page may be blocked, so this digest is NOT the page content. "
        "Use a browser and read the rendered text."
    )


def javascript_page_message(html: str) -> str | None:
    """Plain-English warning when the HTML is a JavaScript shell, else None."""
    try:
        text = html_main_text(html)
    except FetchError:
        text = ""
    stats = thin_extraction(html, text)
    if not stats.get("js_page"):
        return None
    return thin_warning(stats)


def fallback_enabled(*, no_fallback: bool = False) -> bool:
    """Firecrawl-first is on unless ``--no-fallback`` or ``GB_FETCH_FALLBACK=off``."""
    if no_fallback:
        return False
    val = os.environ.get("GB_FETCH_FALLBACK", "").strip().lower()
    return val not in {"off", "0", "false", "no"}


def needs_firecrawl_fallback(stats: dict, text: str) -> bool:
    """True when trafilatura output is empty / thin / JS-only (legacy helper)."""
    return (not text.strip()) or bool(stats.get("thin")) or bool(stats.get("js_page"))


def strip_firecrawl_noise(markdown: str) -> str:
    """Light post-clean for firecrawl markdown.

    Drops image-only lines, collapses link-only nav/footer list runs, then
    unwraps ``[text](url)`` to bare ``text``. Heading citations stay on the
    existing ``filter_query`` / ``select_sections`` path (no URL citation list).
    """
    out: list[str] = []
    link_run = 0
    for line in markdown.splitlines():
        if _IMAGE_ONLY_LINE_RE.match(line) or not _BARE_IMAGE_RE.sub("", line).strip():
            if link_run > 2:
                out.append("…")
            link_run = 0
            continue
        if _LINK_ONLY_LIST_RE.match(line):
            link_run += 1
            if link_run > 2:
                continue
            # Keep at most two link-list lines as unwrapped labels, then drop the rest.
            out.append(_MD_LINK_RE.sub(r"\1", line))
            continue
        if link_run > 2:
            out.append("…")
        link_run = 0
        cleaned = _BARE_IMAGE_RE.sub("", line)
        cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
        out.append(cleaned)
    if link_run > 2:
        out.append("…")
    # Collapse excess blank lines left by dropped chrome.
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def firecrawl_usable(markdown: str) -> bool:
    """Accept firecrawl output when it is non-empty and not a thin stub.

    Uses the bare thin floor (``THIN_BARE_TEXT_CHARS``), not the HTML-relative
    thin rule — firecrawl returns markdown, not a page shell to compare against.
    """
    md = markdown.strip()
    if not md or len(md) < THIN_BARE_TEXT_CHARS:
        return False
    # Common browser-shell stubs that are non-empty but useless.
    low = md.lower()
    if low in {"loading...", "loading", "enable javascript", "please enable javascript"}:
        return False
    return True


def firecrawl_improves(prior_text: str, markdown: str) -> bool:
    """Backward-compatible alias: usable firecrawl body (ignores prior length)."""
    return firecrawl_usable(markdown)


@contextmanager
def _firecrawl_lock(wait_sec: float):
    """Serialize browser scrapes; give up (fail open) if the lock stays busy."""
    path = Path(tempfile.gettempdir()) / FIRECRAWL_LOCK_NAME
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    deadline = time.monotonic() + max(wait_sec, 0.0)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("firecrawl-local lock busy")
                time.sleep(0.05)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(fd)


def _kill_firecrawl_process(proc: subprocess.Popen[str]) -> None:
    """SIGTERM the process group, then SIGKILL; always try to reap."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.communicate(timeout=5)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.communicate(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        pass


def scrape_firecrawl_local(url: str, *, timeout: float | None = None) -> str | None:
    """Run ``firecrawl-local scrape <url> --markdown`` locally. Fail open → None.

    Never passes ``--public-only`` (breaks DNS-mapped proxy environments). Never
    calls init/login or the cloud (``FIRECRAWL_CLOUD=off``). Browser mode is
    ``auto`` (CLI default).
    """
    binary = shutil.which(FIRECRAWL_BIN)
    if not binary:
        return None
    limit = FIRECRAWL_TIMEOUT_SEC if timeout is None else timeout
    deadline = time.monotonic() + limit
    env = os.environ.copy()
    env["FIRECRAWL_CLOUD"] = "off"
    cmd = [binary, "scrape", url, "--markdown", "--browser", "auto"]
    proc: subprocess.Popen[str] | None = None
    try:
        with _firecrawl_lock(max(0.0, deadline - time.monotonic())):
            remaining = max(0.05, deadline - time.monotonic())
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
                start_new_session=True,
            )
            try:
                stdout, _stderr = proc.communicate(timeout=remaining)
            except Exception:  # noqa: BLE001 — timeout/decode/etc.; kill then fail open
                _kill_firecrawl_process(proc)
                return None
    except (OSError, TimeoutError, UnicodeError, ValueError):
        if proc is not None and proc.poll() is None:
            _kill_firecrawl_process(proc)
        return None
    except Exception:  # noqa: BLE001 — fail open; never crash gb fetch
        if proc is not None and proc.poll() is None:
            _kill_firecrawl_process(proc)
        return None
    if proc.returncode != 0:
        return None
    md = (stdout or "").strip()
    if not md:
        return None
    return strip_firecrawl_noise(md)


_TITLE_SUFFIX_RE = re.compile(r"\s+[-|–—·:]\s+[^-|–—·:]{1,40}$")


def _page_title(html: str) -> str:
    try:
        meta = trafilatura.extract_metadata(html)
    except Exception:  # noqa: BLE001
        return ""
    title = (getattr(meta, "title", None) or "").strip()
    return re.sub(r"\s+", " ", title)


def with_headline(html: str, text: str) -> str:
    """Prepend the page title when trafilatura dropped the headline.

    trafilatura often keeps the body but not an <h1> outside <article>. A model
    needs the headline, and it costs about 15 tokens.
    """
    title = _page_title(html)
    if len(title) < 8:
        return text
    head = re.sub(r"\s+", " ", text[:1500]).lower()
    stripped = _TITLE_SUFFIX_RE.sub("", title).strip()
    if title.lower() in head or (len(stripped) >= 8 and stripped.lower() in head):
        return text
    return f"# {title}\n\n{text}"


@dataclass
class HtmlDigest:
    text: str
    citations: list[str]
    notes: list[str]
    warnings: list[str] = field(default_factory=list)
    extraction: dict = field(default_factory=dict)
    engine: str = "trafilatura"


def digest_html_url(
    *,
    url: str,
    html: str,
    query: str | None,
    max_chars: int,
    use_fallback: bool = True,
) -> HtmlDigest:
    """Digest HTML. Prefer firecrawl-local when installed; else trafilatura.

    ``use_fallback`` keeps the historical flag name: when True (default), try
    firecrawl-local first. When False (``--no-fallback`` /
    ``GB_FETCH_FALLBACK=off``), skip firecrawl and use trafilatura only.
    """
    notes: list[str] = [f"fetched {url}"]
    engine = "trafilatura"
    raw_text = ""
    empty_error: str | None = None
    warnings: list[str] = []
    stats: dict = {
        "html_chars": len(html),
        "text_chars": 0,
        "script_chars": 0,
        "text_ratio": 0.0,
        "thin": False,
        "js_page": False,
    }

    used_firecrawl = False
    if use_fallback:
        md = scrape_firecrawl_local(url)
        if md and firecrawl_usable(md):
            raw_text = md
            used_firecrawl = True
            engine = "firecrawl-local"
            notes.append("extractor: firecrawl-local")
            stats = {
                **stats,
                "text_chars": len(raw_text),
                "text_ratio": round(len(raw_text) / max(len(html), 1), 4),
                "thin": False,
                "js_page": False,
                "source": "firecrawl-local",
            }

    if not used_firecrawl:
        try:
            raw_text = html_main_text(html)
        except FetchError as exc:
            raw_text = ""
            empty_error = str(exc)
        stats = thin_extraction(html, raw_text)
        stats.setdefault("source", "trafilatura")
        if stats["thin"]:
            warnings.append(thin_warning(stats))
        elif empty_error:
            warnings.append(empty_error)

    if empty_error and not raw_text.strip():
        raise FetchError(empty_error)

    text = with_headline(html, raw_text) if engine == "trafilatura" else raw_text
    if query:
        text, citations, sel_notes = select_sections(text, query)
        notes.extend(sel_notes)
        if not text:
            msg = f"query {query!r} matched no sections."
            if stats["thin"] and warnings:
                msg += " " + warnings[0]
            raise FetchError(msg)
    else:
        text, citations = filter_query(text, None)
    total = len(text)
    text, truncated = _truncate(text, max_chars)
    if truncated:
        notes.append(truncation_note(len(text), total))
    if engine == "trafilatura":
        stats.setdefault("source", "trafilatura")
    return HtmlDigest(text, citations, notes, warnings, stats, engine)


def digest_pdf_url(
    *,
    url: str,
    raw: bytes,
    query: str | None,
    max_chars: int,
) -> tuple[str, list[int], list[str], list[str], Path]:
    slug = url_slug(url)
    tmp = Path(tempfile.mkdtemp(prefix="gb-fetch-")) / f"{slug}.pdf"
    tmp.write_bytes(raw)
    body, pages, citations, notes = digest_pdf(
        tmp,
        pages_spec=None,
        query=query,
        max_chars=max_chars,
        allow_empty=False,
    )
    notes = list(notes) + [f"fetched {url}", f"local copy: {tmp}"]
    return body, pages, citations, notes, tmp


def _emit(result: DigestResult, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_human(result))


def cmd_fetch(args: object) -> int:
    url = str(getattr(args, "url"))
    query = getattr(args, "query", None)
    max_chars = int(getattr(args, "max_chars", 12_000))
    preview_chars = int(getattr(args, "preview_chars", 600))
    out_dir = getattr(args, "out_dir", None)
    as_json = bool(getattr(args, "json", False))
    strict = bool(getattr(args, "strict", False))
    use_fallback = fallback_enabled(
        no_fallback=bool(getattr(args, "no_fallback", False))
    )

    try:
        fetched = fetch_public(url)
        raw = fetched.body
        final_url = fetched.final_url or url
        if looks_like_pdf(url, fetched.content_type, raw) or looks_like_pdf(
            final_url, fetched.content_type, raw
        ):
            body, pages, citations, notes, local = digest_pdf_url(
                url=final_url,
                raw=raw,
                query=query,
                max_chars=max_chars,
            )
            result = write_digest(
                source=local,
                body=body,
                engine="pypdf",
                pages=pages,
                citations=citations,
                bytes_in=len(raw),
                out_dir=Path(out_dir) if out_dir else None,
                query=query,
                notes=notes,
                preview_chars=preview_chars,
                source_label=final_url,
                hash_bytes=raw,
                meta_extra={"url": final_url, "content_type": fetched.content_type},
            )
        else:
            html = raw.decode("utf-8", errors="replace")
            page = digest_html_url(
                url=final_url,
                html=html,
                query=query,
                max_chars=max_chars,
                use_fallback=use_fallback,
            )
            result = write_digest(
                source=Path(f"{url_slug(final_url)}.html"),
                body=page.text,
                warnings=page.warnings,
                extraction=page.extraction,
                engine=page.engine,
                pages=[],
                citations=page.citations,
                bytes_in=len(raw),
                out_dir=Path(out_dir) if out_dir else None,
                query=query,
                notes=page.notes,
                preview_chars=preview_chars,
                source_label=final_url,
                hash_bytes=raw,
                meta_extra={"url": final_url, "content_type": fetched.content_type},
            )
    except PublicWebError as exc:
        print(f"gb fetch: {exc}", file=sys.stderr)
        return exc.code
    except FetchError as exc:
        print(f"gb fetch: {exc}", file=sys.stderr)
        return exc.code
    except DocError as exc:
        print(f"gb fetch: {exc}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001
        print(f"gb fetch: {exc}", file=sys.stderr)
        return 1

    _emit(result, as_json=as_json)
    for w in result.warnings:
        print(f"gb fetch: WARNING: {w}", file=sys.stderr)
    if strict:
        if result.extraction.get("thin"):
            return EXIT_THIN
        if result.truncated:
            return EXIT_TRUNCATED
    return 0
