#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PYTHON_BIN="${PYTHON_BIN:-python3}"
CONFIG_FILE="${REPO_ROOT}/config/nodes.yml"
OUTPUT_DIR="${REPO_ROOT}/generated"
LIBVIRT_URI="${LIBVIRT_URI:-qemu:///system}"
BOOT_MODE=""
PROFILE=""
START_VMS=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-reset.sh [--dry-run] [--boot-mode uefi|bios] [--profile lightweight|ocp-full] [--start]

Wipes all virtual node qcow2 disks and UEFI NVRAM files, re-renders domain XML
in PXE-first boot order, and re-defines the domains so they are ready for a
fresh PXE discovery or OpenShift install run.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --boot-mode) BOOT_MODE="$2"; shift 2 ;;
    --profile) PROFILE="$2"; shift 2 ;;
    --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
    --start) START_VMS=1; shift ;;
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

echo "==> Re-rendering domain definitions in PXE-ready state"
"${PYTHON_BIN}" "${render_args[@]}"

mapfile -t lab_meta < <("${PYTHON_BIN}" - "${OUTPUT_DIR}/inventory/ocp-metal-ui-inventory.json" "${CONFIG_FILE}" <<'PY'
import json, sys, yaml
inv = json.load(open(sys.argv[1], encoding="utf-8"))
cfg = yaml.safe_load(open(sys.argv[2], encoding="utf-8"))
print(cfg["paths"]["disk_dir"])
print(cfg["paths"]["nvram_dir"])
for node in inv["nodes"]:
    print(f"{node['name']}:{node['hardware']['disk_gib']}")
PY
)

DISK_DIR="${lab_meta[0]}"
NVRAM_DIR="${lab_meta[1]}"

for entry in "${lab_meta[@]:2}"; do
  IFS=':' read -r node_name disk_gib <<< "${entry}"
  disk_path="${DISK_DIR}/${node_name}.qcow2"
  nvram_path="${NVRAM_DIR}/${node_name}_VARS.fd"
  domain_xml="${OUTPUT_DIR}/libvirt/domains/${node_name}.xml"

  echo "==> Resetting node '${node_name}' (wipe disk + NVRAM + PXE-first define)"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" destroy "${node_name}"
    run_cmd virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}"
  else
    if virsh --connect "${LIBVIRT_URI}" dominfo "${node_name}" >/dev/null 2>&1; then
      virsh --connect "${LIBVIRT_URI}" destroy "${node_name}" 2>/dev/null || true
      virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}" 2>/dev/null         || virsh --connect "${LIBVIRT_URI}" undefine "${node_name}"
    fi
  fi

  run_cmd rm -f "${disk_path}" "${nvram_path}"
  run_cmd mkdir -p "${DISK_DIR}" "${NVRAM_DIR}"
  run_cmd qemu-img create -f qcow2 "${disk_path}" "${disk_gib}G"
  run_cmd virsh --connect "${LIBVIRT_URI}" define "${domain_xml}"

  if [[ "${START_VMS}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" start "${node_name}"
  fi
done

echo "==> All nodes reset to clean PXE-ready state."
