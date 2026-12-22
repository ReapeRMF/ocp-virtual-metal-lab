"""Regression tests for REV-59 Round 1 findings (dry-run, names, lifecycle)."""

from __future__ import annotations

import copy
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PY = sys.executable


def _render(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PY, str(repo_root / "scripts" / "render-lab.py"), *args],
        capture_output=True, text=True, check=False,
    )


def _snapshot(path: Path) -> dict[str, tuple[int, bytes]]:
    if not path.exists():
        return {}
    return {
        str(p.relative_to(path)): (p.stat().st_mtime_ns, p.read_bytes())
        for p in sorted(path.rglob("*")) if p.is_file()
    }


# --- S10: node name validation -------------------------------------------------

@pytest.mark.parametrize(
    "bad_name",
    ["../../../../tmp/rev59-escape", "../../../../../../tmp/rev59-escape", "a/b", "..", ".hidden", "-x", "a b", ""],
)
def test_node_names_reject_path_traversal(repo_root: Path, render_lab_module, tmp_path: Path, bad_name: str) -> None:
    cfg = render_lab_module.load_config(repo_root / "config" / "nodes.yml")
    bad = copy.deepcopy(cfg)
    bad["nodes"][0]["name"] = bad_name
    with pytest.raises(ValueError, match="Invalid node name|Duplicate"):
        render_lab_module.validate_and_resolve(bad, output_dir=tmp_path)


def test_path_traversal_name_writes_nothing_outside_output(repo_root: Path, tmp_path: Path) -> None:
    cfg = yaml.safe_load((repo_root / "config" / "nodes.yml").read_text(encoding="utf-8"))
    escape_target = tmp_path / "escape-target"
    cfg["nodes"][0]["name"] = os.path.relpath(escape_target, tmp_path / "out" / "libvirt" / "domains")
    cfg_path = tmp_path / "bad.yml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    res = _render(repo_root, "--config", str(cfg_path), "--output-dir", str(tmp_path / "out"))
    assert res.returncode != 0
    assert "Invalid node name" in res.stderr
    assert not escape_target.with_suffix(".xml").exists()
    assert not (tmp_path / "out").exists()


def test_network_name_validated(repo_root: Path, render_lab_module, tmp_path: Path) -> None:
    cfg = render_lab_module.load_config(repo_root / "config" / "nodes.yml")
    cfg["network"]["name"] = "../evil"
    with pytest.raises(ValueError, match="Invalid network.name"):
        render_lab_module.validate_and_resolve(cfg, output_dir=tmp_path)


# --- N1: netmask must match CIDR ------------------------------------------------

def test_netmask_mismatch_rejected(repo_root: Path, render_lab_module, tmp_path: Path) -> None:
    cfg = render_lab_module.load_config(repo_root / "config" / "nodes.yml")
    cfg["network"]["netmask"] = "255.255.0.0"
    with pytest.raises(ValueError, match="does not match CIDR"):
        render_lab_module.validate_and_resolve(cfg, output_dir=tmp_path)


# --- S9: --dry-run writes nothing ----------------------------------------------

def test_dry_run_writes_nothing(repo_root: Path, tmp_path: Path) -> None:
    work = tmp_path / "repo"
    shutil.copytree(
        repo_root, work,
        ignore=shutil.ignore_patterns(".git", "generated", "__pycache__", ".pytest_cache"),
    )
    env = dict(os.environ, PYTHON_BIN=PY)
    commands = [
        ["scripts/lab-up.sh", "--dry-run"],
        ["scripts/lab-up.sh", "--dry-run", "--start-vms", "--network-mode", "nat"],
        ["scripts/lab-reset.sh", "--dry-run"],
        ["scripts/lab-down.sh", "--dry-run", "--purge"],
        ["scripts/lab-status.sh", "--dry-run"],
        ["scripts/check-prereqs.sh", "--dry-run"],
        ["sushy/run-sushy-podman.sh", "--dry-run"],
    ]
    before = _snapshot(work)
    for cmd in commands:
        res = subprocess.run([str(work / cmd[0]), *cmd[1:]], cwd=work, env=env,
                             capture_output=True, text=True, check=False)
        assert res.returncode == 0, (cmd, res.stdout, res.stderr)
    assert not (work / "generated").exists()
    assert _snapshot(work) == before


# --- N2: missing option values ---------------------------------------------------

@pytest.mark.parametrize("script,opt", [
    ("scripts/lab-up.sh", "--profile"),
    ("scripts/lab-reset.sh", "--boot-mode"),
    ("sushy/run-sushy-podman.sh", "--config"),
])
def test_option_without_value_prints_error(repo_root: Path, script: str, opt: str) -> None:
    res = subprocess.run([str(repo_root / script), opt], capture_output=True, text=True, check=False)
    assert res.returncode == 2
    assert "requires a value" in res.stderr


