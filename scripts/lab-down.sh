#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-lab.sh
# shellcheck disable=SC2034  # option variables are read by lib-lab.sh
source "${SCRIPT_DIR}/lib-lab.sh"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${CONFIG_FILE:-${REPO_ROOT}/config/nodes.yml}"
OUTPUT_DIR="${REPO_ROOT}/generated"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
CONTAINER_NAME="${SUSHY_CONTAINER_NAME:-ocp-virtual-metal-lab-sushy}"
PURGE=0
DRY_RUN=0
PROFILE=""
BOOT_MODE=""
NETWORK_MODE=""
SUSHY_BIND=""

usage() {
  cat <<'EOF'
Usage: lab-down.sh [--purge] [--dry-run] [--config FILE] [--output-dir DIR]

Stops and undefines the lab's virtual bare-metal domains and stops only this
lab's sushy-emulator (PID file, lab container, or systemd unit). Domains whose
UUID does not match the lab configuration are left alone.
With --purge, also destroys/undefines the ocp-pxe libvirt network and removes
node qcow2 disks and all UEFI NVRAM files (<name>_VARS*.fd).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --config) require_value "$1" "$#"; CONFIG_FILE="$2"; shift 2 ;;
    --output-dir) require_value "$1" "$#"; OUTPUT_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

lab_load_meta

echo "==> Stopping this lab's sushy-emulator (if running)"
pidfile="$(sushy_pid_file)"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] stop sushy-emulator recorded in ${pidfile} (if alive)"
elif sushy_pid_alive; then
  kill "${SUSHY_PID}" 2>/dev/null || true
  echo "    Stopped sushy-emulator pid ${SUSHY_PID}."
fi
[[ "${DRY_RUN}" -eq 1 ]] || rm -f "${pidfile}"

if command -v podman >/dev/null 2>&1; then
  if podman container exists "${CONTAINER_NAME}" >/dev/null 2>&1; then
    run_cmd podman rm -f "${CONTAINER_NAME}"
  fi
elif [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] podman rm -f ${CONTAINER_NAME} (if the container exists)"
fi

if command -v systemctl >/dev/null 2>&1; then
  if systemctl is-active --quiet ocp-virtual-metal-lab-sushy.service 2>/dev/null; then
    run_cmd systemctl stop ocp-virtual-metal-lab-sushy.service
  fi
fi

echo "==> Stopping and undefining virtual bare-metal domains"
have_virsh=0
command -v virsh >/dev/null 2>&1 && have_virsh=1

for entry in "${LAB_NODES[@]}"; do
  IFS='|' read -r node_name node_uuid boot_mode _disk_gib <<<"${entry}"

  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] if domain '${node_name}' exists with UUID ${node_uuid}:"
    run_cmd virsh --connect "${LIBVIRT_URI}" destroy "${node_name}"
    run_cmd virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}"
  elif [[ "${have_virsh}" -eq 1 ]] && domain_exists "${node_name}"; then
    actual="$(domain_uuid "${node_name}")"
    if [[ "${actual}" != "${node_uuid}" ]]; then
      echo "WARN: domain '${node_name}' has UUID ${actual:-unknown}, not lab UUID ${node_uuid}; skipping." >&2
      continue
    fi
    undefine_domain "${node_name}" "${boot_mode}"
  fi

  if [[ "${PURGE}" -eq 1 ]]; then
    run_cmd rm -f "${DISK_DIR}/${node_name}.qcow2"
    if [[ "${DRY_RUN}" -eq 1 ]]; then
      print_remove_nvram "${node_name}"
    else
      remove_nvram "${node_name}"
    fi
  fi
done

if [[ "${PURGE}" -eq 1 ]]; then
  echo "==> Purging libvirt network '${NET_NAME}'"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] if network '${NET_NAME}' exists with UUID ${NET_UUID}:"
    run_cmd virsh --connect "${LIBVIRT_URI}" net-destroy "${NET_NAME}"
    run_cmd virsh --connect "${LIBVIRT_URI}" net-undefine "${NET_NAME}"
  elif [[ "${have_virsh}" -eq 1 ]] && network_exists "${NET_NAME}"; then
    actual="$(virsh_lab net-uuid "${NET_NAME}" 2>/dev/null | tr -d '[:space:]')"
    if [[ "${actual}" != "${NET_UUID}" ]]; then
      echo "WARN: network '${NET_NAME}' has UUID ${actual:-unknown}, not lab UUID ${NET_UUID}; skipping." >&2
    else
      virsh_lab net-destroy "${NET_NAME}" >/dev/null 2>&1 || true
      virsh_lab net-undefine "${NET_NAME}"
    fi
  fi
fi

echo "==> Lab teardown complete."
