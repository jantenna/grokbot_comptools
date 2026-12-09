# Maintenance

## Run the tests

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q            # mocked HTTP; no network, no secrets
make test                      # same
```

CI (`.github/workflows/ci.yml`) runs the same on Python 3.11, 3.12 and 3.13 for every
pull request and every push to `main`.

## Health checks

`gb bootstrap --check` and the offline test suite (`make test` or `pytest`). Nothing runs
on a schedule.

## Rebuild the box venv (no apt, no sudo)

Everything below runs as the normal user:

```bash
cd /workspace/grokbot_comptools
PYTHONPATH=src python3 -m gb bootstrap --force   # recreates .venv, pip install -e ".[dev]", rewrites ~/.local/bin/gb
gb bootstrap --check                             # must end with "gb bootstrap --check: OK"
```

`scripts/bootstrap.sh` does the same and additionally tries `apt-get` for the
`python3-venv` seed; skip it unless `python3 -m venv` itself fails.
After `git pull`, re-run `./scripts/bootstrap.sh` (or the bootstrap above) so
pinned dependencies move with `pyproject.toml`. `gb bootstrap --check` reports a stale install.

## Version bump rule

Bump `version` in `pyproject.toml` **and** `__version__` in `src/gb/__init__.py` together
(a test fails if they differ). Patch for fixes, minor for a new command or flag or any
change to digest format, major (or minor while below 1.0) for a breaking change to
commands, flags or exit codes. Bump in the same PR as the change.

## Dependency pins

`trafilatura` is capped below 2.3 because 2.3.x changes markdown output (it
backslash-escapes `_`, `*`, `[`). `gb fetch` now unescapes that, so the cap can be lifted
once the suite passes on the newer release on a branch.
Check upstream releases for `trafilatura` and `pypdf` (see [UPSTREAM.md](UPSTREAM.md))
before raising any cap.

## What "healthy" means

1. `gb bootstrap --check` prints `OK` (venv exists, deps import, installed versions satisfy
   `pyproject.toml`, installed metadata matches source version, the `~/.local/bin/gb` shim
   points at this checkout's venv).
2. `pytest -q` passes on `main` and CI is green.
3. The version in `pyproject.toml` matches `src/gb/__init__.py`.

## Exit codes worth knowing

`gb fetch --strict`: 4 = the page looks like JavaScript (`looks like a JavaScript page; data not in HTML; use a browser`) or the extracted text is tiny next to the HTML,
5 = output was truncated (use `--query` or a larger `--max-chars`).
`3` = login wall, `2` = OCR needed. Without `--strict` these are warnings on stderr and
fields in `--json` (`warnings`, `truncated`, `chars_cut`, `extraction`).
