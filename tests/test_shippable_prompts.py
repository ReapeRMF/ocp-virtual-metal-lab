"""Tests for scripts/create-sushy-htpasswd.sh and the configurable guest NIC name."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = "scripts/create-sushy-htpasswd.sh"


def _run(repo_root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    full_env = {k: v for k, v in os.environ.items() if k not in {"SUSHY_AUTH_USER", "SUSHY_AUTH_PASSWORD"}}
    if env:
        full_env.update(env)
    return subprocess.run(
        [str(repo_root / SCRIPT), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env=full_env,
        check=False,
    )


def _verify(line: str) -> tuple[str, bool]:
    user, hashed = line.strip().split(":", 1)
    if hashed.startswith("$6$"):
        salt = hashed.split("$")[2]
        got = subprocess.run(
            ["openssl", "passwd", "-6", "-stdin", "-salt", salt],
            input="lab-secret",
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return user, got == hashed
    return user, hashed.startswith(("$2a$", "$2b$", "$2y$"))


def test_htpasswd_helper_uses_env_credentials(repo_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "htpasswd"
    res = _run(repo_root, "--output", str(out), env={"SUSHY_AUTH_USER": "lab-admin", "SUSHY_AUTH_PASSWORD": "lab-secret"})
    assert res.returncode == 0, res.stderr
    assert "lab-secret" not in res.stdout + res.stderr
    user, ok = _verify(out.read_text(encoding="utf-8"))
    assert user == "lab-admin"
    assert ok
    assert stat.S_IMODE(out.stat().st_mode) == 0o640


def test_htpasswd_helper_refuses_overwrite_without_force(repo_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "htpasswd"
    env = {"SUSHY_AUTH_USER": "lab-admin", "SUSHY_AUTH_PASSWORD": "lab-secret"}
    assert _run(repo_root, "--output", str(out), env=env).returncode == 0
    res = _run(repo_root, "--output", str(out), env=env)
    assert res.returncode != 0
    assert "already exists" in res.stderr
    assert _run(repo_root, "--output", str(out), "--force", env=env).returncode == 0


def test_htpasswd_helper_noninteractive_without_credentials_fails(repo_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "htpasswd"
    res = _run(repo_root, "--output", str(out))
    assert res.returncode != 0
    assert "not a terminal" in res.stderr
    assert not out.exists()
    res = _run(repo_root, "--output", str(out), "--user", "lab-admin")
    assert res.returncode != 0
    assert "SUSHY_AUTH_PASSWORD" in res.stderr
    assert not out.exists()


def test_htpasswd_helper_rejects_bad_username(repo_root: Path, tmp_path: Path) -> None:
    out = tmp_path / "htpasswd"
    res = _run(repo_root, "--output", str(out), "--user", "bad:name", env={"SUSHY_AUTH_PASSWORD": "lab-secret"})
    assert res.returncode != 0
    assert not out.exists()


def _render(repo_root: Path, config: Path, out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "render-lab.py"), "--config", str(config), "--output-dir", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_nic_name_defaults_and_overrides(repo_root: Path, tmp_path: Path) -> None:
    base = yaml.safe_load((repo_root / "config" / "nodes.yml").read_text(encoding="utf-8"))

    out = tmp_path / "default"
    assert _render(repo_root, repo_root / "config" / "nodes.yml", out).returncode == 0
    assert "enp1s0" in (out / "inventory" / "agent-config.yaml").read_text(encoding="utf-8")

    cfg = dict(base)
    cfg["cluster"] = dict(base["cluster"], nic_name="ens3")
    cfg["nodes"] = [dict(n) for n in base["nodes"]]
    cfg["nodes"][1]["nic_name"] = "eth0"
    cfg_path = tmp_path / "nodes.yml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    out2 = tmp_path / "override"
    res = _render(repo_root, cfg_path, out2)
    assert res.returncode == 0, res.stderr
    text = (out2 / "inventory" / "agent-config.yaml").read_text(encoding="utf-8")
    values = "\n".join(ln.split("#", 1)[0] for ln in text.splitlines())
    assert "enp1s0" not in values
    assert values.count("ens3") == 6
    assert values.count("eth0") == 3

    cfg["nodes"][0]["nic_name"] = "bad name"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    res = _render(repo_root, cfg_path, tmp_path / "bad")
    assert res.returncode != 0
    assert "Invalid nic_name" in res.stderr
