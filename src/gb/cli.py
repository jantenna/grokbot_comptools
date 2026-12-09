"""CLI entrypoint for grokbot-comptools (`gb`)."""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from collections.abc import Callable
from typing import Sequence

from gb import __version__
from gb.bootstrap import cmd_bootstrap, ensure_runtime_or_heal

# These commands pull pandas, matplotlib, trafilatura, and the rest.
# --version and --help stay on the light path.
_HEAVY_COMMANDS = frozenset({
    "doc", "table", "geocode", "fetch", "web", "map",
})


def _defer(module: str, func: str) -> Callable[..., int]:
    """Load a command module on first call.

    The import is inside the wrapper so `gb --version` and `gb --help` do not
    import the digest stack. A top-level import would make every invocation
    pay for pandas and friends.
    """

    def run(args: object) -> int:
        mod = importlib.import_module(module)
        return int(getattr(mod, func)(args))

    return run


def _new_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gb",
        description=(
            "Efficient helpers for the Grok Bot Linux computer. "
            "Use doc, table and fetch in their filtered form (--query, --where, "
            "--contains, --stats) on big inputs; read small files directly."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _add_bootstrap_subparser(sub: argparse._SubParsersAction) -> None:
    boot = sub.add_parser("bootstrap", help="Install/repair the local venv and PATH shim")
    boot.add_argument(
        "--prefix",
        default=None,
        help="Install prefix (default: repo .venv under this checkout)",
    )
    boot.add_argument(
        "--force",
        action="store_true",
        help="Recreate the venv even if it already exists",
    )
    boot.add_argument(
        "--check",
        action="store_true",
        help=(
            "Do not install; check the venv, dependency pins, installed version and the "
            "PATH shim. Prints OK/WARN/FAIL with a fix hint; exit 1 on any FAIL"
        ),
    )
    boot.set_defaults(func=cmd_bootstrap)


def _bootstrap_parser() -> argparse.ArgumentParser:
    """Bootstrap-only parser — no third-party command modules."""
    parser = _new_parser()
    sub = parser.add_subparsers(dest="command", required=True)
    _add_bootstrap_subparser(sub)
    return parser


def build_parser() -> argparse.ArgumentParser:
    """Build the full parser without importing command modules.

    Heavy modules load when their subcommand runs (`_defer`). Heal still runs
    first for those commands, so a broken site-packages is repaired before the
    import.
    """
    parser = _new_parser()
    sub = parser.add_subparsers(dest="command", required=True)
    _add_bootstrap_subparser(sub)

    doc = sub.add_parser(
        "doc",
        help="Digest a document under digests/; print path + preview + citations",
    )
    doc.add_argument(
        "path",
        help="Path to a PDF, HTML, or text/log file (convert Word/PowerPoint to PDF with soffice first)",
    )
    doc.add_argument(
        "--pages",
        default=None,
        help="PDF page range, e.g. 1-3,5 (1-based, inclusive)",
    )
    doc.add_argument(
        "--query",
        default=None,
        help="Only keep pages/sections matching this query (case-insensitive)",
    )
    doc.add_argument(
        "--max-chars",
        dest="max_chars",
        type=int,
        default=12_000,
        help="Max characters written to the digest body (default: 12000)",
    )
    doc.add_argument(
        "--preview-chars",
        dest="preview_chars",
        type=int,
        default=600,
        help="Preview length printed to stdout (default: 600)",
    )
    doc.add_argument(
        "--out-dir",
        dest="out_dir",
        default=None,
        help="Digest directory (default: $GB_DIGEST_DIR or /workspace/digests or ./digests)",
    )
    doc.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary on stdout",
    )
    doc.add_argument(
        "--stdout-full",
        dest="stdout_full",
        action="store_true",
        help="Also print the full digest body (default stdout is digest path + preview)",
    )
    doc.add_argument(
        "--allow-empty",
        dest="allow_empty",
        action="store_true",
        help="Do not fail when a PDF has no extractable text layer",
    )
    doc.set_defaults(func=_defer("gb.doc", "cmd_doc"))

    table = sub.add_parser(
        "table",
        help="Digest CSV/Excel: schema + head/sample/filters (not the whole workbook)",
    )
    table.add_argument("path", help="Path to .csv / .tsv / .xlsx / .xls")
    table.add_argument(
        "--sheet",
        default=None,
        help="Excel sheet name (default: first sheet)",
    )
    table.add_argument(
        "--list-sheets",
        dest="list_sheets",
        action="store_true",
        help="List Excel sheet names and exit via digest",
    )
    table.add_argument(
        "--head",
        type=int,
        default=20,
        help="Rows to include in the head table (default: 20; 0 to skip)",
    )
    table.add_argument(
        "--sample",
        type=int,
        default=0,
        help="Random sample of N rows instead of head (seed=0)",
    )
    table.add_argument(
        "--columns",
        default=None,
        help="Comma-separated column subset",
    )
    table.add_argument(
        "--contains",
        default=None,
        help="Keep rows where any cell contains this substring (case-insensitive)",
    )
    table.add_argument(
        "--where",
        default=None,
        help="pandas query expression, e.g. \"Amount > 10 and Region == 'EU'\"",
    )
    table.add_argument(
        "--no-schema",
        dest="no_schema",
        action="store_true",
        help="Omit the schema section",
    )
    table.add_argument(
        "--stats",
        action="store_true",
        help="Add per-column min/median/max/sum and top values (answers 'max/total/most common' cheaply)",
    )
    table.add_argument(
        "--max-cols",
        dest="max_cols",
        type=int,
        default=20,
        help="Max columns in markdown tables (default: 20)",
    )
    table.add_argument(
        "--max-read-rows",
        dest="max_read_rows",
        type=int,
        default=None,
        help="Stop reading the file after N rows (protects huge CSVs)",
    )
    table.add_argument(
        "--max-chars",
        dest="max_chars",
        type=int,
        default=12_000,
        help="Max characters written to the digest body (default: 12000)",
    )
    table.add_argument(
        "--preview-chars",
        dest="preview_chars",
        type=int,
        default=600,
        help="Preview length printed to stdout (default: 600)",
    )
    table.add_argument(
        "--out-dir",
        dest="out_dir",
        default=None,
        help="Digest directory (default: $GB_DIGEST_DIR or /workspace/digests or ./digests)",
    )
    table.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary on stdout",
    )
    table.add_argument(
        "--stdout-full",
        dest="stdout_full",
        action="store_true",
        help="Also print the full digest body (default stdout is digest path + preview)",
    )
    table.set_defaults(func=_defer("gb.table", "cmd_table"))

    geocode = sub.add_parser(
        "geocode",
        help="Public Nominatim/OSM geocode; fail closed on city/admin centroids (no API keys)",
    )
    geocode.add_argument(
        "address",
        nargs="*",
        help="Address or intersection (omit to read stdin)",
    )
    geocode.add_argument(
        "--user-agent",
        dest="user_agent",
        default=None,
        help="Nominatim User-Agent (default: grokbot-comptools/gb-geocode)",
    )
    geocode.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="Nominatim timeout in seconds (default: 10)",
    )
    geocode.set_defaults(func=_defer("gb.geocode", "cmd_geocode"))

    fetch = sub.add_parser(
        "fetch",
        aliases=["web"],
        help="Fetch a public URL to a digest under digests/ (HTML via trafilatura; PDF via gb doc / pypdf)",
        description=(
            "Fetch a public http(s) URL and write a short digest under digests/. "
            "HTML main text uses trafilatura. A URL path ending in .pdf or "
            "Content-Type application/pdf is downloaded and run through the "
            "existing gb doc / pypdf pipeline. There is no separate PDF-URL "
            "command — pass the PDF URL to fetch (or the web alias). "
            "A JavaScript page warns: looks like a JavaScript page; data not in HTML; "
            "use a browser. When firecrawl-local is installed, gb tries it first "
            "(local scrape only), then falls back to trafilatura if firecrawl is "
            "missing, fails, times out, or returns empty/thin output. Disable "
            "firecrawl with --no-fallback or GB_FETCH_FALLBACK=off. A thin or "
            "blocked page and any --max-chars cut are also reported as warnings on "
            "stderr, in the stdout digest, and in --json (warnings, truncated, "
            "chars_cut, extraction)."
        ),
    )
    fetch.add_argument("url", help="Public http(s) URL (HTML or PDF)")
    fetch.add_argument(
        "--query",
        default=None,
        help="Only keep pages/sections matching this query (case-insensitive)",
    )
    fetch.add_argument(
        "--max-chars",
        dest="max_chars",
        type=int,
        default=12_000,
        help="Max characters written to the digest body (default: 12000)",
    )
    fetch.add_argument(
        "--preview-chars",
        dest="preview_chars",
        type=int,
        default=600,
        help="Preview length printed to stdout (default: 600)",
    )
    fetch.add_argument(
        "--out-dir",
        dest="out_dir",
        default=None,
        help="Digest directory (default: $GB_DIGEST_DIR or /workspace/digests or ./digests)",
    )
    fetch.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary on stdout",
    )
    fetch.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Exit 4 when the page looks like JavaScript or the extracted text is tiny "
            "next to the HTML, and 5 when --max-chars cut the digest; the digest is still written"
        ),
    )
    fetch.add_argument(
        "--no-fallback",
        dest="no_fallback",
        action="store_true",
        help=(
            "Skip firecrawl-local and use trafilatura only "
            "(same as GB_FETCH_FALLBACK=off)"
        ),
    )
    fetch.set_defaults(func=_defer("gb.fetch", "cmd_fetch"))

    mapper = sub.add_parser(
        "map",
        help="Print-quality CONUS points map (caller-supplied insets for dense metros)",
    )
    mapper.add_argument("--sqlite", required=True, help="SQLite with named points and real US lat/lon")
    mapper.add_argument("--legend-csv", required=True, dest="legend_csv", help="Legend CSV with integer column n")
    mapper.add_argument("--png", required=True, help="Output PNG path (>=3300px wide)")
    mapper.add_argument("--pdf", required=True, help="Output PDF path (map + numbered legend table)")
    mapper.add_argument(
        "--as-of",
        dest="as_of",
        default=None,
        help="As-of date on the figure and PDF (default: today)",
    )
    mapper.add_argument(
        "--tagged-states",
        dest="tagged_states",
        default=None,
        help=(
            "Comma-separated USPS abbreviations to number and fill "
            "(e.g. OH,IL,IN). If omitted, number every legend integer that "
            "joins a sqlite row with valid US lon/lat; no special state fill."
        ),
    )
    mapper.add_argument(
        "--tagged-fill",
        dest="tagged_fill",
        default=None,
        metavar="COLOR",
        help=(
            "Fill color for --tagged-states (default: pale green #C5D5B4). The legend "
            "names the color from this value, and the render fails if the legend's "
            "color word does not match the drawn fill. Example: --tagged-fill '#E8E8E8'."
        ),
    )
    mapper.add_argument(
        "--inset",
        dest="insets",
        action="append",
        default=None,
        metavar="KEY:TITLE:lon0,lon1,lat0,lat1",
        help=(
            "Metro inset (repeatable, max 3). Example: "
            "chicago:Chicago:-88.60,-87.15,41.40,43.50. "
            "If omitted, no insets (badges stay on the national map)."
        ),
    )
    mapper.set_defaults(func=_defer("gb.mapcmd", "cmd_map"))

    shop = sub.add_parser(
        "shop",
        help="Free price comparison: Bing Shopping + Slickdeals (firecrawl-local), UPCitemdb; optional eBay/Best Buy keys",
        description=(
            "Free-only price comparison. Amazon itself is never fetched: Amazon prices "
            "come from Bing Shopping and Slickdeals pages read with the optional "
            "firecrawl-local binary. A site that returns a challenge, captcha or 403 is "
            "marked blocked and skipped (no evasion). UPCitemdb (no key) answers "
            "UPC/EAN/ISBN-13 barcodes. eBay Browse and Best Buy are used only when "
            "EBAY_CLIENT_ID + EBAY_CLIENT_SECRET or BESTBUY_API_KEY are set. "
            "One line per offer: price, seller, condition, title, as-of, provider."
        ),
    )
    shop_sub = shop.add_subparsers(dest="shop_cmd", required=True)

    def _shop_query_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("query", nargs="+", help="Product name, or a UPC/EAN/ISBN-13 barcode")
        sp.add_argument(
            "--sites",
            default=None,
            help="Comma list of providers: bing,slickdeals,upcitemdb,ebay,bestbuy (default: all enabled)",
        )
        sp.add_argument(
            "--amazon",
            action="store_true",
            help="Only offers sold by Amazon (as listed on third-party comparison pages)",
        )
        sp.add_argument("--max-price", dest="max_price", type=float, default=None, help="Drop offers above this price")
        sp.add_argument("--limit", type=int, default=12, help="Max offers printed (default: 12; 0 = all)")
        sp.add_argument("--stale", action="store_true", help="Include old/expired deals and stale barcode offers")
        sp.add_argument("--no-cache", dest="no_cache", action="store_true", help="Do not use the 30-minute result cache")
        sp.add_argument("--json", action="store_true", help="Emit JSON (offers + per-provider status)")
        sp.set_defaults(func=_defer("gb.shop", "cmd_shop"))

    _shop_query_args(shop_sub.add_parser("search", help="Search offers across enabled providers"))
    _shop_query_args(shop_sub.add_parser("price", help="Same as search; give a product name or barcode"))
    shop_sub.add_parser("providers", help="Show which providers are enabled and how to enable the rest").set_defaults(
        func=_defer("gb.shop", "cmd_shop")
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    try:
        os.getcwd()
    except FileNotFoundError:  # cwd was deleted; some deps call getcwd() on import
        os.chdir(os.path.expanduser("~"))
    if argv_list and argv_list[0] == "bootstrap":  # must work with broken deps
        parser = _bootstrap_parser()
        args = parser.parse_args(argv_list)
        return int(args.func(args))

    command = next((arg for arg in argv_list if arg and not arg.startswith("-")), "")
    if command in _HEAVY_COMMANDS:
        heal_code = ensure_runtime_or_heal()
        if heal_code != 0:
            return heal_code

    parser = build_parser()
    args = parser.parse_args(argv_list)
    return int(args.func(args))
