#!/usr/bin/env bash
# Bootstrap grokbot_comptools on the Grok Bot computer (or any Linux box).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Debian/Ubuntu images often ship python3 without the venv seed (ensurepip).
_ensure_venv_seed() {
  if python3 -c "import ensurepip" >/dev/null 2>&1; then
    return 0
  fi
  echo "python3 venv seed missing (ensurepip); installing python3-venv..."
  if ! command -v apt-get >/dev/null 2>&1; then
    echo "Install the distro package that provides python3 -m venv (e.g. python3-venv)." >&2
    exit 1
  fi
  PYVER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  if command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq "python${PYVER}-venv" python3-venv || sudo apt-get install -y -qq python3-venv
  elif [ "$(id -u)" -eq 0 ]; then
    apt-get update -qq
    apt-get install -y -qq "python${PYVER}-venv" python3-venv || apt-get install -y -qq python3-venv
  else
    echo "Need python3-venv. Ask an admin to: apt-get install -y python${PYVER}-venv" >&2
    exit 1
  fi
}

_ensure_venv_seed
python3 -m venv "$ROOT/.venv"
# shellcheck disable=SC1091
source "$ROOT/.venv/bin/activate"
python -m pip install --upgrade pip setuptools wheel
python -m pip install -e ".[dev]"
mkdir -p "${HOME}/.local/bin"
cat > "${HOME}/.local/bin/gb" <<EOF
#!/usr/bin/env bash
set -euo pipefail
exec "$ROOT/.venv/bin/gb" "\$@"
EOF
chmod +x "${HOME}/.local/bin/gb"
export PATH="${HOME}/.local/bin:${PATH}"
echo "bootstrap ok"
gb --version
echo "Add to Bot skill / shell: export PATH=\"\$HOME/.local/bin:\$PATH\""
