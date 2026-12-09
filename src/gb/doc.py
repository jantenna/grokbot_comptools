"""Document digest command: PDF (pypdf), HTML (trafilatura), and plain text."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from gb.digest import DigestResult, format_human, select_sections, truncation_note, write_digest

PDF_SUFFIXES = {".pdf"}
HTML_SUFFIXES = {".html", ".htm", ".xhtml"}
# Office files are not read here (the converter stack cost a large install and
# measured no saving). Convert to PDF first, or use gb table for spreadsheets.
OFFICE_SUFFIXES = {".docx", ".doc", ".pptx", ".ppt", ".odt", ".odp", ".rtf", ".epub", ".msg"}
TABLE_SUFFIXES = {".xlsx", ".xls", ".xlsm", ".ods"}

OCR_HINT = (
    "PDF has no extractable text layer (likely scanned/image-only). "
    "Do not paste pages into chat for OCR-via-vision unless necessary. "
    "On the computer, prefer: `ocrmypdf input.pdf output.pdf` then `gb doc output.pdf`, "
    "or install Docling OCR extras. Re-run with --allow-empty only to record the failure."
)


class DocError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


def parse_pages(spec: str | None, page_count: int) -> list[int]:
    if not spec:
        return list(range(1, page_count + 1))
    selected: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
            if start > end:
                start, end = end, start
            for p in range(start, end + 1):
                if 1 <= p <= page_count:
                    selected.add(p)
        else:
            p = int(part)
            if 1 <= p <= page_count:
                selected.add(p)
    return sorted(selected)


def _truncate(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[: max_chars - 1] + "…", True


def digest_pdf(
    path: Path,
    *,
    pages_spec: str | None,
    query: str | None,
    max_chars: int,
    allow_empty: bool,
) -> tuple[str, list[int], list[str], list[str]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    page_count = len(reader.pages)
    pages = parse_pages(pages_spec, page_count)
    q = query.lower() if query else None
    chunks: list[str] = []
    used_pages: list[int] = []
    citations: list[str] = []
    total_chars = 0
    matched_pages: list[int] = []
    matched_chars = 0
    omitted_from: int | None = None

    def page_text(index: int) -> str:
        extracted = reader.pages[index].extract_text() or ""
        return extracted.strip()

    for pno in pages:
        text = page_text(pno - 1)
        if q and q not in text.lower():
            continue
        if not text:
            continue
        block = f"## Page {pno}\n\n{text}\n"
        matched_pages.append(pno)
        matched_chars += len(block)
        if omitted_from is not None:
            continue  # capped: keep counting what was cut, collect nothing more
        used_pages.append(pno)
        citations.append(f"p.{pno}")
        if total_chars + len(block) > max_chars:
            remain = max_chars - total_chars
            if remain > 64:
                chunks.append(block[: remain - 1] + "…\n")
                total_chars = max_chars
            else:
                used_pages.pop()
                citations.pop()
            omitted_from = pno
            continue
        chunks.append(block)
        total_chars += len(block)

    body = "\n".join(chunks).strip()
    notes: list[str] = []
    if omitted_from is not None and body:
        rest = [p for p in matched_pages if p not in used_pages]
        shown = ", ".join(str(p) for p in used_pages) or "none"
        detail = (
            f"Pages shown: {shown}; not included: "
            f"{', '.join(str(p) for p in rest[:12])}{'…' if len(rest) > 12 else ''}."
        )
        notes.append(truncation_note(len(body), matched_chars, detail=detail))
    if not body:
        sample = "".join(page_text(i) for i in range(min(3, page_count)))
        if not sample.strip():
            if not allow_empty:
                raise DocError(OCR_HINT, code=2)
            notes.append(OCR_HINT)
            body = "_No extractable text._\n"
        elif q:
            raise DocError(
                f"query {query!r} matched no selected pages ({len(pages)} pages checked)."
            )
        else:
            raise DocError("no text extracted from selected pages.")
    return body, used_pages, citations, notes


def _read_text_file(path: Path) -> tuple[str, str]:
    """Return (text, engine) for HTML or plain text; refuse Office and binary files."""
    suffix = path.suffix.lower()
    if suffix in OFFICE_SUFFIXES:
        raise DocError(
            f"gb doc does not read {suffix} files. Convert first: "
            f"soffice --headless --convert-to pdf {path.name}, then gb doc on the PDF."
        )
    if suffix in TABLE_SUFFIXES:
        raise DocError(f"{suffix} is a spreadsheet: use gb table (with --where, --contains or --stats).")
    raw = path.read_bytes()
    if b"\x00" in raw[:8192]:
        raise DocError(f"{path.name} looks binary; gb doc reads PDF, HTML and text files.")
    text = raw.decode("utf-8", errors="replace")
    if suffix in HTML_SUFFIXES:
        from gb.fetch import html_main_text

        return html_main_text(text).strip(), "trafilatura"
    return text.strip(), "text"


def digest_text(
    path: Path, *, max_chars: int, query: str | None
) -> tuple[str, list[str], list[str], str]:
    notes: list[str] = []
    citations: list[str] = []
    text, engine = _read_text_file(path)
    if not text:
        raise DocError(f"empty output for {path}")

    if query:
        text, citations, sel_notes = select_sections(text, query)
        notes.extend(sel_notes)
        if not text:
            raise DocError(f"query {query!r} matched no sections.")
    else:
        for line in text.splitlines():
            if line.startswith("#"):
                citations.append(line.lstrip("# ").strip()[:80])
                if len(citations) >= 12:
                    break
        if not citations:
            citations.append("doc:full")

    total = len(text)
    text, truncated = _truncate(text, max_chars)
    if truncated:
        notes.append(truncation_note(len(text), total))
    return text, citations, notes, engine


def cmd_doc(args: object) -> int:
    path = Path(getattr(args, "path")).expanduser().resolve()
    if not path.is_file():
        print(f"gb doc: file not found: {path}", file=sys.stderr)
        return 1

    pages_spec = getattr(args, "pages", None)
    query = getattr(args, "query", None)
    max_chars = int(getattr(args, "max_chars", 12_000))
    preview_chars = int(getattr(args, "preview_chars", 600))
    out_dir = getattr(args, "out_dir", None)
    as_json = bool(getattr(args, "json", False))
    stdout_full = bool(getattr(args, "stdout_full", False))
    allow_empty = bool(getattr(args, "allow_empty", False))

    suffix = path.suffix.lower()
    bytes_in = path.stat().st_size
    pages: list[int] = []
    notes: list[str] = []
    citations: list[str] = []
    body = ""
    engine = ""

    try:
        if suffix in PDF_SUFFIXES:
            body, pages, citations, notes = digest_pdf(
                path,
                pages_spec=pages_spec,
                query=query,
                max_chars=max_chars,
                allow_empty=allow_empty,
            )
            engine = "pypdf"
        else:
            if pages_spec:
                print("gb doc: --pages is only supported for PDFs; ignoring.", file=sys.stderr)
            body, citations, notes, engine = digest_text(path, max_chars=max_chars, query=query)
    except DocError as exc:
        print(f"gb doc: {exc}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001
        print(f"gb doc: conversion failed: {exc}", file=sys.stderr)
        return 1

    result: DigestResult = write_digest(
        source=path,
        body=body,
        engine=engine,
        pages=pages,
        citations=citations,
        bytes_in=bytes_in,
        out_dir=Path(out_dir) if out_dir else None,
        query=query,
        notes=notes,
        preview_chars=preview_chars,
    )

    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_human(result))
    if stdout_full:
        print("\n--- full digest body ---\n")
        print(body)
    return 0
