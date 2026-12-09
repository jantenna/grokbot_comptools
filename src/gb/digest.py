"""Digest writers — keep large text out of model context."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def default_digest_dir() -> Path:
    env = os.environ.get("GB_DIGEST_DIR")
    if env:
        return Path(env)
    workspace = Path("/workspace")
    if workspace.is_dir() and os.access(workspace, os.W_OK):
        return workspace / "digests"
    return Path.cwd() / "digests"


def slugify(name: str) -> str:
    base = Path(name).stem.lower()
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return base or "doc"


TRUNCATION_PREFIX = "truncated:"
_TRUNC_RE = re.compile(r"^truncated: kept (\d+) of (\d+) chars")
BIG_BLOCK_CHARS = 3000
QUERY_CONTEXT_LINES = 1


def truncation_note(kept: int, total: int, *, detail: str = "") -> str:
    """One standard sentence for every cap, so the cut is never silent."""
    cut = max(0, total - kept)
    pct = round(100 * cut / total) if total else 0
    extra = f" {detail}" if detail else ""
    return (
        f"{TRUNCATION_PREFIX} kept {kept} of {total} chars ({cut} cut, {pct}%).{extra} "
        f"Use --query <term> to select sections, or --max-chars {max(total, kept)} to keep it all."
    )


def parse_truncation(notes: list[str]) -> tuple[int, int] | None:
    for n in notes:
        m = _TRUNC_RE.match(n)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None


def select_sections(text: str, query: str) -> tuple[str, list[str], list[str]]:
    """Keep blocks matching `query` (case-insensitive). Returns (text, citations, notes).

    Blocks are blank-line separated. A multi-word query that never matches as a
    phrase falls back to blocks containing every word. A very large block with
    no blank lines (a log, a minified dump) is cut down to the matching lines
    plus one line of context instead of being returned whole. Empty text means
    nothing matched.
    """
    q = query.lower()
    words = q.split()
    blocks = re.split(r"\n{2,}", text)
    notes: list[str] = []

    def phrase(block: str) -> bool:
        return q in block.lower()

    def all_words(block: str) -> bool:
        low = block.lower()
        return all(w in low for w in words)

    hit = phrase
    if not any(phrase(b) for b in blocks) and len(words) > 1 and any(all_words(b) for b in blocks):
        hit = all_words
        notes.append(f"query {query!r}: no exact phrase; matched blocks containing all words")
    kept: list[str] = []
    citations: list[str] = []
    for i, block in enumerate(blocks):
        if not hit(block):
            continue
        citations.append(f"section:{i + 1}")
        lines = block.split("\n")
        if len(block) > BIG_BLOCK_CHARS and len(lines) > 3:
            idx = [j for j, ln in enumerate(lines) if hit(ln)]
            keep: set[int] = set()
            for j in idx:
                keep.update(range(max(0, j - QUERY_CONTEXT_LINES), min(len(lines), j + QUERY_CONTEXT_LINES + 1)))
            if idx:
                out: list[str] = []
                prev = -2
                for j in sorted(keep):
                    if j != prev + 1 and out:
                        out.append("…")
                    out.append(lines[j])
                    prev = j
                kept.append("\n".join(out))
                notes.append(
                    f"section:{i + 1} is {len(block)} chars; "
                    f"kept {len(idx)} matching line(s) plus {QUERY_CONTEXT_LINES} line of context"
                )
                continue
        kept.append(block)
    return "\n\n".join(kept), citations, notes


@dataclass
class DigestResult:
    source: str
    digest_path: str
    bytes_in: int
    bytes_out: int
    chars_out: int
    pages: list[int] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    preview: str = ""
    query: str | None = None
    engine: str = ""
    notes: list[str] = field(default_factory=list)
    savings_ratio: float = 0.0
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False
    chars_total: int | None = None  # body size before any cap (None: not capped)
    chars_cut: int = 0
    extraction: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def write_digest(
    *,
    source: Path,
    body: str,
    engine: str,
    pages: list[int],
    citations: list[str],
    bytes_in: int,
    out_dir: Path | None,
    query: str | None,
    notes: list[str] | None = None,
    preview_chars: int = 600,
    meta_extra: dict[str, Any] | None = None,
    source_label: str | None = None,
    hash_bytes: bytes | None = None,
    warnings: list[str] | None = None,
    extraction: dict[str, Any] | None = None,
) -> DigestResult:
    out = Path(out_dir) if out_dir else default_digest_dir()
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw = hash_bytes if hash_bytes is not None else source.read_bytes()
    short = hashlib.sha256(raw).hexdigest()[:10]
    display_name = source_label or source.name
    name = f"{slugify(display_name)}-{stamp}-{short}.md"
    path = out / name
    display_source = source_label or str(source)

    header_lines = [
        f"# Digest: {display_name}",
        "",
        f"- source: `{display_source}`",
        f"- engine: `{engine}`",
        f"- created_utc: `{stamp}`",
        f"- bytes_in: `{bytes_in}`",
        f"- chars_out: `{len(body)}`",
    ]
    if query:
        header_lines.append(f"- query: `{query}`")
    if pages:
        header_lines.append(f"- pages: `{pages}`")
    if citations:
        header_lines.append("- citations:")
        for c in citations:
            header_lines.append(f"  - {c}")
    plain_notes = [n for n in (notes or []) if not n.startswith(TRUNCATION_PREFIX)]
    if plain_notes:
        header_lines.append("- notes:")
        for n in plain_notes:
            header_lines.append(f"  - {n}")
    trunc = parse_truncation(list(notes or []))
    all_warnings = list(warnings or [])
    for n in notes or []:
        if n.startswith(TRUNCATION_PREFIX) and n not in all_warnings:
            all_warnings.append(n)
    if all_warnings:
        header_lines.append("- warnings:")
        for w in all_warnings:
            header_lines.append(f"  - {w}")
    header_lines.extend(["", "---", "", body.strip(), ""])
    text = "\n".join(header_lines)
    path.write_text(text, encoding="utf-8")

    preview = body.strip().replace("\n", " ")
    if len(preview) > preview_chars:
        preview = preview[: preview_chars - 1] + "…"

    savings = 0.0 if bytes_in <= 0 else max(0.0, 1.0 - (len(text.encode("utf-8")) / float(bytes_in)))
    result = DigestResult(
        source=display_source,
        digest_path=str(path),
        bytes_in=bytes_in,
        bytes_out=len(text.encode("utf-8")),
        chars_out=len(body),
        pages=pages,
        citations=citations,
        preview=preview,
        query=query,
        engine=engine,
        notes=list(notes or []),
        savings_ratio=round(savings, 4),
        warnings=all_warnings,
        truncated=trunc is not None,
        chars_total=trunc[1] if trunc else None,
        chars_cut=(trunc[1] - trunc[0]) if trunc else 0,
        extraction=dict(extraction or {}),
    )
    sidecar = path.with_suffix(".json")
    payload = result.to_dict()
    if meta_extra:
        payload["extra"] = meta_extra
    sidecar.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return result


def format_human(result: DigestResult) -> str:
    lines = [
        f"digest: {result.digest_path}",
        f"engine: {result.engine}",
        (
            f"bytes_in: {result.bytes_in}  bytes_out: {result.bytes_out}  "
            f"savings_ratio: {result.savings_ratio:.2%}"
        ),
    ]
    if result.citations:
        lines.append("citations: " + "; ".join(result.citations[:12]))
        if len(result.citations) > 12:
            lines.append(f"  … +{len(result.citations) - 12} more")
    for w in result.warnings:
        lines.append(f"warning: {w}")
    lines.append("preview:")
    lines.append(result.preview)
    lines.append("")
    lines.append("Full text is the digest file. This stdout is the path, citations, and preview.")
    return "\n".join(lines)