# --- Mock libvirt lifecycle (S5-S8) ---------------------------------------------

MOCK_VIRSH = r'''#!/usr/bin/env bash
# Minimal stateful virsh mock for lifecycle tests.
set -u
S="@{MOCK_STATE:?}"
mkdir -p "$S/domains" "$S/nets" "$S/running" "$S/netactive"
echo "$*" >>"$S/log"
[ "@{1:-}" = "--connect" ] && shift 2
cmd="@{1:-}"; shift || true
case "$cmd" in
  net-info) [ -f "$S/nets/$1.uuid" ] ;;
  net-uuid) cat "$S/nets/$1.uuid" ;;
  net-define)
    uuid=$(sed -n 's:.*<uuid>\(.*\)</uuid>.*:\1:p' "$1")
    name=$(sed -n 's:.*<name>\(.*\)</name>.*:\1:p' "$1")
    echo "$uuid" >"$S/nets/$name.uuid"; cp "$1" "$S/nets/$name.xml" ;;
  net-dumpxml) if [ "$1" = "--inactive" ]; then cat "$S/nets/$2.xml"; else cat "$S/nets/$1.xml"; fi ;;
  net-autostart) ;;
  net-start) touch "$S/netactive/$1" ;;
  net-destroy) rm -f "$S/netactive/$1" ;;
  net-undefine) rm -f "$S/nets/$1.uuid" "$S/nets/$1.xml" ;;
  net-list) for f in "$S"/netactive/*; do [ -e "$f" ] && basename "$f"; done; true ;;
  dominfo) [ -f "$S/domains/$1.uuid" ] ;;
  domuuid) cat "$S/domains/$1.uuid" ;;
  domstate)
    [ -f "$S/domains/$1.uuid" ] || exit 1
    if [ -f "$S/running/$1" ]; then echo running; else echo "shut off"; fi ;;
  define)
    name=$(sed -n 's:.*<name>\(.*\)</name>.*:\1:p' "$1")
    uuid=$(sed -n 's:.*<uuid>\(.*\)</uuid>.*:\1:p' "$1" | head -n1)
    echo "$uuid" >"$S/domains/$name.uuid" ;;
  start)
    [ -f "$S/running/$1" ] && { echo "error: domain is already active" >&2; exit 1; }
    touch "$S/running/$1" ;;
  destroy) rm -f "$S/running/$1" ;;
  undefine)
    nvram=0; name=""
    for a in "$@"; do if [ "$a" = "--nvram" ]; then nvram=1; else name="$a"; fi; done
    rm -f "$S/domains/$name.uuid"
    if [ "$nvram" = 1 ]; then rm -f "@{MOCK_NVRAM_DIR:?}/@{name}_VARS.fd"; fi ;;
  *) exit 0 ;;
esac
'''.replace("@{", "$" + "{")


@pytest.fixture
def mock_lab(repo_root: Path, tmp_path: Path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    state = tmp_path / "mockstate"
    state.mkdir()
    virsh = bindir / "virsh"
    virsh.write_text(MOCK_VIRSH, encoding="utf-8")
    virsh.chmod(virsh.stat().st_mode | stat.S_IEXEC)
    disk_dir = tmp_path / "disks"
    nvram_dir = tmp_path / "nvram"
    cfg = yaml.safe_load((repo_root / "config" / "nodes.yml").read_text(encoding="utf-8"))
    cfg["paths"]["disk_dir"] = str(disk_dir)
    cfg["paths"]["nvram_dir"] = str(nvram_dir)
    cfg_path = tmp_path / "nodes.yml"
    cfg_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    out = tmp_path / "generated"
    env = dict(
        os.environ,
        PATH=f"{bindir}:{os.environ['PATH']}",
        MOCK_STATE=str(state),
        MOCK_NVRAM_DIR=str(nvram_dir),
        PYTHON_BIN=PY,
        CONFIG_FILE=str(cfg_path),
    )
    # Stub BMC launchers so tests never start a real sushy-emulator or container.
    for tool in ("podman", "sushy-emulator"):
        stub = bindir / tool
        stub.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

    def run(script: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(repo_root / "scripts" / script), "--output-dir", str(out), *args],
            env=env, capture_output=True, text=True, check=False,
        )

    return {"run": run, "state": state, "out": out, "disks": disk_dir, "nvram": nvram_dir, "env": env}


def test_lab_up_twice_with_start_is_idempotent(mock_lab) -> None:
    r1 = mock_lab["run"]("lab-up.sh", "--start-vms", "--no-sushy")
    assert r1.returncode == 0, r1.stderr
    r2 = mock_lab["run"]("lab-up.sh", "--start-vms", "--no-sushy")
    assert r2.returncode == 0, r2.stderr + r2.stdout
    assert "already running" in r2.stdout
    assert "already matches" in r2.stdout


