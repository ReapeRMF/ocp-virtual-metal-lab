"""Syntax, shellcheck, and --dry-run smoke tests for all bash scripts."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _all_shell_scripts(repo_root: Path) -> list[Path]:
    return sorted([
        *(repo_root / "scripts").glob("*.sh"),
        *(repo_root / "sushy").glob("*.sh"),
    ])


def test_bash_syntax_all_scripts(repo_root: Path) -> None:
    scripts = _all_shell_scripts(repo_root)
    assert len(scripts) == 8
    for script in scripts:
        res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"bash -n failed for {script}: {res.stderr}"


def test_shellcheck_all_scripts(repo_root: Path) -> None:
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck not installed")
    scripts = _all_shell_scripts(repo_root)
    res = subprocess.run(
        ["shellcheck", "-x", *[str(s) for s in scripts]],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"shellcheck failed:\n{res.stdout}\n{res.stderr}"


def test_dry_run_smoke_all_scripts(repo_root: Path, tmp_path: Path) -> None:
    env = dict(os.environ)
    env["PYTHON_BIN"] = sys.executable

    out_up = tmp_path / "up-out"
    out_reset = tmp_path / "reset-out"

    commands = [
        [str(repo_root / "scripts" / "check-prereqs.sh"), "--dry-run"],
        [str(repo_root / "scripts" / "lab-up.sh"), "--dry-run", "--output-dir", str(out_up)],
        [str(repo_root / "scripts" / "lab-status.sh"), "--dry-run"],
        [str(repo_root / "scripts" / "lab-reset.sh"), "--dry-run", "--output-dir", str(out_reset)],
        [str(repo_root / "scripts" / "lab-down.sh"), "--dry-run", "--purge"],
        [str(repo_root / "sushy" / "run-sushy-podman.sh"), "--dry-run"],
    ]

    for cmd in commands:
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
        assert res.returncode == 0, (
            f"Dry-run failed for {cmd}:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )

    # S9: --dry-run is read-only and must not create the output directories.
    assert not out_up.exists()
    assert not out_reset.exists()
