#!/usr/bin/env bash
# Check the InfraPulse services and the host, optionally heal a broken app.
#
# Usage:   healthcheck.sh [--heal] [-h|--help]
#
#   --heal   if the app check fails, run "docker compose restart app", wait,
#            and re-check. At most one restart per COOLDOWN_SECONDS.
#
# Prints one line per check. Exit code: 0 = everything healthy (after healing,
# if it happened), 1 = at least one check still failing, 2 = usage error.
#
# Environment (all optional):
#   APP_URL=http://127.0.0.1:8000         PROMETHEUS_URL=http://127.0.0.1:9090
#   GRAFANA_URL=http://127.0.0.1:3000
#   DISK_THRESHOLD=85  (percent)          MEM_THRESHOLD=90  (percent)
#   DISK_PATH=/                           INFRAPULSE_DIR=/opt/infrapulse
#   COOLDOWN_SECONDS=300                  HEAL_WAIT_SECONDS=40
#   INFRAPULSE_STATE_DIR  where the last-restart time is kept
#   DOCKER_BIN=docker                     (override for tests)
#   Defaults can also be set in /etc/infrapulse/ops.env.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

HEAL=false
parse_args() {
  while (($#)); do
    case "$1" in
      --heal) HEAL=true ;;
      -h | --help) usage; exit 0 ;;
      *) usage_error "unknown argument: $1" ;;
    esac
    shift
  done
}

load_config() {
  load_env_file "${INFRAPULSE_ENV_FILE:-/etc/infrapulse/ops.env}"
  APP_URL="${APP_URL:-http://127.0.0.1:8000}"
  PROMETHEUS_URL="${PROMETHEUS_URL:-http://127.0.0.1:9090}"
  GRAFANA_URL="${GRAFANA_URL:-http://127.0.0.1:3000}"
  DISK_THRESHOLD="${DISK_THRESHOLD:-85}"
  MEM_THRESHOLD="${MEM_THRESHOLD:-90}"
  DISK_PATH="${DISK_PATH:-/}"
  INFRAPULSE_DIR="${INFRAPULSE_DIR:-/opt/infrapulse}"
  COOLDOWN_SECONDS="${COOLDOWN_SECONDS:-300}"
  HEAL_WAIT_SECONDS="${HEAL_WAIT_SECONDS:-40}"
  DOCKER_BIN="${DOCKER_BIN:-docker}"
  STATE_DIR="${INFRAPULSE_STATE_DIR:-${TMPDIR:-/tmp}/infrapulse-state-$(id -u)}"

  local name
  for name in DISK_THRESHOLD MEM_THRESHOLD COOLDOWN_SECONDS HEAL_WAIT_SECONDS; do
    is_uint "${!name}" || usage_error "${name} must be a whole number, got '${!name}'"
  done
  ((DISK_THRESHOLD >= 1 && DISK_THRESHOLD <= 100)) || usage_error "DISK_THRESHOLD must be 1-100"
  ((MEM_THRESHOLD >= 1 && MEM_THRESHOLD <= 100)) || usage_error "MEM_THRESHOLD must be 1-100"
}

# One result line per check, on stdout.
report() { printf '%s [CHECK] %-4s %-10s %s\n' "$(timestamp)" "$1" "$2" "$3"; }

# --- Individual checks: each returns 0 (healthy) or 1 (failing) -------------
check_http() {
  local name="$1" url="$2"
  if curl -fsS --max-time 5 -o /dev/null "${url}" 2>/dev/null; then
    report OK "${name}" "${url}"
  else
    report FAIL "${name}" "${url} not answering"
    return 1
  fi
}

check_disk() {
  local used
  used="$(df -P "${DISK_PATH}" | awk 'NR==2 {gsub("%", "", $5); print $5}')"
  if ((used < DISK_THRESHOLD)); then
    report OK disk "${used}% used on ${DISK_PATH} (limit ${DISK_THRESHOLD}%)"
  else
    report FAIL disk "${used}% used on ${DISK_PATH} (limit ${DISK_THRESHOLD}%)"
    return 1
  fi
}

check_memory() {
  # MemAvailable counts reclaimable cache, so it reflects real pressure.
  local used
  used="$(awk '/^MemTotal:/ {t=$2} /^MemAvailable:/ {a=$2} END {printf "%d", (t-a)*100/t}' /proc/meminfo)"
  if ((used < MEM_THRESHOLD)); then
    report OK memory "${used}% used (limit ${MEM_THRESHOLD}%)"
  else
    report FAIL memory "${used}% used (limit ${MEM_THRESHOLD}%)"
    return 1
  fi
}

check_app() { check_http app "${APP_URL}/health"; }

# Run every check even if an earlier one fails, so one run shows the full picture.
run_checks() {
  local failures=0
  check_app || failures=$((failures + 1))
  check_http prometheus "${PROMETHEUS_URL}/-/ready" || failures=$((failures + 1))
  check_http grafana "${GRAFANA_URL}/api/health" || failures=$((failures + 1))
  check_disk || failures=$((failures + 1))
  check_memory || failures=$((failures + 1))
  return "${failures}"
}

# --- Healing ----------------------------------------------------------------
# Returns 0 if a restart is allowed now, 1 if we are still inside the cooldown.
cooldown_ok() {
  local stamp="${STATE_DIR}/last_app_restart" last now
  [[ -f "${stamp}" ]] || return 0
  last="$(<"${stamp}")"
  is_uint "${last}" || return 0
  now="$(date +%s)"
  if ((now - last < COOLDOWN_SECONDS)); then
    warn "app restart skipped: last restart was $((now - last))s ago, cooldown is ${COOLDOWN_SECONDS}s"
    return 1
  fi
}

heal_app() {
  local compose_file="${INFRAPULSE_DIR}/docker-compose.yml" waited=0
  [[ -f "${compose_file}" ]] || die "cannot heal: ${compose_file} not found (set INFRAPULSE_DIR)"
  cooldown_ok || return 1

  mkdir -p "${STATE_DIR}"
  chmod 700 "${STATE_DIR}"
  # Record the attempt BEFORE restarting: even if the restart itself fails, the
  # cooldown still applies and a broken app cannot be restarted in a loop.
  date +%s >"${STATE_DIR}/last_app_restart"

  warn "app unhealthy, running: ${DOCKER_BIN} compose restart app"
  if ! "${DOCKER_BIN}" compose --project-directory "${INFRAPULSE_DIR}" restart app; then
    error "docker compose restart app failed"
    return 1
  fi

  while ((waited < HEAL_WAIT_SECONDS)); do
    sleep 2
    waited=$((waited + 2))
    if curl -fsS --max-time 5 -o /dev/null "${APP_URL}/health" 2>/dev/null; then
      info "app recovered ${waited}s after restart"
      return 0
    fi
  done
  error "app still unhealthy ${HEAL_WAIT_SECONDS}s after restart"
  return 1
}

main() {
  parse_args "$@"
  install_cleanup_trap
  load_config
  require_cmd curl df awk date
  [[ "${HEAL}" == true ]] && require_cmd "${DOCKER_BIN}"
  acquire_lock healthcheck

  local failures=0
  run_checks || failures=$?

  if [[ "${HEAL}" == true ]] && ! check_app >/dev/null; then
    # Only the app is healed. Prometheus/Grafana problems are reported, not auto-fixed.
    if heal_app; then
      # Re-run the app line so the log shows the final state, and recount.
      check_app || true
      failures=$((failures - 1))
    fi
  fi

  if ((failures > 0)); then
    error "${failures} check(s) failing"
    exit 1
  fi
  info "all checks passed"
}

main "$@"
