"""Validation tests for sushy-tools Redfish Virtual BMC configuration."""

from __future__ import annotations

import ast
import json


def _extract_assignments(py_source: str) -> dict[str, object]:
    tree = ast.parse(py_source)
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                values[target.id] = ast.literal_eval(node.value)
    return values


def test_sushy_conf_valid_python_and_defaults(run_render) -> None:
    out_dir = run_render()
    conf_path = out_dir / "sushy" / "sushy-emulator.conf"
    assert conf_path.is_file()

    source = conf_path.read_text(encoding="utf-8")
    settings = _extract_assignments(source)

    # Default bind is loopback (S3).
    assert settings["SUSHY_EMULATOR_LISTEN_IP"] == "127.0.0.1"
    assert settings["SUSHY_EMULATOR_LISTEN_PORT"] == 8000
    assert settings["SUSHY_EMULATOR_LIBVIRT_URI"] == "qemu:///system"
    assert settings["SUSHY_EMULATOR_IGNORE_BOOT_DEVICE"] is False
    assert settings["SUSHY_EMULATOR_AUTH_FILE"] is None
    assert settings["SUSHY_EMULATOR_OS_CLOUD"] is None

    # Zero hardcoded passwords or credentials
    lowered = source.lower()
    assert "password =" not in lowered
    assert "secret =" not in lowered


def test_sushy_boot_loader_map_matches_upstream_shape(run_render, repo_root) -> None:
    """S1: sushy-tools expects {boot_mode: {arch: loader}}, with no extra nesting."""
    import yaml

    out_dir = run_render()
    settings = _extract_assignments(
        (out_dir / "sushy" / "sushy-emulator.conf").read_text(encoding="utf-8")
    )
    cfg = yaml.safe_load((repo_root / "config" / "nodes.yml").read_text(encoding="utf-8"))
    boot_map = settings["SUSHY_EMULATOR_BOOT_LOADER_MAP"]
    assert isinstance(boot_map, dict)
    assert "boot_loader" not in boot_map
    assert set(boot_map) == {"UEFI", "Legacy"}
    assert set(boot_map["UEFI"]) == {"x86_64"}
    assert boot_map["UEFI"]["x86_64"].endswith("OVMF_CODE.fd") or "OVMF_CODE" in boot_map["UEFI"]["x86_64"]
    assert boot_map["Legacy"]["x86_64"] is None
    # NVRAM templates point at the configured OVMF VARS (RHEL/Debian paths from config).
    assert settings["SUSHY_EMULATOR_SECURE_BOOT_DISABLED_NVRAM"] == cfg["paths"]["ovmf_vars"] or (
        "OVMF_VARS" in settings["SUSHY_EMULATOR_SECURE_BOOT_DISABLED_NVRAM"]
    )
    assert "SUSHY_EMULATOR_SECURE_BOOT_ENABLED_NVRAM" in settings


def test_sushy_allowed_instances_limits_to_lab_nodes(run_render) -> None:
    out_dir = run_render()
    settings = _extract_assignments(
        (out_dir / "sushy" / "sushy-emulator.conf").read_text(encoding="utf-8")
    )
    inv = json.loads((out_dir / "inventory" / "ocp-metal-ui-inventory.json").read_text(encoding="utf-8"))
    assert settings["SUSHY_EMULATOR_ALLOWED_INSTANCES"] == {n["node_uuid"] for n in inv["nodes"]}


def test_sushy_conf_lab_bridge_bind_requires_auth_or_opt_in(run_render, repo_root, tmp_path) -> None:
    import subprocess
    import sys

    res = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "render-lab.py"),
         "--output-dir", str(tmp_path / "bridge"), "--sushy-bind", "192.0.2.1"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode != 0
    assert "WITHOUT authentication" in res.stderr
    assert not (tmp_path / "bridge").exists()


def test_sushy_bind_all_interfaces_rejected(repo_root, tmp_path) -> None:
    import subprocess
    import sys

    for addr in ("0.0.0.0", "::"):
        out = tmp_path / f"all-{addr.replace(':', '_')}"
        res = subprocess.run(
            [sys.executable, str(repo_root / "scripts" / "render-lab.py"),
             "--output-dir", str(out), "--sushy-bind", addr],
            capture_output=True, text=True, check=False,
        )
        assert res.returncode != 0, addr
        assert "binding all interfaces" in res.stderr
        assert not out.exists()


def test_sushy_conf_loopback_bind_override(run_render) -> None:
    out_dir = run_render("--sushy-bind", "127.0.0.1", subdir="loopback")
    settings = _extract_assignments(
        (out_dir / "sushy" / "sushy-emulator.conf").read_text(encoding="utf-8")
    )
    assert settings["SUSHY_EMULATOR_LISTEN_IP"] == "127.0.0.1"


def test_sushy_systemd_unit_renders(run_render) -> None:
    out_dir = run_render()
    unit_path = out_dir / "sushy" / "sushy-emulator.service"
    assert unit_path.is_file()
    content = unit_path.read_text(encoding="utf-8")
    assert "[Unit]" in content
    assert "[Service]" in content
    assert "[Install]" in content
    assert "sushy-emulator --config" in content
    assert str((out_dir / "sushy" / "sushy-emulator.conf").resolve()) in content
