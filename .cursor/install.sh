#!/usr/bin/env bash
# Idempotent Cloud Agent bootstrap for grokbot_comptools.
# Runs after the repository is checked out. Safe to run repeatedly.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# scripts/bootstrap.sh installs python3-venv when ensurepip is missing,
# then creates .venv, installs the package + dev extras, and drops the
# `gb` PATH shim in ~/.local/bin.
./scripts/bootstrap.sh
