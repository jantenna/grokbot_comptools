---
name: code-review
description: Review the diff against origin/main for correctness, regressions, weak tests, public-safety, version consistency, and measured-saving evidence for digest changes. Use when the user asks for /code-review. Do not edit code.
---

# Code review

Review only. Do not edit files, commit, or push.

## Scope

```bash
git fetch origin main
git diff origin/main...HEAD
```

Review that diff. In a dirty tree, also read `git diff` and `git status`.

## Check

1. Correctness bugs and regressions in the changed behavior.
2. Tests. New behavior needs a test that fails if the change is removed. A test that only greps source is not coverage.
3. Public-safety. No secrets, client data, or bot persona names in code, comments, tests, or docs in the diff.
4. Version bump. `pyproject.toml` `version` and `src/gb/__init__.py` `__version__` change together and match.
5. Measured saving, only if the diff changes digest output (`src/gb/doc.py`, `src/gb/table.py`, `src/gb/fetch.py`, `src/gb/digest.py`, or default digest output) or adds a command or dependency. The PR body must give a before/after measurement (output chars or wall time) on a public sample.

## Report

For each finding: severity (`blocker`, `major`, `minor`, or `note`), `path:line`, what is wrong, and the smallest fix.

End with `VERDICT: PASS` or `VERDICT: BLOCKED` and the blocker list. PASS means no blockers.
