"""Auto-heal is reachable from the gb console-script entry path.

These tests use a fresh interpreter plus an import hook so we can simulate a
missing ``trafilatura`` without mutating the real box venv.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from gb import bootstrap as boot

ROOT = Path(__file__).resolve().parents[1]

BLOCK_TRAF = textwrap.dedent(
    """\
    import sys
    from importlib.abc import MetaPathFinder

    class _BlockTraf(MetaPathFinder):
        enabled = True

        def find_spec(self, fullname, path, target=None):
            if self.enabled and fullname.split(".", 1)[0] == "trafilatura":
                raise ModuleNotFoundError(fullname)
            return None

    _blocker = _BlockTraf()
    sys.meta_path.insert(0, _blocker)
    """
)


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    return env


def _run_snippet(source: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(source)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )


def _run_gb_hooked(args: list[str], extra_hook: str) -> subprocess.CompletedProcess[str]:
    source = (
        BLOCK_TRAF
        + textwrap.dedent(extra_hook)
        + textwrap.dedent(
            f"""
            import runpy
            import sys
            sys.argv = ["gb", *{args!r}]
            runpy.run_module("gb", run_name="__main__")
            """
        )
    )
    return subprocess.run(
        [sys.executable, "-c", source],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=_env(),
    )


def test_cli_import_does_not_load_trafilatura() -> None:
    """Console-script path is ``gb.cli:main`` — importing it must not pull heavy modules."""
    proc = _run_snippet(
        """
        import sys
        import gb.cli
        too_early = [
            name
            for name in (
                "trafilatura",
                "pandas",
                "geopy",
                "gb.fetch",
                "gb.geocode",
                "gb.mapcmd",
                "gb.publicweb",
            )
            if name in sys.modules
        ]
        if too_early:
            raise SystemExit("imported too early: " + ",".join(too_early))
        print("cli_import_ok")
        """
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "cli_import_ok" in proc.stdout


def test_heal_runs_before_trafilatura_import() -> None:
    proc = _run_snippet(
        """
        import sys
        import gb.cli

        order: list[str] = []
        orig = gb.cli.ensure_runtime_or_heal

        def wrapped() -> int:
            order.append("heal")
            assert "trafilatura" not in sys.modules
            return orig()

        gb.cli.ensure_runtime_or_heal = wrapped
        try:
            gb.cli.main(["fetch", "--help"])
        except SystemExit as exc:
            code = int(exc.code or 0)
        else:
            code = 0
        if order != ["heal"]:
            raise SystemExit(f"heal order={order!r}")
        if "trafilatura" not in sys.modules:
            raise SystemExit("trafilatura was not imported after heal")
        raise SystemExit(code)
        """
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def test_bootstrap_help_works_while_trafilatura_missing() -> None:
    proc = _run_gb_hooked(
        ["bootstrap", "--help"],
        """
        import gb.bootstrap as boot

        def _boom(*args, **kwargs):
            raise SystemExit("run_bootstrap must not run for gb bootstrap --help")

        boot.run_bootstrap = _boom
        """,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "prefix" in proc.stdout
    assert "force" in proc.stdout
    assert "--check" in proc.stdout
    assert "run_bootstrap must not run" not in (proc.stderr + proc.stdout)


def test_fetch_help_heals_when_trafilatura_missing() -> None:
    proc = _run_gb_hooked(
        ["fetch", "--help"],
        """
        import sys
        import gb.bootstrap as boot

        def _fake_run_bootstrap(prefix=None, *, force=False):
            _blocker.enabled = False
            print(f"HEAL_RAN force={force}", file=sys.stderr)
            return 0

        boot.run_bootstrap = _fake_run_bootstrap
        """,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "HEAL_RAN force=False" in proc.stderr
    assert "--query" in proc.stdout
    assert "--strict" in proc.stdout


def _stub_venv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, same_interpreter: bool) -> Path:
    vpy = tmp_path / "bin" / "python"
    vpy.parent.mkdir(parents=True)
    vpy.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(boot, "DEFAULT_VENV", tmp_path)
    monkeypatch.setattr(boot, "_venv_python", lambda prefix: vpy)
    if same_interpreter:
        monkeypatch.setattr(sys, "executable", str(vpy))
    else:
        monkeypatch.setattr(sys, "executable", str(tmp_path / "other-python"))
    return vpy


def test_heal_retries_force_on_ghost_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    state = {"ok": False, "forces": []}
    _stub_venv(monkeypatch, tmp_path, same_interpreter=True)
    monkeypatch.setattr(boot, "runtime_ok", lambda: state["ok"])

    def fake_run_bootstrap(prefix=None, *, force: bool = False) -> int:
        state["forces"].append(force)
        if force:
            state["ok"] = True
        return 0

    monkeypatch.setattr(boot, "run_bootstrap", fake_run_bootstrap)
    monkeypatch.setattr(
        boot.os,
        "execv",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("execv")),
    )
    assert boot.ensure_runtime_or_heal() == 0
    assert state["forces"] == [False, True]


def test_heal_execv_without_force_when_wrong_interpreter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    forces: list[bool] = []
    vpy = _stub_venv(monkeypatch, tmp_path, same_interpreter=False)
    monkeypatch.setattr(boot, "runtime_ok", lambda: False)

    def fake_run_bootstrap(prefix=None, *, force: bool = False) -> int:
        forces.append(force)
        return 0

    hopped: list[tuple[str, list[str]]] = []

    def fake_execv(path: str, argv: list[str]) -> None:
        hopped.append((path, list(argv)))
        raise SystemExit(0)

    monkeypatch.setattr(boot, "run_bootstrap", fake_run_bootstrap)
    monkeypatch.setattr(boot.os, "execv", fake_execv)
    with pytest.raises(SystemExit):
        boot.ensure_runtime_or_heal()
    assert forces == [False]
    assert hopped == [(str(vpy), [str(vpy), "-m", "gb", *sys.argv[1:]])]


def test_heal_skips_force_when_soft_repair_works(monkeypatch: pytest.MonkeyPatch) -> None:
    state = {"ok": False, "forces": []}

    monkeypatch.setattr(boot, "runtime_ok", lambda: state["ok"])

    def fake_run_bootstrap(prefix=None, *, force: bool = False) -> int:
        state["forces"].append(force)
        state["ok"] = True
        return 0

    monkeypatch.setattr(boot, "run_bootstrap", fake_run_bootstrap)
    assert boot.ensure_runtime_or_heal() == 0
    assert state["forces"] == [False]


def test_heal_noop_when_runtime_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(boot, "runtime_ok", lambda: True)

    def boom(*args, **kwargs):
        raise AssertionError("run_bootstrap must not run when runtime_ok")

    monkeypatch.setattr(boot, "run_bootstrap", boom)
    assert boot.ensure_runtime_or_heal() == 0


def test_bootstrap_check_fails_on_missing_venv(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = boot.cmd_check(tmp_path / "no-venv")
    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL venv" in out
    assert "fix: " in out and "bootstrap.sh" in out
    assert "gb bootstrap --check: FAIL" in out


def test_bootstrap_check_reports_deps_and_version_ok(tmp_path: Path) -> None:
    rows = {name: status for status, name, _detail, _fix in boot.run_checks(tmp_path)}
    assert rows["deps import"] == "OK"
    assert rows["version"] == "OK"
    assert rows["dependency pins"] in ("OK", "WARN")
    assert "shim" in rows


def test_bootstrap_check_cli_does_not_install(tmp_path: Path) -> None:
    proc = _run_gb_hooked(
        ["bootstrap", "--check", "--prefix", str(tmp_path / "v")],
        """
        _blocker.enabled = False
        import gb.bootstrap as boot

        def _boom(*args, **kwargs):
            raise SystemExit("run_bootstrap must not run for --check")

        boot.run_bootstrap = _boom
        """,
    )
    assert proc.returncode == 1, proc.stderr + proc.stdout
    assert "FAIL venv" in proc.stdout
    assert "must not run" not in proc.stderr + proc.stdout
