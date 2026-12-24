#!/usr/bin/env bash
# Create the local sushy-tools Basic Auth htpasswd file without editing
# passwords into any committed file.
#
#   ./scripts/create-sushy-htpasswd.sh [--output FILE] [--user NAME] [--force]
#
# Username: --user, else SUSHY_AUTH_USER, else prompted (read -r -p).
# Password: SUSHY_AUTH_PASSWORD, else prompted twice without echo (read -r -s).
# Without a terminal and without those values, the script stops with an error.
# The password is never passed on the command line and never printed.
#
# Hash format: bcrypt ($2b$) via python3-bcrypt or htpasswd -B when available,
# otherwise SHA-512 crypt ($6$) from openssl. The file is written mode 0640.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"

OUTPUT="${REPO_ROOT}/sushy/htpasswd"
USER_NAME="${SUSHY_AUTH_USER:-}"
FORCE=false

usage() {
  cat <<'EOF'
Usage: create-sushy-htpasswd.sh [OPTIONS]

Create the local htpasswd file for sushy-tools HTTP Basic Auth.

Options:
  --output FILE   Where to write the htpasswd file (default: sushy/htpasswd,
                  which .gitignore excludes)
  --user NAME     BMC username (else SUSHY_AUTH_USER, else prompt)
  --force         Overwrite an existing output file
  -h, --help      Show this help

Password: SUSHY_AUTH_PASSWORD if set, otherwise prompted twice without echo.
EOF
}

die() {
  echo "ERROR: $*" >&2
  exit 1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --output)
      [[ $# -ge 2 ]] || die "--output requires a value"
      OUTPUT="$2"
      shift 2
      ;;
    --user)
      [[ $# -ge 2 ]] || die "--user requires a value"
      USER_NAME="$2"
      shift 2
      ;;
    --force)
      FORCE=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -e "${OUTPUT}" && "${FORCE}" != "true" ]]; then
  die "${OUTPUT} already exists. Use --force to replace it."
fi

have_tty=false
if [[ -t 0 ]]; then
  have_tty=true
fi

if [[ -z "${USER_NAME}" ]]; then
  if [[ "${have_tty}" != "true" ]]; then
    die "no BMC username: set SUSHY_AUTH_USER or --user (stdin is not a terminal, so it cannot be prompted)"
  fi
  read -r -p "sushy BMC username: " USER_NAME
fi
[[ -n "${USER_NAME}" ]] || die "BMC username is empty"
if [[ "${USER_NAME}" == *:* || "${USER_NAME}" =~ [[:space:]] ]]; then
  die "BMC username must not contain ':' or whitespace"
fi

PASSWORD="${SUSHY_AUTH_PASSWORD:-}"
if [[ -z "${PASSWORD}" ]]; then
  if [[ "${have_tty}" != "true" ]]; then
    die "no BMC password: set SUSHY_AUTH_PASSWORD (stdin is not a terminal, so it cannot be prompted)"
  fi
  read -r -s -p "sushy BMC password: " PASSWORD
  echo
  read -r -s -p "Again: " PASSWORD_AGAIN
  echo
  if [[ "${PASSWORD}" != "${PASSWORD_AGAIN}" ]]; then
    die "the two password entries differ; nothing written"
  fi
  unset PASSWORD_AGAIN
fi
[[ -n "${PASSWORD}" ]] || die "BMC password is empty"

hash_password() {
  if python3 -c 'import bcrypt' >/dev/null 2>&1; then
    SUSHY_HASH_PW="${PASSWORD}" python3 -c '
import bcrypt, os
pw = os.environ["SUSHY_HASH_PW"].encode()
print(bcrypt.hashpw(pw, bcrypt.gensalt()).decode())
'
  elif command -v htpasswd >/dev/null 2>&1; then
    printf '%s\n' "${PASSWORD}" | htpasswd -niB "${USER_NAME}" | cut -d: -f2-
  elif command -v openssl >/dev/null 2>&1; then
    printf '%s' "${PASSWORD}" | openssl passwd -6 -stdin
  else
    die "need python3-bcrypt, htpasswd (httpd-tools), or openssl to hash the password"
  fi
}

HASH="$(hash_password)"
unset PASSWORD
[[ -n "${HASH}" ]] || die "password hashing failed"

umask 0027
tmp="${OUTPUT}.tmp.$$"
trap 'rm -f -- "${tmp}"' EXIT
printf '%s:%s\n' "${USER_NAME}" "${HASH}" >"${tmp}"
chmod 0640 "${tmp}"
mv -f -- "${tmp}" "${OUTPUT}"
trap - EXIT
echo "Wrote ${OUTPUT} (mode 0640) for user ${USER_NAME}."
echo "Point sushy.auth_file at it (or copy it to /etc/sushy-emulator/htpasswd), then run: make render"
