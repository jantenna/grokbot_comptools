# Changelog

## 0.13.0

- New `gb shop` (`search`, `price`, `providers`): free-only price comparison, one compact line per offer (price, seller, condition, title, as-of, provider), plus a per-provider status line. `--json` available.
- Amazon prices come from third-party comparison pages (Bing Shopping, Slickdeals) read with the optional `firecrawl-local` binary. amazon.com is never fetched and no Amazon API is used.
- A site that returns a bot check, captcha or 403 is marked blocked, remembered for 6 hours and skipped. No stealth headers, proxies or challenge solvers.
- UPCitemdb trial (no key) answers UPC/EAN/ISBN-13 barcodes. eBay Browse and Best Buy are optional and enabled only by `EBAY_CLIENT_ID` + `EBAY_CLIENT_SECRET` / `BESTBUY_API_KEY` from the environment; tokens are not written to disk.
- Old/expired deals and stale barcode offers are hidden unless `--stale`. Results cached 30 minutes. Exit 3 when no provider can answer.
- `skills/shopping-site-access`: try `gb shop` first, then the real browser.

## 0.12.0

Public-ready minimal stack for Grok Bot / agent-box work.

- Commands: `gb doc`, `gb table`, `gb fetch` / `gb web`, `gb bootstrap`, `gb geocode`, `gb map`.
- `gb fetch`: when `firecrawl-local` is installed, use it first (light post-clean), then fall back to trafilatura if missing/fails/empty/thin. Opt out with `--no-fallback` / `GB_FETCH_FALLBACK=off`.
- Removed `gb extract` (trade-role span scanning).
- Docs and skills are generic: install via `scripts/bootstrap.sh`, file-and-context rails skill, scrubbed shopping-site-access skill (Amazon → CamelCamelCamel).
- Docs: added [docs/SETUP-GUIDE.md](docs/SETUP-GUIDE.md), a generalized setup guide for a Grok Bot team (copy-paste interview-first prompt, best practices, this repo's `gb` tools), linked from the README. Docs only; no version bump.
