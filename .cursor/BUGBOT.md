# Bugbot

Flag the PR when:

- It changes digest output (`src/gb/doc.py`, `src/gb/table.py`, `src/gb/fetch.py`, `src/gb/digest.py`, or default digest output) and the PR body has no before/after measurement (output chars or wall time) on a public sample.
- It adds a command or dependency without a measured saving.
- The diff adds a secret, credential, or client-looking data (private names, account ids, tokens, `.env` values).
- A test greps or reads implementation source to prove behavior, instead of exercising the command or function. The test must fail if the fix is removed.
- `version` in `pyproject.toml` and `__version__` in `src/gb/__init__.py` do not match, or only one of them changed.
