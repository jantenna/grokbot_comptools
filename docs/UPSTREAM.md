# Upstream libraries

This repo is Apache-2.0. Dependencies are chosen for **permissive** licenses
(Apache / MIT / BSD). Do **not** add copyleft (GPL / AGPL / LGPL) libraries
as package dependencies.

`ocrmypdf` is mentioned in docs as an optional **system** tool for scanned
PDFs. It is GPL-3.0 and is **not** a Python dependency of this project.

`firecrawl-local` is an optional **system** binary for `gb fetch`. When installed
it is tried **first**; trafilatura is the fallback. It is Apache-2.0 (Firecrawl
Local; source in `firecrawl/firecrawl` `apps/local`) and is **not** a Python
dependency. Install separately if wanted
(`cargo install firecrawl-local --version 0.1.1`). Docs:
https://docs.firecrawl.dev/quickstarts/firecrawl-local.

DuckDB is useful for spreadsheet math in the shell. It is **not** bundled;
install separately if you want it (`pip install duckdb`, MIT).

| Library | URL | License | Why we use it |
|---------|-----|---------|---------------|
| [pypdf](https://github.com/py-pdf/pypdf) | https://github.com/py-pdf/pypdf | BSD-3-Clause | PDF text-layer extract for `gb doc` (replaces AGPL PyMuPDF) |
| [pandas](https://github.com/pandas-dev/pandas) | https://github.com/pandas-dev/pandas | BSD-3-Clause | CSV/Excel schema, filters, samples for `gb table` |
| [openpyxl](https://foss.heptapod.net/openpyxl/openpyxl) | https://foss.heptapod.net/openpyxl/openpyxl | MIT | `.xlsx` / `.xlsm` read/write |
| [xlrd](https://github.com/python-excel/xlrd) | https://github.com/python-excel/xlrd | BSD | Legacy `.xls` read |
| [tabulate](https://github.com/astanin/python-tabulate) | https://github.com/astanin/python-tabulate | MIT | `DataFrame.to_markdown()` in table digests |
| [pytest](https://github.com/pytest-dev/pytest) | https://github.com/pytest-dev/pytest | MIT | Test runner (dev extra) |
| [setuptools](https://github.com/pypa/setuptools) | https://github.com/pypa/setuptools | MIT | Build backend |
| [geopy](https://github.com/geopy/geopy) | https://github.com/geopy/geopy | MIT | Nominatim client for `gb geocode` (no API key) |
| [trafilatura](https://github.com/adbar/trafilatura) | https://github.com/adbar/trafilatura | Apache-2.0 | HTML main-text extract for `gb fetch` / `gb web`, and local HTML in `gb doc` |
| [firecrawl-local](https://github.com/firecrawl/firecrawl/tree/main/apps/local) | https://docs.firecrawl.dev/quickstarts/firecrawl-local | Apache-2.0 | Optional system binary; `gb fetch` tries it first when installed, then trafilatura (not a Python dep) |
| [matplotlib](https://github.com/matplotlib/matplotlib) | https://github.com/matplotlib/matplotlib | PSF (BSD-style) | CONUS figure, state fills, inset panels, numbered badges for `gb map` |
| [reportlab](https://github.com/MrBitBucket/reportlab) | https://www.reportlab.com | BSD-3-Clause | Letter PDF packet (map page + numbered legend table) |
| US Census cartographic boundaries | https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html | Public domain (U.S. government work) | CONUS state outlines vendored at `src/gb/data/us_states.geojson` (see `src/gb/data/SOURCE.txt`) |
| [shapely](https://github.com/shapely/shapely) | https://github.com/shapely/shapely | BSD-3-Clause | Optional; **not** a dependency. Overlap QA is display-pixel circles in matplotlib |

`trafilatura` → `courlan` (Apache-2.0) → [`tld`](https://github.com/barseghyanartur/tld)
(0.13.2). `tld` is tri-licensed GPL-2.0 **or** LGPL-2.1 **or** MPL-1.1; this
repo **elects MPL-1.1** (file-level notice on unmodified `tld` files only — not
GPL/LGPL, not AGPL). Direct dependencies stay Apache/MIT/BSD. Do not add
packages whose *only* license is GPL/AGPL/LGPL.

Nominatim (https://nominatim.org / OpenStreetMap) is a **service**, not a
Python dependency. `gb geocode` talks **only** to public
`nominatim.openstreetmap.org` over HTTPS. It identifies itself as
`grokbot-comptools/gb-geocode` (override with `--user-agent` or
`GB_NOMINATIM_USER_AGENT`) and waits **1 request/second**. No API keys.
Do **not** add Google, Mapbox, Here, Bing, or other paid/keyed geocoders.
`GB_GEOCODER` / `GB_GEOCODE_PROVIDER` / `GB_GEOCODE_DOMAIN` may only be
empty or `nominatim`/`osm`; any other value exits nonzero.

`gb fetch` / `gb web` are **public-web only**: cookie-less urllib (no
`HTTPCookieProcessor`, no auth handler, no prompts), then trafilatura for
HTML main text. Login walls (401/403/407, `WWW-Authenticate`, credentials
in the URL, `/login` landing, password/sign-in HTML) exit **3**. There is
**no** `gb pdfurl`: a URL whose path ends in `.pdf` or whose
`Content-Type` is `application/pdf` is downloaded to a temp file and run
through the existing `gb doc` **pypdf** pipeline.

## `gb geocode` allow / deny lists

Classification uses Nominatim raw `addresstype` + OSM `class`/`type` +
bounding-box size. City centroids are never returned (exit 2).

**Deny (fail closed):** addresstype
`city`, `town`, `village`, `municipality`, `county`, `state`, `country`,
`administrative`, plus district/borough/hamlet/locality/neighbourhood/quarter
and `boundary=administrative`. Suburb / city_district without a site-level
class/type is treated as **suburb-as-city**. A bbox with max span ≥ 8 km or
area ≥ 40 km² is metro/city scale.

**Allow (site-level only):** addresstype
`house`, `building`, `industrial`, `commercial`, `retail`, `office`, `shop`,
`road`, `highway`, `man_made`, `warehouse`, `factory`, `craft`;
OSM `building/*`, `place/house`, `landuse` industrial/commercial/retail,
`amenity` **only** campus / data_center / research_institute / university / college,
`highway/*` **with a specific name** (named pad / intersection), plus
shop/office/craft/man_made/industrial. Other amenities (restaurant, school, …)
and unrecognized types fail closed.

## Removed

| Library | License | Why removed |
|---------|---------|-------------|
| PyMuPDF (`pymupdf`) | AGPL-3.0 (or commercial) | Copyleft; incompatible with “keep Apache-2.0, no copyleft” |
| MarkItDown (`markitdown`) | MIT | 0.11.0: Office path cut (large install, no measured saving). Convert with `soffice --headless --convert-to pdf`, then `gb doc` |
| ddgs | MIT | 0.11.0: `gb search` cut; native web search is the default |
| tiktoken | MIT | 0.11.0: only used by the cut bench / grep / waste tools |
