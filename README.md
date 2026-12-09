# grokbot_comptools

Small CLI helpers for **Grok Bot** Linux computers (agent boxes). `gb` keeps large inputs out of model context: digests go to disk, and the model sees a path, a short preview, and citations.

**License:** Apache-2.0 (see [LICENSE](LICENSE)). Package name: `grokbot-comptools`. Upstream credits: [docs/UPSTREAM.md](docs/UPSTREAM.md).

**Setting up a bot team?** See the [Grok Bot setup guide](docs/SETUP-GUIDE.md): a copy-paste prompt that interviews you first, then proposes a conductor bot, one bot per company or project, and shared utility bots.

## Why

On an agent box, pasting a whole PDF, spreadsheet, or web page into chat burns tokens and time. `gb` filters first (`--query`, `--where`, `--contains`, `--stats`) and writes a short digest. Measured on the 20-page synthetic brief in `tests/fixtures/sample_ops_brief.pdf`: full text is 64,385 chars; `gb doc --query cold-chain --max-chars 2000` is about 2,000 chars plus a short preview (~97% fewer).

## Install (one command on a Grok Bot computer)

Needs Python 3.11+ (bootstrap installs the distro `python3-venv` seed when missing).

```bash
cd /workspace
git clone https://github.com/jantenna/grokbot_comptools.git   # or git pull
cd grokbot_comptools
./scripts/bootstrap.sh
export PATH="$HOME/.local/bin:$PATH"
gb --version
gb bootstrap --check
```

Cloud Agent / environment image: `bash .cursor/install.sh` (same bootstrap).

After **Update / Recover Agent Computer**, invoke `gb` (or `gb bootstrap`) — it auto-heals if runtime imports fail. If `.venv` is gone so the shim cannot start, re-run `./scripts/bootstrap.sh`.

## Commands

| Command | One-line example |
|---------|------------------|
| `gb doc` | `gb doc report.pdf --query "deadline" --pages 1-10` |
| `gb table` | `gb table data.csv --contains "error" --columns "id,status"` |
| `gb fetch` / `gb web` | `gb fetch "https://example.com/page" --query "schedule" --strict` |
| `gb bootstrap` | `gb bootstrap --check` |
| `gb geocode` | `gb geocode "123 Main St, Springfield IL"` |
| `gb map` | `gb map --sqlite points.sqlite --legend-csv legend.csv --png map.png --pdf map.pdf` |

Small files: read them directly. Prefer the filtered form on large inputs.

```bash
# PDF / HTML / log → digest under /workspace/digests (or ./digests)
gb doc report.pdf --query "cold-chain" --pages 1-10
gb doc export.html --query "deadline"
gb doc service.log --query "timeout"

# Word / PowerPoint: convert to PDF first, then digest
soffice --headless --convert-to pdf notes.docx && gb doc notes.pdf --query "deadline"

# CSV / Excel — schema + filters + stats (not the whole workbook)
gb table data.csv --contains "error" --columns "id,status,message"
gb table data.csv --stats
gb table book.xlsx --list-sheets
gb table book.xlsx --sheet Inventory --where "Qty > 5"

# Public URL → digest (HTML via firecrawl-local when installed, else trafilatura; PDF via gb doc / pypdf)
gb fetch "https://example.com/page" --query "schedule" --strict
gb web "https://example.com/a.pdf" --query "schedule" --max-chars 8000

# Machine-readable summary on stdout
gb doc report.pdf --json
gb table data.csv --json

# Address → coordinates (Nominatim/OSM; no API key). Exit 2 on city/admin centroids.
gb geocode "123 Main St, Springfield IL"

# Printable CONUS points map (PNG + letter PDF)
gb map --sqlite points.sqlite --legend-csv legend.csv --png map.png --pdf map.pdf
gb map --sqlite points.sqlite --legend-csv legend.csv --png map.png --pdf map.pdf \
  --tagged-states IL,CO,TX --tagged-fill '#E8E8E8' \
  --inset chicago:Chicago:-88.60,-87.15,41.40,43.50
```

Stdout returns **digest path + preview + citations**, not the whole file.

Image-only / scanned PDFs: `gb doc` exits **code 2** with an OCR hint (`ocrmypdf` then re-run).

### Optional: firecrawl-local first

[Firecrawl Local](https://docs.firecrawl.dev/quickstarts/firecrawl-local) (`firecrawl-local`, Apache-2.0) is an optional system binary. When it is on `PATH`, `gb fetch` tries it **first** (`scrape <url> --markdown`, `FIRECRAWL_CLOUD=off`, browser `auto`), lightly cleans the markdown (drop images, unwrap links, drop link-only nav runs), then falls back to trafilatura if firecrawl is missing, fails, times out, or returns empty/thin output. Install if wanted: `cargo install firecrawl-local --version 0.1.1`. Do **not** pass `--public-only`. Disable firecrawl with `--no-fallback` or `GB_FETCH_FALLBACK=off`. Details: [docs/UPSTREAM.md](docs/UPSTREAM.md).

### Silent loss is a defect

`gb fetch` / `gb doc` / `gb table` report cuts and thin pages. `--strict` turns thin into exit **4** and truncation into exit **5**. Login walls exit **3**.

## Skills

Repo skills under `skills/` tell an agent when to use these tools:

- `skills/file-and-context-rails` — prefer `gb doc` / `gb table` / `gb fetch` or a capped `rg` over dumping large files into context
- `skills/shopping-site-access` — use a real browser for retail price checks (curl is often blocked)

## Public scope

General Grok Bot efficiency tooling. No private client names, people, special projects, or project data. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Secrets & shared computer

All Bots on an account share `/workspace`. **Never** store API keys there. Details: [docs/SECRETS.md](docs/SECRETS.md).

## Dev

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest          # or: make test
```

Agent notes: [AGENTS.md](AGENTS.md). Maintenance: [docs/MAINTENANCE.md](docs/MAINTENANCE.md).

## License

Apache-2.0 — see [LICENSE](LICENSE). Third-party libraries: [docs/UPSTREAM.md](docs/UPSTREAM.md). PyMuPDF (AGPL) is **not** a dependency.
