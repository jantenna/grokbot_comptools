"""Bootstrap and auto-heal for the Grok Bot computer."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_VENV = REPO_ROOT / ".venv"


def _venv_python(prefix: Path) -> Path:
    if os.name == "nt":
        return prefix / "Scripts" / "python.exe"
    return prefix / "bin" / "python"


def _venv_gb(prefix: Path) -> Path:
    if os.name == "nt":
        return prefix / "Scripts" / "gb.exe"
    return prefix / "bin" / "gb"


def runtime_ok() -> bool:
    try:
        import geopy  # noqa: F401
        import matplotlib  # noqa: F401
        import pandas  # noqa: F401
        import pypdf  # noqa: F401
        import reportlab  # noqa: F401
        import trafilatura  # noqa: F401

        return True
    except Exception:
        return False


def run_bootstrap(prefix: Path | None = None, *, force: bool = False) -> int:
    prefix = Path(prefix) if prefix else DEFAULT_VENV
    python = _venv_python(prefix)

    if force and prefix.exists():
        shutil.rmtree(prefix)

    if not python.exists():
        prefix.parent.mkdir(parents=True, exist_ok=True)
        subprocess.check_call([sys.executable, "-m", "venv", str(prefix)])

    subprocess.check_call(
        [str(python), "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"]
    )
    # Install the project plus the dev extra (pytest) when available.
    try:
        subprocess.check_call([str(python), "-m", "pip", "install", "-e", f"{REPO_ROOT}[dev]"])
    except subprocess.CalledProcessError:
        subprocess.check_call([str(python), "-m", "pip", "install", "-e", str(REPO_ROOT)])

    local_bin = Path.home() / ".local" / "bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    shim = local_bin / "gb"
    target = _venv_gb(prefix)
    shim.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
exec "{target}" "$@"
""",
        encoding="utf-8",
    )
    shim.chmod(0o755)

    marker = prefix / ".gb-installed"
    marker.write_text(f"prefix={prefix}\n", encoding="utf-8")
    print(f"bootstrap ok: venv={prefix}")
    print(f"shim: {shim} -> {target}")
    print("Ensure ~/.local/bin is on PATH.")
    return 0


def _bootstrap_once(*, force: bool) -> int:
    try:
        return run_bootstrap(force=force)
    except subprocess.CalledProcessError as exc:
        print(f"gb: bootstrap failed: {exc}", file=sys.stderr)
        return 1


def _is_venv_python(vpy: Path) -> bool:
    return vpy.exists() and Path(sys.executable).resolve() == vpy.resolve()


def ensure_runtime_or_heal() -> int:
    """If imports fail, attempt bootstrap repair (soft, then force) then continue."""
    if runtime_ok():
        return 0
    print(
        "gb: runtime deps missing (common after Update Agent Computer). Running bootstrap…",
        file=sys.stderr,
    )
    code = _bootstrap_once(force=False)
    if code != 0:
        return code
    if runtime_ok():
        return 0

    vpy = _venv_python(DEFAULT_VENV)
    # Wrong interpreter (e.g. system python -m gb): hop into the venv rather
    # than rmtree a healthy prefix. force=True is only for ghost installs
    # in *this* env (dist-info present, package files gone).
    if vpy.exists() and not _is_venv_python(vpy):
        os.execv(str(vpy), [str(vpy), "-m", "gb", *sys.argv[1:]])

    print(
        "gb: soft bootstrap left deps missing (ghost install?); retrying with --force…",
        file=sys.stderr,
    )
    code = _bootstrap_once(force=True)
    if code != 0:
        return code
    if runtime_ok():
        return 0

    vpy = _venv_python(DEFAULT_VENV)
    if vpy.exists() and not _is_venv_python(vpy):
        os.execv(str(vpy), [str(vpy), "-m", "gb", *sys.argv[1:]])
    print("gb: deps still missing after bootstrap", file=sys.stderr)
    return 1


REQUIRED_MODULES = (
    "geopy", "matplotlib", "openpyxl", "pandas", "pypdf", "reportlab", "tabulate",
    "trafilatura", "xlrd",
)


