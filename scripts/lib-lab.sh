#!/usr/bin/env bash
# Shared helpers for the ocp-virtual-metal-lab lifecycle scripts.
# Source this file; it is not meant to be executed directly.
# shellcheck disable=SC2034  # variables set here are used by the sourcing scripts.

# Print a command instead of running it when DRY_RUN=1.
run_cmd() {
  if [[ "${DRY_RUN:-0}" -eq 1 ]]; then
    printf '[dry-run]'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

# Require a value for an option that takes an argument (N2).
require_value() {
  local opt="$1"
  local remaining="$2"
  if [[ "${remaining}" -lt 2 ]]; then
    echo "ERROR: ${opt} requires a value" >&2
    exit 2
  fi
}

virsh_lab() {
  virsh --connect "${LIBVIRT_URI}" "$@"
}

# Validate config and load resolved lab metadata WITHOUT writing files.
# Sets: LAB_PROFILE LAB_NET_MODE NET_NAME NET_UUID SUSHY_IP SUSHY_PORT
#       SUSHY_AUTH SUSHY_AUTH_FILE DISK_DIR NVRAM_DIR
#       LAB_NODES (array of "name|uuid|boot_mode|disk_gib")
lab_load_meta() {
  local -a args=(--config "${CONFIG_FILE}" --print-options)
  [[ -n "${PROFILE:-}" ]] && args+=(--profile "${PROFILE}")
  lab_boot_mode_args args
  [[ -n "${NETWORK_MODE:-}" ]] && args+=(--network-mode "${NETWORK_MODE}")
  [[ -n "${SUSHY_BIND:-}" ]] && args+=(--sushy-bind "${SUSHY_BIND}")

  local json
  if ! json="$("${PYTHON_BIN}" "${REPO_ROOT}/scripts/render-lab.py" "${args[@]}")"; then
    echo "ERROR: configuration validation failed (${CONFIG_FILE})" >&2
    exit 1
  fi

  local -a lines=()
  mapfile -t lines < <("${PYTHON_BIN}" -c '
import json, sys
d = json.load(sys.stdin)
for key in ("profile", "network_mode", "network_name", "network_uuid", "sushy_bind",
            "sushy_port", "sushy_auth_enabled", "sushy_auth_file", "disk_dir", "nvram_dir"):
    print(d[key])
for n in d["nodes"]:
    print("|".join([n["name"], n["uuid"], n["boot_mode"], str(n["disk_gib"])]))
' <<<"${json}")

  LAB_PROFILE="${lines[0]}"
  LAB_NET_MODE="${lines[1]}"
  NET_NAME="${lines[2]}"
  NET_UUID="${lines[3]}"
  SUSHY_IP="${lines[4]}"
  SUSHY_PORT="${lines[5]}"
  SUSHY_AUTH="${lines[6]}"
  SUSHY_AUTH_FILE="${lines[7]}"
  DISK_DIR="${lines[8]}"
  NVRAM_DIR="${lines[9]}"
  LAB_NODES=("${lines[@]:10}")
}

# For lab-reset / lab-down: reuse options recorded by the last render (S6),
# unless the caller passed an explicit override.
lab_reuse_recorded_options() {
  local opts="${OUTPUT_DIR}/.lab-options.json"
  [[ -f "${opts}" ]] || return 0
  local rec_profile rec_net rec_bind
  rec_profile="$("${PYTHON_BIN}" -c 'import json,sys; print(json.load(open(sys.argv[1]))["profile"])' "${opts}")"
  rec_net="$("${PYTHON_BIN}" -c 'import json,sys; print(json.load(open(sys.argv[1]))["network_mode"])' "${opts}")"
  rec_bind="$("${PYTHON_BIN}" -c 'import json,sys; print(json.load(open(sys.argv[1]))["sushy_bind"])' "${opts}")"
  if [[ -z "${PROFILE:-}" ]]; then PROFILE="${rec_profile}"; fi
  if [[ -z "${NETWORK_MODE:-}" ]]; then NETWORK_MODE="${rec_net}"; fi
  if [[ -z "${SUSHY_BIND:-}" ]]; then SUSHY_BIND="${rec_bind}"; fi
}

# Boot mode selection (R2-S1): an explicit BOOT_MODE wins; otherwise reuse the
# per-node boot modes recorded by the last render, so a BIOS lab stays BIOS.
lab_boot_mode_args() {
  local -n _args="$1"
  if [[ -n "${BOOT_MODE:-}" ]]; then
    _args+=(--boot-mode "${BOOT_MODE}")
  elif [[ "${REUSE_BOOT_MODES:-0}" -eq 1 && -f "${OUTPUT_DIR}/.lab-options.json" ]]; then
    _args+=(--boot-modes-from "${OUTPUT_DIR}/.lab-options.json")
  fi
}

# Render into OUTPUT_DIR, or into a temporary directory during --dry-run (S9).
lab_render() {
  local target="${OUTPUT_DIR}"
  local -a args=(--config "${CONFIG_FILE}")
  [[ -n "${PROFILE:-}" ]] && args+=(--profile "${PROFILE}")
  lab_boot_mode_args args
  [[ -n "${NETWORK_MODE:-}" ]] && args+=(--network-mode "${NETWORK_MODE}")
  [[ -n "${SUSHY_BIND:-}" ]] && args+=(--sushy-bind "${SUSHY_BIND}")

  if [[ "${DRY_RUN:-0}" -eq 1 ]]; then
    DRY_RENDER_DIR="$(mktemp -d)"
    trap 'rm -rf "${DRY_RENDER_DIR}"' EXIT
    target="${DRY_RENDER_DIR}"
    echo "[dry-run] render lab artifacts into temporary directory (nothing written to ${OUTPUT_DIR})"
  else
    echo "==> Rendering lab artifacts into ${OUTPUT_DIR}"
  fi
  "${PYTHON_BIN}" "${REPO_ROOT}/scripts/render-lab.py" "${args[@]}" --output-dir "${target}"
  RENDER_DIR="${target}"
}

domain_exists() {
  virsh_lab dominfo "$1" >/dev/null 2>&1
}

domain_uuid() {
  virsh_lab domuuid "$1" 2>/dev/null | tr -d '[:space:]'
}

# Refuse to touch a domain with a lab node name that belongs to something else (S5).
assert_domain_owned() {
  local name="$1" expected_uuid="$2" actual
  domain_exists "${name}" || return 0
  actual="$(domain_uuid "${name}")"
  if [[ "${actual}" != "${expected_uuid}" ]]; then
    echo "ERROR: domain '${name}' exists with UUID ${actual:-unknown}, expected lab UUID ${expected_uuid}." >&2
    echo "       It does not belong to this lab; refusing to modify it." >&2
    exit 1
  fi
}

network_exists() {
  virsh_lab net-info "$1" >/dev/null 2>&1
}

assert_network_owned() {
  local name="$1" expected_uuid="$2" actual
  network_exists "${name}" || return 0
  actual="$(virsh_lab net-uuid "${name}" 2>/dev/null | tr -d '[:space:]')"
  if [[ "${actual}" != "${expected_uuid}" ]]; then
    echo "ERROR: network '${name}' exists with UUID ${actual:-unknown}, expected lab UUID ${expected_uuid}." >&2
    echo "       It does not belong to this lab; refusing to modify it." >&2
    exit 1
  fi
}

# Stop and undefine a lab domain. For UEFI domains, never silently fall back to
# undefine without --nvram (S2); for BIOS domains there is no NVRAM.
undefine_domain() {
  local name="$1" boot_mode="$2"
  domain_exists "${name}" || return 0
  virsh_lab destroy "${name}" >/dev/null 2>&1 || true
  if virsh_lab undefine --nvram "${name}" >/dev/null 2>&1; then
    return 0
  fi
  if [[ "${boot_mode}" == "bios" ]]; then
    virsh_lab undefine "${name}"
    return 0
  fi
  echo "ERROR: 'virsh undefine --nvram ${name}' failed; not falling back, because that would" >&2
  echo "       leave the UEFI NVRAM behind. Fix the NVRAM permissions and retry." >&2
  virsh_lab undefine --nvram "${name}" || true
  exit 1
}

# Remove the NVRAM file and sushy-tools secure-boot variants (<name>_VARS*.fd) (S2).
remove_nvram() {
  local name="$1"
  local f
  shopt -s nullglob
  for f in "${NVRAM_DIR}/${name}_VARS"*.fd; do
    rm -f "${f}"
  done
  shopt -u nullglob
}

print_remove_nvram() {
  printf '[dry-run] rm -f %q\n' "${NVRAM_DIR}/${1}_VARS*.fd"
}

# --- sushy-emulator process tracking (S7, S8) ---------------------------------
sushy_pid_file() {
  printf '%s/state/sushy-emulator.pid' "${OUTPUT_DIR}"
}

# Process start time (field 22 of /proc/<pid>/stat), used to detect PID reuse.
proc_start_time() {
  local pid="$1" stat rest
  [[ -r "/proc/${pid}/stat" ]] || return 1
  stat="$(cat "/proc/${pid}/stat")" || return 1
  rest="${stat##*) }"
  # After "pid (comm) ", field 3 is index 0; starttime (field 22) is index 19.
  # shellcheck disable=SC2086
  set -- ${rest}
  [[ $# -ge 20 ]] || return 1
  printf '%s' "${20}"
}

sushy_config_path() {
  printf '%s/sushy/sushy-emulator.conf' "${OUTPUT_DIR}"
}

# Write "<pid> <starttime>" for the lab's sushy-emulator.
sushy_write_pid_file() {
  local pid="$1" start=""
  start="$(proc_start_time "${pid}" || true)"
  printf '%s %s\n' "${pid}" "${start}" >"$(sushy_pid_file)"
}

# True only if the PID file names a live process that is sushy-emulator running
# THIS lab's rendered config (exact --config path), with the recorded start time
# when one was stored (R2-S2). A stale PID reused by another project's
# sushy-emulator is never treated as ours.
sushy_pid_alive() {
  local pidfile pid recorded_start="" current_start="" conf arg prev="" matched=0
  local -a argv=()
  pidfile="$(sushy_pid_file)"
  [[ -f "${pidfile}" ]] || return 1
  read -r pid recorded_start <"${pidfile}" || return 1
  [[ "${pid}" =~ ^[0-9]+$ ]] || return 1
  kill -0 "${pid}" 2>/dev/null || return 1
  [[ -r "/proc/${pid}/cmdline" ]] || return 1

  mapfile -d '' -t argv <"/proc/${pid}/cmdline" || true
  conf="$(sushy_config_path)"
  for arg in "${argv[@]}"; do
    if [[ "${prev}" == "--config" && "${arg}" == "${conf}" ]]; then matched=1; fi
    if [[ "${arg}" == "--config=${conf}" ]]; then matched=1; fi
    prev="${arg}"
  done
  [[ "${matched}" -eq 1 ]] || return 1
  printf '%s\n' "${argv[@]}" | grep -q 'sushy-emulator' || return 1

  if [[ -n "${recorded_start}" ]]; then
    current_start="$(proc_start_time "${pid}" || true)"
    [[ "${current_start}" == "${recorded_start}" ]] || return 1
  fi
  SUSHY_PID="${pid}"
}