def test_lab_up_applies_network_mode_switch(mock_lab) -> None:
    assert mock_lab["run"]("lab-up.sh", "--no-sushy").returncode == 0
    net_xml = mock_lab["state"] / "nets" / "ocp-pxe.xml"
    assert "forward" not in net_xml.read_text(encoding="utf-8")
    r = mock_lab["run"]("lab-up.sh", "--no-sushy", "--network-mode", "nat")
    assert r.returncode == 0, r.stderr
    assert "<forward mode='nat'/>" in net_xml.read_text(encoding="utf-8")


def test_lab_up_refuses_foreign_domain_with_same_name(mock_lab) -> None:
    doms = mock_lab["state"] / "domains"
    doms.mkdir()
    (doms / "control-1.uuid").write_text("99999999-9999-4999-8999-999999999999\n", encoding="utf-8")
    r = mock_lab["run"]("lab-up.sh", "--no-sushy")
    assert r.returncode != 0
    assert "does not belong to this lab" in r.stderr
    assert (doms / "control-1.uuid").read_text(encoding="utf-8").startswith("99999999")


def test_reset_preserves_recorded_network_mode_and_bind(mock_lab) -> None:
    assert mock_lab["run"]("lab-up.sh", "--no-sushy", "--network-mode", "nat").returncode == 0
    opts = (mock_lab["out"] / ".lab-options.json").read_text(encoding="utf-8")
    assert '"network_mode": "nat"' in opts
    r = mock_lab["run"]("lab-reset.sh")
    assert r.returncode == 0, r.stderr
    assert "<forward mode='nat'/>" in (
        mock_lab["out"] / "libvirt" / "network-ocp-pxe.xml"
    ).read_text(encoding="utf-8")


def test_reset_removes_secboot_nvram_copies(mock_lab) -> None:
    assert mock_lab["run"]("lab-up.sh", "--no-sushy").returncode == 0
    nv = mock_lab["nvram"]
    nv.mkdir(exist_ok=True)
    for suffix in ("_VARS.fd", "_VARS.secboot.fd", "_VARS.nosecboot.fd"):
        (nv / f"control-0{suffix}").write_text("x", encoding="utf-8")
    (nv / "other-vm_VARS.fd").write_text("keep", encoding="utf-8")
    r = mock_lab["run"]("lab-reset.sh")
    assert r.returncode == 0, r.stderr
    assert not list(nv.glob("control-0_VARS*.fd"))
    assert (nv / "other-vm_VARS.fd").exists()


def test_lab_down_does_not_kill_unrelated_sushy(mock_lab, repo_root: Path) -> None:
    decoy = subprocess.Popen(
        ["bash", "-c", "exec -a 'sushy-emulator --config /other/project.conf' sleep 30"]
    )
    try:
        r = mock_lab["run"]("lab-down.sh")
        assert r.returncode == 0, r.stderr
        assert decoy.poll() is None, "lab-down killed an unrelated sushy-emulator"
    finally:
        decoy.terminate()
        decoy.wait()
    text = (repo_root / "scripts" / "lab-down.sh").read_text(encoding="utf-8")
    assert "pkill" not in text


# --- R2-S1: reset keeps the recorded boot modes ---------------------------------

def _boot_modes(out: Path) -> dict[str, str]:
    import json

    return json.loads((out / ".lab-options.json").read_text(encoding="utf-8"))["boot_modes"]


