# Contributing

## Public scope

This repository is **general Grok Bot efficiency tools**: filtered document,
table and web-page digests, address geocoding, and a printable CONUS points map.
It does **not** include private client names, people, special projects, or
project data.

Keep pull requests in that lane: capabilities and public-generic examples only.
No secrets, and no wording that reads like a private workflow for one site.

Keep the tool set minimal: a new command or flag needs a measured saving (tokens
or time) on a public sample.

## Review and merge

Run `/code-review` (`.cursor/skills/code-review/SKILL.md`) on the branch. Merge only
when it ends with `VERDICT: PASS`, CI is green, and the diff is public-safe.

## Dev

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```
