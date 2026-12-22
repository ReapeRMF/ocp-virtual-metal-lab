#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${REPO_ROOT}/config/nodes.yml"
OUTPUT_DIR="${REPO_ROOT}/generated"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
PROFILE=""
BOOT_MODE=""
NETWORK_MODE=""
SUSHY_BIND=""
NO_SUSHY=0
START_VMS=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-up.sh [options]

Renders lab definitions, defines and starts the isolated ocp-pxe libvirt
network, creates qcow2 node disks, defines the 3 virtual bare-metal domains,
and optionally starts sushy-emulator.

Options:
  --dry-run                Print commands without modifying libvirt or disks
  --profile PROFILE        Sizing profile: lightweight | ocp-full
  --boot-mode MODE         Firmware mode: uefi | bios
  --network-mode MODE      Network mode: isolated | nat
  --sushy-bind IP          sushy-emulator listen IP (e.g. 192.0.2.1 or 127.0.0.1)
  --output-dir DIR         Output directory for rendered artifacts
  --no-sushy               Skip starting sushy-emulator
  --start-vms              Power on VMs immediately after defining them
  -h, --help               Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --boot-mode) BOOT_MODE="$2"; shift 2 ;;
    --network-mode) NETWORK_MODE="$2"; shift 2 ;;
    --sushy-bind) SUSHY_BIND="$2"; shift 2 ;;
    --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
    --no-sushy) NO_SUSHY=1; shift ;;
    --start-vms) START_VMS=1; shift ;;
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

render_args=(
  "${REPO_ROOT}/scripts/render-lab.py"
  --config "${CONFIG_FILE}"
  --output-dir "${OUTPUT_DIR}"
)
[[ -n "${PROFILE}" ]] && render_args+=(--profile "${PROFILE}")
[[ -n "${BOOT_MODE}" ]] && render_args+=(--boot-mode "${BOOT_MODE}")
[[ -n "${NETWORK_MODE}" ]] && render_args+=(--network-mode "${NETWORK_MODE}")
[[ -n "${SUSHY_BIND}" ]] && render_args+=(--sushy-bind "${SUSHY_BIND}")

echo "==> Rendering lab artifacts into ${OUTPUT_DIR}"
"${PYTHON_BIN}" "${render_args[@]}"

mapfile -t lab_meta < <("${PYTHON_BIN}" - "${OUTPUT_DIR}/inventory/ocp-metal-ui-inventory.json" "${CONFIG_FILE}" <<'PY'
import json, sys, yaml
inv = json.load(open(sys.argv[1], encoding="utf-8"))
cfg = yaml.safe_load(open(sys.argv[2], encoding="utf-8"))
print(inv["network"]["name"])
print(cfg["paths"]["disk_dir"])
print(cfg["paths"]["nvram_dir"])
for node in inv["nodes"]:
    print(f"NODE:{node['name']}:{node['hardware']['disk_gib']}")
PY
)

NET_NAME="${lab_meta[0]}"
DISK_DIR="${lab_meta[1]}"
NVRAM_DIR="${lab_meta[2]}"

echo "==> Ensuring libvirt network '${NET_NAME}' is defined and active"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  run_cmd virsh --connect "${LIBVIRT_URI}" net-define "${OUTPUT_DIR}/libvirt/network-${NET_NAME}.xml"
  run_cmd virsh --connect "${LIBVIRT_URI}" net-autostart "${NET_NAME}"
  run_cmd virsh --connect "${LIBVIRT_URI}" net-start "${NET_NAME}"
else
  if ! virsh --connect "${LIBVIRT_URI}" net-info "${NET_NAME}" >/dev/null 2>&1; then
    virsh --connect "${LIBVIRT_URI}" net-define "${OUTPUT_DIR}/libvirt/network-${NET_NAME}.xml"
  fi
  virsh --connect "${LIBVIRT_URI}" net-autostart "${NET_NAME}" >/dev/null
  if ! virsh --connect "${LIBVIRT_URI}" net-list --name | grep -qx "${NET_NAME}"; then
    virsh --connect "${LIBVIRT_URI}" net-start "${NET_NAME}"
  fi
fi

echo "==> Preparing storage directories and virtual bare-metal nodes"
run_cmd mkdir -p "${DISK_DIR}" "${NVRAM_DIR}"

for entry in "${lab_meta[@]:3}"; do
  IFS=':' read -r _tag node_name disk_gib <<< "${entry}"
  disk_path="${DISK_DIR}/${node_name}.qcow2"
  domain_xml="${OUTPUT_DIR}/libvirt/domains/${node_name}.xml"

  if [[ "${DRY_RUN}" -eq 1 || ! -f "${disk_path}" ]]; then
    run_cmd qemu-img create -f qcow2 "${disk_path}" "${disk_gib}G"
  else
    echo "    Disk already exists: ${disk_path} (use lab-reset.sh to wipe)"
  fi

  run_cmd virsh --connect "${LIBVIRT_URI}" define "${domain_xml}"

  if [[ "${START_VMS}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" start "${node_name}"
  fi
done

if [[ "${NO_SUSHY}" -eq 0 ]]; then
  echo "==> Starting sushy-emulator Redfish Virtual BMC"
  if command -v sushy-emulator >/dev/null 2>&1; then
    run_cmd sushy-emulator --config "${OUTPUT_DIR}/sushy/sushy-emulator.conf" &
    echo "    sushy-emulator launched in background."
  elif command -v podman >/dev/null 2>&1 || [[ "${DRY_RUN}" -eq 1 ]]; then
    if [[ "${DRY_RUN}" -eq 1 ]]; then
      "${REPO_ROOT}/sushy/run-sushy-podman.sh" --dry-run --config "${OUTPUT_DIR}/sushy/sushy-emulator.conf"
    else
      "${REPO_ROOT}/sushy/run-sushy-podman.sh" --config "${OUTPUT_DIR}/sushy/sushy-emulator.conf"
    fi
  else
    echo "WARN: Neither sushy-emulator nor podman found; skipping Redfish BMC startup." >&2
  fi
fi

echo "==> Lab up complete. Inventory written to ${OUTPUT_DIR}/inventory/ocp-metal-ui-inventory.json"
