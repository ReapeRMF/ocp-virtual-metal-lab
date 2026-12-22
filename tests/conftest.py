"""Shared fixtures for ocp-virtual-metal-lab test suite."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Callable

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def render_lab_module():
    spec = importlib.util.spec_from_file_location(
        "render_lab", REPO_ROOT / "scripts" / "render-lab.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def run_render(tmp_path: Path) -> Callable[..., Path]:
    def _run(*extra_args: str, subdir: str = "out") -> Path:
        out_dir = tmp_path / subdir
        cmd = [
            sys.executable,
            str(REPO_ROOT / "scripts" / "render-lab.py"),
            "--config",
            str(REPO_ROOT / "config" / "nodes.yml"),
            "--output-dir",
            str(out_dir),
            *extra_args,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert result.returncode == 0, (
            f"render-lab.py failed (rc={result.returncode}):\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
        return out_dir

    return _run