def _rebuild_hint() -> str:
    return f"cd {REPO_ROOT} && ./scripts/bootstrap.sh   # rebuilds .venv and the ~/.local/bin/gb shim"


def run_checks(prefix: Path | None = None) -> list[tuple[str, str, str, str]]:
    """Return (status, name, detail, fix) rows. Stdlib-only; never installs anything."""
    from importlib import import_module, metadata

    from gb import __version__

    prefix = Path(prefix) if prefix else DEFAULT_VENV
    fix = _rebuild_hint()
    rows: list[tuple[str, str, str, str]] = []
    vpy = _venv_python(prefix)
    rows.append(("OK", "venv", str(prefix), "") if vpy.exists() else ("FAIL", "venv", f"{vpy} is missing", fix))

    bad = []
    for mod in REQUIRED_MODULES:
        try:
            import_module(mod)
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{mod} ({type(exc).__name__})")
    rows.append(("FAIL", "deps import", "cannot import: " + ", ".join(bad), fix) if bad
                else ("OK", "deps import", f"{len(REQUIRED_MODULES)} modules", ""))

    try:
        installed = metadata.version("grokbot-comptools")
        reqs = metadata.requires("grokbot-comptools") or []
    except metadata.PackageNotFoundError:
        rows.append(("FAIL", "install", "grokbot-comptools is not installed in this environment", fix))
        installed, reqs = None, []
    if installed is not None:
        if installed != __version__:
            rows.append(("FAIL", "version", f"installed metadata {installed} != source {__version__}", fix))
        else:
            rows.append(("OK", "version", __version__, ""))
        try:
            from packaging.requirements import Requirement
        except Exception:  # noqa: BLE001
            rows.append(("WARN", "dependency pins", "packaging not importable; skipped", ""))
        else:
            pin_bad = []
            for line in reqs:
                if "extra ==" in line:
                    continue
                req = Requirement(line)
                try:
                    have = metadata.version(req.name)
                except metadata.PackageNotFoundError:
                    pin_bad.append(f"{req.name} not installed")
                    continue
                if not req.specifier.contains(have, prereleases=True):
                    pin_bad.append(f"{req.name} {have} violates {req.specifier}")
            rows.append(("FAIL", "dependency pins", "; ".join(pin_bad), fix) if pin_bad
                        else ("OK", "dependency pins", f"{len(reqs)} requirements satisfied", ""))

    shim = Path.home() / ".local" / "bin" / "gb"
    expected = _venv_gb(prefix)
    if not shim.exists():
        rows.append(("FAIL", "shim", f"{shim} is missing", fix))
    else:
        m = re.search(r'exec "([^"]+)"', shim.read_text(encoding="utf-8", errors="replace"))
        target = Path(m.group(1)) if m else None
        if target is None or not target.exists():
            rows.append(("FAIL", "shim", f"{shim} -> {target} does not exist", fix))
        elif target.resolve() != expected.resolve():
            rows.append(("WARN", "shim", f"{shim} -> {target}, expected {expected}", fix))
        else:
            rows.append(("OK", "shim", f"{shim} -> {target}", ""))
    return rows


def cmd_check(prefix: Path | None = None) -> int:
    rows = run_checks(prefix)
    failed = sum(1 for r in rows if r[0] == "FAIL")
    for status, name, detail, fix in rows:
        print(f"{status:<4} {name}: {detail}")
        if fix and status != "OK":
            print(f"     fix: {fix}")
    print(f"gb bootstrap --check: {'FAIL' if failed else 'OK'} ({failed} failed)")
    return 1 if failed else 0


def cmd_bootstrap(args: object) -> int:
    prefix = getattr(args, "prefix", None)
    if bool(getattr(args, "check", False)):
        return cmd_check(Path(prefix) if prefix else None)
    force = bool(getattr(args, "force", False))
    try:
        return run_bootstrap(Path(prefix) if prefix else None, force=force)
    except subprocess.CalledProcessError as exc:
        print(f"bootstrap failed: {exc}", file=sys.stderr)
        return 1
