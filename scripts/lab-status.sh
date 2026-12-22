#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-lab.sh
source "${SCRIPT_DIR}/lib-lab.sh"
# shellcheck disable=SC2034  # option variables are read by lib-lab.sh

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${CONFIG_FILE:-${REPO_ROOT}/config/nodes.yml}"
OUTPUT_DIR="${REPO_ROOT}/generated"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
PROFILE=""
BOOT_MODE=""
NETWORK_MODE=""
SUSHY_BIND=""
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-status.sh [--dry-run] [--config FILE] [--output-dir DIR]

Displays the current status of the ocp-pxe libvirt network, virtual bare-metal
domains, disk images, and sushy-emulator Redfish API endpoint. Read-only.
Uses the sushy bind address recorded by the last render when available.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --config) require_value "$1" "$#"; CONFIG_FILE="$2"; shift 2 ;;
    --output-dir) require_value "$1" "$#"; OUTPUT_DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

REUSE_BOOT_MODES=1
lab_reuse_recorded_options
lab_load_meta

echo "=== ocp-virtual-metal-lab status ==="
echo "Network: ${NET_NAME} (configured mode: ${LAB_NET_MODE})"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "  [dry-run] virsh --connect ${LIBVIRT_URI} net-info ${NET_NAME}"
elif command -v virsh >/dev/null 2>&1; then
  virsh_lab net-info "${NET_NAME}" 2>/dev/null || echo "  (not defined)"
else
  echo "  (virsh not installed)"
fi

echo ""
echo "Nodes:"
for entry in "${LAB_NODES[@]}"; do
  IFS='|' read -r node_name _uuid boot_mode _disk <<<"${entry}"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    state="dry-run"
    disk_state="dry-run"
  else
    if command -v virsh >/dev/null 2>&1; then
      state="$(virsh_lab domstate "${node_name}" 2>/dev/null || echo "not-defined")"
    else
      state="virsh-missing"
    fi
    if [[ -f "${DISK_DIR}/${node_name}.qcow2" ]]; then
      disk_state="present"
    else
      disk_state="missing"
    fi
  fi
  printf '  %-10s state=%-12s disk=%-8s boot=%s\n' \
    "${node_name}" "${state}" "${disk_state}" "${boot_mode}"
done

echo ""
echo "Redfish Virtual BMC (sushy-emulator): http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems"
if [[ "${DRY_RUN}" -eq 0 ]] && sushy_pid_alive; then
  echo "  process: running (pid ${SUSHY_PID})"
fi
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "  [dry-run] curl -s http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems"
elif command -v curl >/dev/null 2>&1; then
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems" || true)"
  case "${code}" in
    200) echo "  status: reachable" ;;
    401) echo "  status: reachable (authentication required)" ;;
    *) echo "  status: unreachable" ;;
  esac
else
  echo "  (curl not installed)"
fi
