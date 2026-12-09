---
name: file-and-context-rails
description: Prefer gb digests or a capped search over dumping large files into model context. Use on Grok Bot / agent boxes when reading PDFs, HTML, logs, CSV/Excel, or public URLs.
---

# File and context rails

Keep large inputs out of chat. Digests stay on disk; the model should see a path, a short preview, and citations.

## Prefer these first

- Big PDF, HTML, or log: `gb doc path --query "terms"` (add `--pages` for PDFs).
- Big CSV / Excel: `gb table path --where ...` / `--contains ...` / `--stats` / `--columns ...`.
- Public URL (HTML or PDF): `gb fetch "https://example.com/..." --query "terms" --strict` (alias `gb web`).
- Small files: read them directly. Do not pay for a digest on a short note.

## Search without flooding context

- Prefer a capped `rg` (or similar) with a line limit over pasting whole trees into chat.
- Example: `rg -n "deadline" --glob '*.md' -m 40` then open only the hits that matter.
- If a match sits inside a large PDF or HTML file, switch to `gb doc --query` instead of reading the whole file.

## Do not

- Paste multi-page PDFs, full workbooks, or whole web pages into the model context.
- Treat a thin or truncated digest as complete without checking the warnings (`--strict` fails loudly).
- Store secrets under `/workspace`; digests are shared across bots on the account.
