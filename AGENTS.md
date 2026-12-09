# Agents working on gb

`gb` keeps large inputs out of model context. Digests, tables, and fetches stay on disk; the model sees a path, a short preview, and citations. Use the filtered form on big inputs (`gb doc --query`, `gb table --where/--contains/--stats`, `gb fetch --query --strict`). Read small files directly.

## Commands

- Tests: `make test` or `pytest` (offline, no network).
- Install check: `gb bootstrap --check`

## Rules

- Smallest diff that fixes the task.
- Keep the tool set minimal. Add or keep a command only with a measured saving (tokens or time) on a public sample.
- Tests fail closed: they go red if the fix is removed. Exercise the behavior. Do not grep source to prove it.
- Public-safe only. No client names, no secrets, and no persona or bot names in code, comments, commits, or PR text.
- Bump `version` in `pyproject.toml` and `__version__` in `src/gb/__init__.py` together.
- New CLI behavior needs `--help` text and tests.
- A change to digest output (`doc`, `table`, `fetch`, or default output formats) states a before/after measurement (output chars or wall time) on a public sample in the PR body.
- Repo skills live in `skills/<name>/SKILL.md`. Cursor review mode: `.cursor/skills/code-review/SKILL.md` (`/code-review`). It reviews the diff and does not edit code. Merge only after a `/code-review` `VERDICT: PASS` and green CI.
