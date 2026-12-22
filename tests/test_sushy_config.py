"""Validation tests for sushy-tools Redfish Virtual BMC configuration."""

from __future__ import annotations

import ast
from pathlib import Path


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

    assert settings["SUSHY_EMULATOR_LISTEN_IP"] == "192.0.2.1"
    assert settings["SUSHY_EMULATOR_LISTEN_PORT"] == 8000
    assert settings["SUSHY_EMULATOR_LIBVIRT_URI"] == "qemu:///system"
    assert settings["SUSHY_EMULATOR_IGNORE_BOOT_DEVICE"] is False
    assert settings["SUSHY_EMULATOR_AUTH_FILE"] is None
    assert settings["SUSHY_EMULATOR_OS_CLOUD"] is None

    boot_map = settings["SUSHY_EMULATOR_BOOT_LOADER_MAP"]
    assert isinstance(boot_map, dict)
    assert "UEFI" in boot_map["boot_loader"]
    assert "Legacy" in boot_map["boot_loader"]

    # Zero hardcoded passwords or credentials
    lowered = source.lower()
    assert "password =" not in lowered
    assert "secret =" not in lowered


def test_sushy_conf_loopback_bind_override(run_render) -> None:
    out_dir = run_render("--sushy-bind", "127.0.0.1", subdir="loopback")
    conf_path = out_dir / "sushy" / "sushy-emulator.conf"
    settings = _extract_assignments(conf_path.read_text(encoding="utf-8"))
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
