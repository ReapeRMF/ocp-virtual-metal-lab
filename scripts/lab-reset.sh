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
PROFILE=""
BOOT_MODE=""
NETWORK_MODE=""
SUSHY_BIND=""
START_VMS=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-reset.sh [options]

Wipes all virtual node qcow2 disks and UEFI NVRAM files (including sushy-tools
<name>_VARS.secboot.fd / .nosecboot.fd copies), re-renders domain XML in
PXE-first boot order, and re-defines the domains so they are ready for a fresh
PXE discovery or OpenShift install run.

Unless overridden, the profile, network mode, and sushy bind address recorded by
the last render (generated/.lab-options.json) are reused.

Options:
  --dry-run            Print commands without modifying libvirt, disks, or generated/
  --config FILE        Lab configuration (default: config/nodes.yml; env CONFIG_FILE)
  --profile PROFILE    Sizing profile: lightweight | ocp-full
  --boot-mode MODE     Firmware mode: uefi | bios
  --network-mode MODE  Network mode: isolated | nat
  --sushy-bind IP      sushy-emulator listen IP
  --output-dir DIR     Output directory for rendered artifacts
  --start              Power on nodes after reset
  -h, --help           Show this help
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --config) require_value "$1" "$#"; CONFIG_FILE="$2"; shift 2 ;;
    --profile) require_value "$1" "$#"; PROFILE="$2"; shift 2 ;;
    --boot-mode) require_value "$1" "$#"; BOOT_MODE="$2"; shift 2 ;;
    --network-mode) require_value "$1" "$#"; NETWORK_MODE="$2"; shift 2 ;;
    --sushy-bind) require_value "$1" "$#"; SUSHY_BIND="$2"; shift 2 ;;
    --output-dir) require_value "$1" "$#"; OUTPUT_DIR="$2"; shift 2 ;;
    --start) START_VMS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

REUSE_BOOT_MODES=1
lab_reuse_recorded_options
lab_load_meta

echo "==> Re-rendering domain definitions in PXE-ready state (profile=${LAB_PROFILE}, network=${LAB_NET_MODE}, sushy=${SUSHY_IP})"
lab_render

have_virsh=0
command -v virsh >/dev/null 2>&1 && have_virsh=1

for entry in "${LAB_NODES[@]}"; do
  IFS='|' read -r node_name node_uuid boot_mode disk_gib <<<"${entry}"
  disk_path="${DISK_DIR}/${node_name}.qcow2"
  domain_xml="${RENDER_DIR}/libvirt/domains/${node_name}.xml"

  echo "==> Resetting node '${node_name}' (wipe disk + NVRAM + PXE-first define)"
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] refuse if domain '${node_name}' exists with a UUID other than ${node_uuid}"
    run_cmd virsh --connect "${LIBVIRT_URI}" destroy "${node_name}"
    run_cmd virsh --connect "${LIBVIRT_URI}" undefine --nvram "${node_name}"
    run_cmd rm -f "${disk_path}"
    print_remove_nvram "${node_name}"
  else
    if [[ "${have_virsh}" -ne 1 ]]; then
      echo "ERROR: virsh not found in PATH" >&2
      exit 1
    fi
    assert_domain_owned "${node_name}" "${node_uuid}"
    undefine_domain "${node_name}" "${boot_mode}"
    rm -f "${disk_path}"
    remove_nvram "${node_name}"
  fi

  run_cmd mkdir -p "${DISK_DIR}"
  run_cmd qemu-img create -f qcow2 "${disk_path}" "${disk_gib}G"
  run_cmd virsh --connect "${LIBVIRT_URI}" define "${domain_xml}"

  if [[ "${START_VMS}" -eq 1 ]]; then
    run_cmd virsh --connect "${LIBVIRT_URI}" start "${node_name}"
  fi
done

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "==> Dry run complete (no changes made)."
else
  echo "==> All nodes reset to clean PXE-ready state."
fi
