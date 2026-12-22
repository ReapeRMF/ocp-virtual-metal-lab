#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

IMAGE="${SUSHY_IMAGE:-localhost/ocp-virtual-metal-lab-sushy:latest}"
CONTAINER_NAME="${SUSHY_CONTAINER_NAME:-ocp-virtual-metal-lab-sushy}"
CONFIG_FILE="${SUSHY_CONFIG_FILE:-${REPO_ROOT}/generated/sushy/sushy-emulator.conf}"
LIBVIRT_SOCK="${LIBVIRT_SOCK:-/var/run/libvirt/libvirt-sock}"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: run-sushy-podman.sh [--dry-run] [--config PATH] [--image IMAGE]

Starts sushy-emulator in a rootful/socket-accessible Podman container using
host networking so it can bind to 192.0.2.1:8000 (or 127.0.0.1:8000) and
communicate with the host libvirtd socket.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --config)
      CONFIG_FILE="$2"
      shift 2
      ;;
    --image)
      IMAGE="$2"
      shift 2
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

if [[ "${DRY_RUN}" -eq 0 ]]; then
  if ! command -v podman >/dev/null 2>&1; then
    echo "ERROR: podman not found in PATH" >&2
    exit 1
  fi
  if [[ ! -f "${CONFIG_FILE}" ]]; then
    echo "ERROR: sushy config not found at ${CONFIG_FILE}; run 'make render' first." >&2
    exit 1
  fi
  if [[ ! -S "${LIBVIRT_SOCK}" ]]; then
    echo "ERROR: libvirt socket not found at ${LIBVIRT_SOCK}; is libvirtd running?" >&2
    exit 1
  fi
fi

run_cmd podman rm -f "${CONTAINER_NAME}" 2>/dev/null || true
run_cmd podman run -d   --name "${CONTAINER_NAME}"   --network host   --security-opt label=disable   -v "${CONFIG_FILE}:/etc/sushy-emulator/sushy-emulator.conf:ro"   -v "${LIBVIRT_SOCK}:/var/run/libvirt/libvirt-sock"   "${IMAGE}"   --config /etc/sushy-emulator/sushy-emulator.conf

echo "sushy-emulator container (${CONTAINER_NAME}) started."
