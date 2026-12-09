"""Minimal PDF writer (stdlib only) for test fixtures.

Produces a text-layer PDF that pypdf can extract. Used so tests and
scripts do not depend on AGPL PyMuPDF.
"""

from __future__ import annotations

from pathlib import Path


def escape_pdf_literal(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_lines(text: str, width: int = 90) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines() or [""]:
        raw = raw.replace("\t", " ")
        if not raw:
            lines.append("")
            continue
        while raw:
            lines.append(raw[:width])
            raw = raw[width:]
    return lines


def _text_content_stream(text: str, *, font_size: int = 10) -> bytes:
    chunks = ["BT", f"/F1 {font_size} Tf", "50 742 Td"]
    first = True
    y = 742
    leading = font_size + 4
    for line in _wrap_lines(text):
        if y < 48:
            break
        if not first:
            chunks.append(f"0 -{leading} Td")
        first = False
        chunks.append(f"({escape_pdf_literal(line)}) Tj")
        y -= leading
    chunks.append("ET")
    return ("\n".join(chunks) + "\n").encode("latin-1", errors="replace")


def _graphics_content_stream() -> bytes:
    return b"50 50 250 150 re S\n"


def _assemble_pdf(streams: list[bytes]) -> bytes:
    """Build a PDF-1.4 file with one page per content stream."""
    n_pages = len(streams)
    # Object IDs: 1 catalog, 2 pages, 3 font, then per page: page, contents
    font_id = 3
    page_ids = [4 + i * 2 for i in range(n_pages)]
    content_ids = [5 + i * 2 for i in range(n_pages)]

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode("ascii")
        ),
        font_id: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for pid, cid, stream in zip(page_ids, content_ids, streams, strict=True):
        objects[pid] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents "
            + f"{cid} 0 R".encode("ascii")
            + b" /Resources << /Font << /F1 3 0 R >> >> >>"
        )
        objects[cid] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream"
        )

    max_id = max(objects)
    out = bytearray(b"%PDF-1.4\n")
    offsets = {0: 0}
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def write_placed_text_pdf(
    path: Path,
    pages: list[list[tuple[float, float, str]]],
    *,
    font_size: int = 9,
) -> None:
    """Write one page per list of (x, y, text) runs.

    Each run is a single line in the content stream, so a fact can sit in a
    left or right column without being split across operators.
    """
    if not pages:
        raise ValueError("write_placed_text_pdf requires at least one page")
    streams = [_placed_stream(runs, font_size=font_size) for runs in pages]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_assemble_pdf(streams))


def _placed_stream(runs: list[tuple[float, float, str]], *, font_size: int) -> bytes:
    chunks = ["BT", f"/F1 {font_size} Tf"]
    for x, y, text in runs:
        chunks.append(f"1 0 0 1 {x:.1f} {y:.1f} Tm ({escape_pdf_literal(text)}) Tj")
    chunks.append("ET")
    return ("\n".join(chunks) + "\n").encode("latin-1", errors="replace")


def write_text_pdf(path: Path, pages: list[str], *, font_size: int = 10) -> None:
    """Write a multi-page PDF with a Helvetica text layer on each page."""
    if not pages:
        raise ValueError("write_text_pdf requires at least one page")
    streams = [_text_content_stream(text, font_size=font_size) for text in pages]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_assemble_pdf(streams))


def write_graphics_only_pdf(path: Path) -> None:
    """Write a one-page PDF with a stroked rectangle and no text layer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_assemble_pdf([_graphics_content_stream()]))
