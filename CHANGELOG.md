# Changelog

## 0.12.0

Public-ready minimal stack for Grok Bot / agent-box work.

- Commands: `gb doc`, `gb table`, `gb fetch` / `gb web`, `gb bootstrap`, `gb geocode`, `gb map`.
- `gb fetch`: when `firecrawl-local` is installed, use it first (light post-clean), then fall back to trafilatura if missing/fails/empty/thin. Opt out with `--no-fallback` / `GB_FETCH_FALLBACK=off`.
- Removed `gb extract` (trade-role span scanning).
- Docs and skills are generic: install via `scripts/bootstrap.sh`, file-and-context rails skill, scrubbed shopping-site-access skill (Amazon → CamelCamelCamel).
- Docs: added [docs/SETUP-GUIDE.md](docs/SETUP-GUIDE.md), a generalized setup guide for a Grok Bot team (copy-paste interview-first prompt, best practices, this repo's `gb` tools), linked from the README. Docs only; no version bump.
