#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${REPO_ROOT}/config/nodes.yml"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-status.sh [--dry-run]

Displays the current status of the ocp-pxe libvirt network, virtual bare-metal
domains, disk images, and sushy-emulator Redfish API endpoint.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

mapfile -t lab_meta < <("${PYTHON_BIN}" - "${CONFIG_FILE}" <<'PY'
import sys, yaml
cfg = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
print(cfg["network"]["name"])
print(cfg["sushy"]["listen_ip"])
print(cfg["sushy"]["listen_port"])
print(cfg["paths"]["disk_dir"])
for node in cfg["nodes"]:
    print(f"{node['name']}|{node['mac']}|{node['ip']}|{node['uuid']}")
PY
)

NET_NAME="${lab_meta[0]}"
SUSHY_IP="${lab_meta[1]}"
SUSHY_PORT="${lab_meta[2]}"
DISK_DIR="${lab_meta[3]}"

echo "=== ocp-virtual-metal-lab status ==="
echo "Network: ${NET_NAME}"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "  [dry-run] virsh --connect ${LIBVIRT_URI} net-info ${NET_NAME}"
elif command -v virsh >/dev/null 2>&1; then
  virsh --connect "${LIBVIRT_URI}" net-info "${NET_NAME}" 2>/dev/null || echo "  (not defined)"
else
  echo "  (virsh not installed)"
fi

echo ""
echo "Nodes:"
for entry in "${lab_meta[@]:4}"; do
  IFS='|' read -r node_name node_mac node_ip node_uuid <<< "${entry}"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    state="dry-run"
    disk_state="dry-run"
  else
    if command -v virsh >/dev/null 2>&1; then
      state="$(virsh --connect "${LIBVIRT_URI}" domstate "${node_name}" 2>/dev/null || echo "not-defined")"
    else
      state="virsh-missing"
    fi
    if [[ -f "${DISK_DIR}/${node_name}.qcow2" ]]; then
      disk_state="present"
    else
      disk_state="missing"
    fi
  fi
  printf '  %-10s state=%-12s disk=%-8s mac=%s ip=%s uuid=%s
'     "${node_name}" "${state}" "${disk_state}" "${node_mac}" "${node_ip}" "${node_uuid}"
done

echo ""
echo "Redfish Virtual BMC (sushy-emulator): http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "  [dry-run] curl -sf http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems"
elif command -v curl >/dev/null 2>&1; then
  if curl -sf --max-time 2 "http://${SUSHY_IP}:${SUSHY_PORT}/redfish/v1/Systems" >/dev/null 2>&1; then
    echo "  status: reachable"
  else
    echo "  status: unreachable"
  fi
else
  echo "  (curl not installed)"
fi
