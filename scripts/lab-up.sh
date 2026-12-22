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
NO_SUSHY=0
START_VMS=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: lab-up.sh [options]

Renders lab definitions, defines and starts the isolated ocp-pxe libvirt
network, creates qcow2 node disks, defines the virtual bare-metal domains,
and optionally starts sushy-emulator. Safe to run repeatedly.

Options:
  --dry-run                Print commands without modifying libvirt, disks, or generated/
  --config FILE            Lab configuration (default: config/nodes.yml; env CONFIG_FILE)
  --profile PROFILE        Sizing profile: lightweight | ocp-full
  --boot-mode MODE         Firmware mode: uefi | bios
  --network-mode MODE      Network mode: isolated | nat
  --sushy-bind IP          sushy-emulator listen IP (default 127.0.0.1; 192.0.2.1 needs auth)
  --output-dir DIR         Output directory for rendered artifacts
  --no-sushy               Skip starting sushy-emulator
  --start-vms              Power on VMs that are not already running
  -h, --help               Show this help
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
    --no-sushy) NO_SUSHY=1; shift ;;
    --start-vms) START_VMS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# Keep the boot modes of an existing lab unless --boot-mode is given (R2-S1).
REUSE_BOOT_MODES=1
lab_load_meta
lab_render
NET_XML="${RENDER_DIR}/libvirt/network-${NET_NAME}.xml"

echo "==> Ensuring libvirt network '${NET_NAME}' is defined, current, and active"
if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] verify network '${NET_NAME}' UUID is ${NET_UUID} (refuse if another network owns the name)"
  echo "[dry-run] compare live network XML with rendered XML; redefine if mode/bridge/subnet changed"
  run_cmd virsh --connect "${LIBVIRT_URI}" net-define "${NET_XML}"
  run_cmd virsh --connect "${LIBVIRT_URI}" net-autostart "${NET_NAME}"
  run_cmd virsh --connect "${LIBVIRT_URI}" net-start "${NET_NAME}"
