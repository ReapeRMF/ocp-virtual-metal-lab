#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${REPO_ROOT}/config/nodes.yml"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
CONTAINER_NAME="${SUSHY_CONTAINER_NAME:-ocp-virtual-metal-lab-sushy}"
PURGE=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-down.sh [--purge] [--dry-run]

Stops and undefines the virtual bare-metal domains and stops sushy-emulator.
With --purge, also destroys/undefines the ocp-pxe libvirt network and removes
node qcow2 disks and UEFI NVRAM files.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

run_cmd() {
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '
'
  else
    "$@"
  fi
}

mapfile -t lab_meta < <("${PYTHON_BIN}" - "${CONFIG_FILE}" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
print(cfg["network"]["name"])
print(cfg["paths"]["disk_dir"])
print(cfg["paths"]["nvram_dir"])
for node in cfg["nodes"]:
    print(node["name"])
PY
)

NET_NAME="${lab_meta[0]}"
DISK_DIR="${lab_meta[1]}"
NVRAM_DIR="${lab_meta[2]}"

echo "==> Stopping sushy-emulator (if running)"
if command -v podman >/dev/null 2>&1 || [[ "${DRY_RUN}" -eq 1 ]]; then
  run_cmd podman rm -f "${CONTAINER_NAME}" 2>/dev/null || true
fi
if pgrep -f "sushy-emulator" >/dev/null 2>&1; then
  run_cmd pkill -f "sushy-emulator" || true
fi

echo "==> Stopping and undefining virtual bare-metal domains"
for node_name in "${lab_meta[@]:3}"; do
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" destroy "${node_name}"
    run_cmd virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}"
  else
    if virsh --connect "${LIBVIRT_URI}" dominfo "${node_name}" >/dev/null 2>&1; then
      virsh --connect "${LIBVIRT_URI}" destroy "${node_name}" 2>/dev/null || true
      virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}" 2>/dev/null         || virsh --connect "${LIBVIRT_URI}" undefine "${node_name}"
    fi
  fi

  if [[ "${PURGE}" -eq 1 ]]; then
    run_cmd rm -f "${DISK_DIR}/${node_name}.qcow2" "${NVRAM_DIR}/${node_name}_VARS.fd"
  fi
done

if [[ "${PURGE}" -eq 1 ]]; then
  echo "==> Purging libvirt network '${NET_NAME}'"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" net-destroy "${NET_NAME}"
    run_cmd virsh --connect "${LIBVIRT_URI}" net-undefine "${NET_NAME}"
  else
    if virsh --connect "${LIBVIRT_URI}" net-info "${NET_NAME}" >/dev/null 2>&1; then
      virsh --connect "${LIBVIRT_URI}" net-destroy "${NET_NAME}" 2>/dev/null || true
      virsh --connect "${LIBVIRT_URI}" net-undefine "${NET_NAME}"
    fi
  fi
fi

echo "==> Lab teardown complete."
