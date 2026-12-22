#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

IMAGE="${SUSHY_IMAGE:-localhost/ocp-virtual-metal-lab-sushy:latest}"
CONTAINER_NAME="${SUSHY_CONTAINER_NAME:-ocp-virtual-metal-lab-sushy}"
CONFIG_FILE="${SUSHY_CONFIG_FILE:-${REPO_ROOT}/generated/sushy/sushy-emulator.conf}"
LIBVIRT_SOCK="${LIBVIRT_SOCK:-/var/run/libvirt/libvirt-sock}"
# Optional: run as an unprivileged uid:gid, e.g. SUSHY_USER=107:107 (gid must reach the socket).
SUSHY_USER="${SUSHY_USER:-}"
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: run-sushy-podman.sh [--dry-run] [--config PATH] [--image IMAGE]

Starts sushy-emulator in a Podman container using host networking so it can
bind 127.0.0.1:8000 (or the lab bridge address) and reach the host libvirtd
socket. The image is never pulled (--pull=never); build or load it first.
If the rendered config enables Basic Auth, the htpasswd file it names is
mounted read-only at the same path inside the container.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    --config)
      if [[ $# -lt 2 ]]; then echo "ERROR: --config requires a value" >&2; exit 2; fi
      CONFIG_FILE="$2"; shift 2 ;;
    --image)
      if [[ $# -lt 2 ]]; then echo "ERROR: --image requires a value" >&2; exit 2; fi
      IMAGE="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

run_cmd() {
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

# Read SUSHY_EMULATOR_AUTH_FILE from the rendered config (None when auth is off).
AUTH_FILE=""
if [[ -f "${CONFIG_FILE}" ]]; then
  AUTH_FILE="$(sed -n "s/^SUSHY_EMULATOR_AUTH_FILE = ['\"]\(.*\)['\"]$/\1/p" "${CONFIG_FILE}" | head -n1)"
fi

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
  if ! podman image exists "${IMAGE}"; then
    echo "ERROR: image ${IMAGE} not found locally. Build it (sushy/Containerfile.sushy) or" >&2
    echo "       load it with 'podman load'. Refusing to pull from a registry." >&2
    exit 1
  fi
  if [[ -n "${AUTH_FILE}" && ! -f "${AUTH_FILE}" ]]; then
    echo "ERROR: auth is enabled but htpasswd file ${AUTH_FILE} does not exist." >&2
    exit 1
  fi
fi

run_args=(
  run -d
  --pull=never
  --name "${CONTAINER_NAME}"
  --network host
  --security-opt no-new-privileges
  -v "${CONFIG_FILE}:/etc/sushy-emulator/sushy-emulator.conf:ro,z"
  # Read-write: power and boot control change domain state through libvirt.
  -v "${LIBVIRT_SOCK}:/var/run/libvirt/libvirt-sock"
)
if [[ -n "${AUTH_FILE}" ]]; then
  run_args+=(-v "${AUTH_FILE}:${AUTH_FILE}:ro,z")
fi
if [[ -n "${SUSHY_USER}" ]]; then
  run_args+=(--user "${SUSHY_USER}" --group-add keep-groups)
fi
run_args+=("${IMAGE}" --config /etc/sushy-emulator/sushy-emulator.conf)

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] podman rm -f ${CONTAINER_NAME} (if it exists)"
else
  podman rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
fi
run_cmd podman "${run_args[@]}"

if [[ "${DRY_RUN}" -eq 1 ]]; then
  echo "[dry-run] would start sushy-emulator container (${CONTAINER_NAME})."
else
  echo "sushy-emulator container (${CONTAINER_NAME}) started."
fi