def _is_bios_domain(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return "pflash" not in text and "<loader" not in text


def test_bios_lab_stays_bios_across_lab_reset(mock_lab) -> None:
    r = mock_lab["run"]("lab-up.sh", "--no-sushy", "--boot-mode", "bios")
    assert r.returncode == 0, r.stderr
    assert set(_boot_modes(mock_lab["out"]).values()) == {"bios"}
    r = mock_lab["run"]("lab-reset.sh")
    assert r.returncode == 0, r.stderr
    assert set(_boot_modes(mock_lab["out"]).values()) == {"bios"}
    for dom in (mock_lab["out"] / "libvirt" / "domains").glob("*.xml"):
        assert _is_bios_domain(dom), dom
    # An explicit override still wins.
    r = mock_lab["run"]("lab-reset.sh", "--boot-mode", "uefi")
    assert r.returncode == 0, r.stderr
    assert set(_boot_modes(mock_lab["out"]).values()) == {"uefi"}


def test_bios_lab_stays_bios_across_make_reset(mock_lab, repo_root: Path, tmp_path: Path) -> None:
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    env = dict(mock_lab["env"])
    out = mock_lab["out"]
    base = ["make", "-C", str(repo_root), f"OUTPUT_DIR={out}", f"CONFIG={env['CONFIG_FILE']}", f"PYTHON={PY}"]
    r = subprocess.run([*base, "up", "BOOT_MODE=bios"], env=env, capture_output=True, text=True, check=False)
    # make up starts sushy via stubs; it must succeed.
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(_boot_modes(out).values()) == {"bios"}, r.stdout + r.stderr
    r = subprocess.run([*base, "reset"], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(_boot_modes(out).values()) == {"bios"}
    for dom in (out / "libvirt" / "domains").glob("*.xml"):
        assert _is_bios_domain(dom), dom
    r = subprocess.run([*base, "up"], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(_boot_modes(out).values()) == {"bios"}
    r = subprocess.run([*base, "status"], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0
    assert "boot=bios" in r.stdout and "boot=uefi" not in r.stdout


# --- R2-S2: PID file must match this lab's sushy config -------------------------

def _start_fake_sushy(bindir: Path, config: str) -> subprocess.Popen:
    exe = bindir / "fake-sushy" / "sushy-emulator"
    exe.parent.mkdir(exist_ok=True)
    if not exe.exists():
        shutil.copy(sys.executable, exe)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    # A binary named sushy-emulator that ignores its arguments and stays alive.
    return subprocess.Popen([str(exe), "-c", "import time; time.sleep(60)", "--config", config])


def _pidfile(out: Path) -> Path:
    return out / "state" / "sushy-emulator.pid"


def test_stale_pid_of_other_sushy_is_not_killed_by_lab_down(mock_lab, tmp_path: Path) -> None:
    out = mock_lab["out"]
    assert mock_lab["run"]("lab-up.sh", "--no-sushy").returncode == 0
    decoy = _start_fake_sushy(tmp_path / "bin", "/other/project.conf")
    try:
        _pidfile(out).parent.mkdir(parents=True, exist_ok=True)
        _pidfile(out).write_text(f"{decoy.pid}\n", encoding="utf-8")
        r = mock_lab["run"]("lab-down.sh")
        assert r.returncode == 0, r.stderr
        assert decoy.poll() is None, "lab-down killed another project's sushy-emulator"
    finally:
        decoy.terminate()
        decoy.wait()


def test_stale_pid_of_other_sushy_does_not_skip_lab_bmc_start(mock_lab, tmp_path: Path) -> None:
    out = mock_lab["out"]
    bindir = tmp_path / "bin"
    started = tmp_path / "sushy-started.log"
    stub = bindir / "sushy-emulator"
    stub.write_text(f"#!/usr/bin/env bash\necho \"$*\" >>'{started}'\n", encoding="utf-8")
    decoy = _start_fake_sushy(bindir, "/other/project.conf")
    try:
        _pidfile(out).parent.mkdir(parents=True, exist_ok=True)
        _pidfile(out).write_text(f"{decoy.pid}\n", encoding="utf-8")
        r = mock_lab["run"]("lab-up.sh")
        assert r.returncode == 0, r.stderr
        assert "already running" not in r.stdout
        assert started.exists(), "lab-up skipped starting the lab BMC"
        assert decoy.poll() is None
    finally:
        decoy.terminate()
        decoy.wait()


def test_lab_pid_with_own_config_is_recognised_and_stopped(mock_lab, tmp_path: Path) -> None:
    out = mock_lab["out"]
    assert mock_lab["run"]("lab-up.sh", "--no-sushy").returncode == 0
    own = _start_fake_sushy(tmp_path / "bin", str(out / "sushy" / "sushy-emulator.conf"))
    try:
        _pidfile(out).parent.mkdir(parents=True, exist_ok=True)
        _pidfile(out).write_text(f"{own.pid}\n", encoding="utf-8")
        r = mock_lab["run"]("lab-status.sh")
        assert f"pid {own.pid}" in r.stdout, r.stdout
        r = mock_lab["run"]("lab-down.sh")
        assert r.returncode == 0, r.stderr
        own.wait(timeout=5)
    finally:
        if own.poll() is None:
            own.terminate()
            own.wait()


def test_pid_reuse_detected_by_start_time(mock_lab, tmp_path: Path) -> None:
    out = mock_lab["out"]
    assert mock_lab["run"]("lab-up.sh", "--no-sushy").returncode == 0
    own = _start_fake_sushy(tmp_path / "bin", str(out / "sushy" / "sushy-emulator.conf"))
    try:
        _pidfile(out).parent.mkdir(parents=True, exist_ok=True)
        # Same config path, but a start time that does not match: PID was reused.
        _pidfile(out).write_text(f"{own.pid} 1\n", encoding="utf-8")
        r = mock_lab["run"]("lab-down.sh")
        assert r.returncode == 0, r.stderr
        assert own.poll() is None
    finally:
        own.terminate()
        own.wait()
