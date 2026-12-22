#!/usr/bin/env bash
set -euo pipefail

DRY_RUN=0
PYTHON_BIN="${PYTHON_BIN:-python3}"

usage() {
  cat <<'EOF'
Usage: check-prereqs.sh [--dry-run]

Checks host prerequisites for ocp-virtual-metal-lab:
  - Python 3 with PyYAML and Jinja2
  - QEMU/KVM and libvirt (virsh, qemu-img)
  - OVMF UEFI firmware
  - sushy-emulator or podman
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

missing=0

check_bin() {
  local bin_name="$1"
  local label="$2"
  if command -v "${bin_name}" >/dev/null 2>&1; then
    printf '[ok]      %s (%s)
' "${label}" "$(command -v "${bin_name}")"
  else
    printf '[missing] %s (%s not in PATH)
' "${label}" "${bin_name}"
    missing=$((missing + 1))
  fi
}

echo "=== ocp-virtual-metal-lab prerequisite check ==="
check_bin "${PYTHON_BIN}" "Python 3"

if command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  if "${PYTHON_BIN}" -c "import yaml, jinja2" >/dev/null 2>&1; then
    echo "[ok]      Python modules: PyYAML, Jinja2"
  else
    echo "[missing] Python modules: PyYAML and/or Jinja2"
    missing=$((missing + 1))
  fi
fi

check_bin "virsh" "libvirt CLI"
check_bin "qemu-img" "QEMU disk image utility"

if [[ -e /dev/kvm ]]; then
  echo "[ok]      KVM acceleration (/dev/kvm present)"
else
  echo "[warn]    /dev/kvm not present (nested virt or non-KVM host)"
fi

# OVMF pairs: (code, vars). Report which pair is installed and whether it
# matches config/nodes.yml, so UEFI domains do not fail later at virsh define.
ovmf_found=0
for pair in \
  "/usr/share/edk2/ovmf/OVMF_CODE.fd|/usr/share/edk2/ovmf/OVMF_VARS.fd" \
  "/usr/share/OVMF/OVMF_CODE_4M.fd|/usr/share/OVMF/OVMF_VARS_4M.fd" \
  "/usr/share/OVMF/OVMF_CODE.fd|/usr/share/OVMF/OVMF_VARS.fd" \
  "/usr/share/edk2/x64/OVMF_CODE.4m.fd|/usr/share/edk2/x64/OVMF_VARS.4m.fd"; do
  ovmf_code="${pair%%|*}"
  ovmf_vars="${pair##*|}"
  if [[ -f "${ovmf_code}" && -f "${ovmf_vars}" ]]; then
    echo "[ok]      OVMF UEFI firmware (${ovmf_code}, ${ovmf_vars})"
    echo "          config/nodes.yml paths (ovmf_auto: true selects this automatically):"
    echo "            ovmf_code: ${ovmf_code}"
    echo "            ovmf_vars: ${ovmf_vars}"
    ovmf_found=1
    break
  elif [[ -f "${ovmf_code}" ]]; then
    echo "[warn]    ${ovmf_code} exists but its VARS template ${ovmf_vars} is missing"
  fi
done
if [[ "${ovmf_found}" -eq 0 ]]; then
  echo "[missing] OVMF UEFI firmware (install edk2-ovmf / ovmf); only needed for boot_mode: uefi"
  missing=$((missing + 1))
fi

if command -v sushy-emulator >/dev/null 2>&1; then
  echo "[ok]      sushy-emulator ($(command -v sushy-emulator))"
elif command -v podman >/dev/null 2>&1; then
  echo "[ok]      podman ($(command -v podman)) — can run sushy-emulator container"
else
  echo "[missing] sushy-emulator or podman (required for Redfish Virtual BMC)"
  missing=$((missing + 1))
fi

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] Prerequisite check completed (missing=${missing}; exiting 0 in dry-run mode)."
  exit 0
fi

if [[ "${missing}" -gt 0 ]]; then
  echo "Prerequisite check failed (${missing} missing). See README.md for package install commands." >&2
  exit 1
fi

echo "All prerequisites satisfied."