else
  if ! command -v virsh >/dev/null 2>&1; then
    echo "ERROR: virsh not found in PATH" >&2
    exit 1
  fi
  if network_exists "${NET_NAME}"; then
    assert_network_owned "${NET_NAME}" "${NET_UUID}"
    live_xml="$(virsh_lab net-dumpxml --inactive "${NET_NAME}" 2>/dev/null || virsh_lab net-dumpxml "${NET_NAME}")"
    want_xml="$(cat "${NET_XML}")"
    # Compare the parts this lab controls; libvirt adds defaults such as bridge MAC.
    drift=0
    live_bridge="$(sed -n "s/.*<bridge name='\([^']*\)'.*/\1/p" <<<"${live_xml}" | head -n1)"
    want_bridge="$(sed -n "s/.*<bridge name='\([^']*\)'.*/\1/p" <<<"${want_xml}" | head -n1)"
    live_fwd="$(sed -n "s/.*<forward mode='\([^']*\)'.*/\1/p" <<<"${live_xml}" | head -n1)"
    want_fwd="$(sed -n "s/.*<forward mode='\([^']*\)'.*/\1/p" <<<"${want_xml}" | head -n1)"
    live_ip="$(sed -n "s/.*<ip address='\([^']*\)' netmask='\([^']*\)'.*/\1\/\2/p" <<<"${live_xml}" | head -n1)"
    want_ip="$(sed -n "s/.*<ip address='\([^']*\)' netmask='\([^']*\)'.*/\1\/\2/p" <<<"${want_xml}" | head -n1)"
    [[ "${live_bridge}" == "${want_bridge}" ]] || drift=1
    [[ "${live_fwd}" == "${want_fwd}" ]] || drift=1
    [[ "${live_ip}" == "${want_ip}" ]] || drift=1
    if grep -q '<dhcp' <<<"${live_xml}"; then
      echo "WARN: live network '${NET_NAME}' has a <dhcp> block; redefining without it." >&2
      drift=1
    fi
    if [[ "${drift}" -eq 1 ]]; then
      echo "    Network '${NET_NAME}' differs from rendered definition (mode ${LAB_NET_MODE}); redefining."
      virsh_lab net-destroy "${NET_NAME}" >/dev/null 2>&1 || true
      virsh_lab net-undefine "${NET_NAME}"
      virsh_lab net-define "${NET_XML}"
    else
      echo "    Network '${NET_NAME}' already matches the rendered definition."
    fi
  else
    virsh_lab net-define "${NET_XML}"
  fi
  virsh_lab net-autostart "${NET_NAME}" >/dev/null
  if ! virsh_lab net-list --name | grep -qx "${NET_NAME}"; then
    virsh_lab net-start "${NET_NAME}"
  fi
fi

echo "==> Preparing storage directories and virtual bare-metal nodes"
run_cmd mkdir -p "${DISK_DIR}"
if grep -q "<nvram template='[^']*'>" "${RENDER_DIR}/libvirt/domains/"*.xml 2>/dev/null; then
  # Custom NVRAM directory: create it like libvirt's default (qemu-owned, labelled).
  run_cmd mkdir -p "${NVRAM_DIR}"
  if command -v restorecon >/dev/null 2>&1; then
    run_cmd restorecon -R "${NVRAM_DIR}"
  fi
fi

for entry in "${LAB_NODES[@]}"; do
  IFS='|' read -r node_name node_uuid boot_mode disk_gib <<<"${entry}"
  disk_path="${DISK_DIR}/${node_name}.qcow2"
  domain_xml="${RENDER_DIR}/libvirt/domains/${node_name}.xml"

  if [[ "${DRY_RUN}" -eq 1 ]]; then
    echo "[dry-run] verify domain '${node_name}' UUID is ${node_uuid} if it already exists"
    run_cmd qemu-img create -f qcow2 "${disk_path}" "${disk_gib}G"
    run_cmd virsh --connect "${LIBVIRT_URI}" define "${domain_xml}"
    if [[ "${START_VMS}" -eq 1 ]]; then
      echo "[dry-run] start '${node_name}' only if it is not already running"
    fi
    continue
  fi

  assert_domain_owned "${node_name}" "${node_uuid}"

  if [[ ! -f "${disk_path}" ]]; then
    qemu-img create -f qcow2 "${disk_path}" "${disk_gib}G"
  else
    echo "    Disk already exists: ${disk_path} (use lab-reset.sh to wipe)"
  fi

  virsh_lab define "${domain_xml}"

  if [[ "${START_VMS}" -eq 1 ]]; then
    state="$(virsh_lab domstate "${node_name}" 2>/dev/null || echo unknown)"
    if [[ "${state}" == "running" ]]; then
      echo "    '${node_name}' is already running."
    else
      virsh_lab start "${node_name}"
    fi
  fi
done

if [[ "${NO_SUSHY}" -eq 0 ]]; then
  echo "==> Ensuring sushy-emulator Redfish Virtual BMC is running"
  conf="${OUTPUT_DIR}/sushy/sushy-emulator.conf"
  pidfile="$(sushy_pid_file)"
  if [[ "${DRY_RUN}" -eq 0 ]] && sushy_pid_alive; then
    echo "    sushy-emulator already running (pid ${SUSHY_PID}); not starting another."
  elif command -v sushy-emulator >/dev/null 2>&1; then
    if [[ "${DRY_RUN}" -eq 1 ]]; then
      echo "[dry-run] start sushy-emulator unless ${pidfile} names a live process"
      run_cmd sushy-emulator --config "${conf}"
      echo "[dry-run] would start sushy-emulator (log: ${OUTPUT_DIR}/state/sushy-emulator.log)"
    else
      mkdir -p "${OUTPUT_DIR}/state"
      nohup sushy-emulator --config "${conf}" \
        >>"${OUTPUT_DIR}/state/sushy-emulator.log" 2>&1 </dev/null &
      sushy_write_pid_file "$!"
      echo "    sushy-emulator started (pid $!, log ${OUTPUT_DIR}/state/sushy-emulator.log)."
      echo "    For a managed service, install ${OUTPUT_DIR}/sushy/sushy-emulator.service instead."
    fi
  elif command -v podman >/dev/null 2>&1 || [[ "${DRY_RUN}" -eq 1 ]]; then
    podman_args=(--config "${conf}")
    [[ "${DRY_RUN}" -eq 1 ]] && podman_args+=(--dry-run)
    "${REPO_ROOT}/sushy/run-sushy-podman.sh" "${podman_args[@]}"
  else
    echo "WARN: Neither sushy-emulator nor podman found; skipping Redfish BMC startup." >&2
  fi
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "==> Dry run complete (no changes made)."
else
  echo "==> Lab up complete. Inventory written to ${OUTPUT_DIR}/inventory/ocp-metal-ui-inventory.json"
fi
