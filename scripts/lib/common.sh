#!/usr/bin/env bash
# Shared helpers for the InfraPulse ops scripts. Source it, do not execute it:
#
#   SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
#   # shellcheck source=lib/common.sh
#   source "${SCRIPT_DIR}/lib/common.sh"
#
# Exit code convention used by every script:
#   0 = success, 1 = failure at run time, 2 = usage error (bad flag/argument).

# Name shown in every log line. Scripts may set LOG_TAG before sourcing.
LOG_TAG="${LOG_TAG:-$(basename -- "${0:-script}")}"

# --- Logging ----------------------------------------------------------------
# ISO-8601 UTC timestamps so logs from cron, Docker and AWS line up.
timestamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

_log() {
  local level="$1"
  shift
  printf '%s [%s] %s: %s\n' "$(timestamp)" "${level}" "${LOG_TAG}" "$*"
}

info() { _log INFO "$@"; }
# Warnings and errors go to stderr so they stay visible when stdout is piped.
warn() { _log WARN "$@" >&2; }
error() { _log ERROR "$@" >&2; }

# Log an error and stop with exit code 1 (run-time failure).
die() {
  error "$@"
  exit 1
}

# Log an error and stop with exit code 2 (the caller used the script wrongly).
usage_error() {
  error "$@"
  error "Run with --help for usage."
  exit 2
}

# --- Validation -------------------------------------------------------------
# Fail early, with a clear message, if a needed program is missing.
require_cmd() {
  local cmd
  for cmd in "$@"; do
    command -v "${cmd}" >/dev/null 2>&1 || die "required command not found: ${cmd}"
  done
}

# True if the argument is a non-negative whole number.
is_uint() { [[ "${1:-}" =~ ^[0-9]+$ ]]; }

# --- Config file ------------------------------------------------------------
# Load KEY=VALUE lines (for example /etc/infrapulse/ops.env written by Ansible).
# The file is parsed, never "sourced", so it cannot run code. Variables already
# set in the environment win, which lets tests and one-off runs override it.
load_env_file() {
  local file="$1" line key value
  [[ -r "${file}" ]] || return 0
  while IFS= read -r line || [[ -n "${line}" ]]; do
    [[ "${line}" =~ ^[[:space:]]*(#|$) ]] && continue
    [[ "${line}" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    key="${BASH_REMATCH[1]}"
    value="${BASH_REMATCH[2]}"
    if [[ -z "${!key+set}" ]]; then
      export "${key}=${value}"
    fi
  done <"${file}"
}

# --- Cleanup ----------------------------------------------------------------
# Paths registered here are removed when the script exits for ANY reason
# (success, error, Ctrl+C, kill), so temp files never pile up.
_CLEANUP_PATHS=()

register_cleanup() { _CLEANUP_PATHS+=("$@"); }

_run_cleanup() {
  local path
  for path in "${_CLEANUP_PATHS[@]}"; do
    [[ -n "${path}" ]] && rm -rf -- "${path}"
  done
}

# Runs on every exit: first removes registered paths, then calls on_exit() if the
# script defined one (use it for extra cleanup such as restarting a stopped service).
_exit_handler() {
  _run_cleanup
  if declare -F on_exit >/dev/null; then
    on_exit || true
  fi
}

# Call once near the top of a script, after sourcing this file.
install_cleanup_trap() {
  trap _exit_handler EXIT
  # Convert signals into a normal exit so the EXIT trap above still runs.
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

# Create a private temp directory that is removed automatically on exit.
# Sets the global TEMP_DIR (a variable, not output, so the trap registration
# happens in the caller's shell and not in a subshell).
make_temp_dir() {
  TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/infrapulse.XXXXXX")"
  register_cleanup "${TEMP_DIR}"
}

# --- Locking ----------------------------------------------------------------
# Use flock so cron never runs two copies of a script at once (for example a
# slow backup still running when the next one is due). The lock is held by an
# open file descriptor and is released by the kernel when the process ends,
# even after a crash, so a stale lock file can never block future runs.
# If another copy holds the lock we skip quietly with exit 0: that is not an
# error, the earlier run is simply still working.
acquire_lock() {
  local name="$1" lock_file
  lock_file="${LOCK_DIR:-${TMPDIR:-/tmp}}/infrapulse-${name}-$(id -u).lock"
  require_cmd flock
  exec {LOCK_FD}>"${lock_file}"
  if ! flock -n "${LOCK_FD}"; then
    warn "another '${name}' run is in progress (lock ${lock_file}); skipping this run"
    exit 0
  fi
}
