#!/usr/bin/env bash
# Prove the ops scripts work, locally, against the running Docker stack.
#
# Usage:   test_scripts.sh [-h|--help]      (or: make test-scripts)
#
# Needs the stack up (make up). No AWS is ever contacted: a fake "aws" program
# is placed FIRST on PATH inside a temp directory and records what it receives.
# What it does to your stack:
#   - READS the real Grafana volume (read-only mount) to build a backup
#   - STOPS the app container once, then lets healthcheck.sh --heal restart it
#   - restores only into a throwaway scratch volume, never the real one
#   - cleanup.sh runs in --dry-run mode only
# The app container is started again on exit even if a step fails.
# Exit code: 0 = all checks passed, 1 = a check failed, 2 = usage error.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
LOG_TAG="test_scripts"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

PASSED=0
FAILED=0
APP_STOPPED=false
SCRATCH_VOLUME="infrapulse_test_restore_$$"
HOLDER="infrapulse_test_holder_$$"
OUT=""
RC=0

# --- tiny test framework ------------------------------------------------------
section() { printf '\n=== %s ===\n' "$*"; }
pass() { PASSED=$((PASSED + 1)); printf '  PASS  %s\n' "$*"; }
fail() { FAILED=$((FAILED + 1)); printf '  FAIL  %s\n' "$*"; }
# expect "description" command args...  -> PASS if the command succeeds, else FAIL.
expect() {
  local desc="$1"
  shift
  if "$@" >/dev/null 2>&1; then pass "${desc}"; else fail "${desc}"; fi
}
# Run a command, keep its output and exit code in OUT/RC, show the output indented.
run() {
  RC=0
  OUT="$("$@" 2>&1)" || RC=$?
  printf '      | %s\n' "${OUT//$'\n'/$'\n'      | }"
  printf '      (exit code %s)\n' "${RC}"
}
# Small conditions that can be passed to expect.
rc_is() { [[ "${RC}" -eq "$1" ]]; }
out_has() { grep -q -- "$1" <<<"${OUT}"; }
eq() { [[ "$1" == "$2" ]]; }
non_empty() { [[ -n "$1" ]]; }
app_ok() { curl -fsS --max-time 3 -o /dev/null http://127.0.0.1:8000/health; }

# Runs on every exit (see lib/common.sh): leave the stack the way we found it.
on_exit() {
  docker rm -f "${HOLDER}" >/dev/null 2>&1 || true
  docker volume rm "${SCRATCH_VOLUME}" >/dev/null 2>&1 || true
  if [[ "${APP_STOPPED}" == true ]]; then
    printf '\n[cleanup] starting the app container again\n'
    docker compose --project-directory "${ROOT}" start app >/dev/null || true
  fi
}

# --- fake programs ------------------------------------------------------------
# Fake aws: records every call and stores "uploaded" files in a local folder that
# stands in for S3. Supports only what our scripts use: s3 cp (both ways), s3 ls.
write_aws_stub() {
  cat >"$1" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
printf 'aws %s\n' "$*" >>"${STUB_LOG}"
[[ "${1:-}" == s3 ]] || { echo "aws stub: unsupported command: $*" >&2; exit 1; }
case "${2:-}" in
  cp)
    src="$3"; dst="$4"
    if [[ "${dst}" == s3://* ]]; then
      mkdir -p "${FAKE_S3_ROOT}/$(dirname -- "${dst#s3://}")"
      cp -- "${src}" "${FAKE_S3_ROOT}/${dst#s3://}"
    else
      cp -- "${FAKE_S3_ROOT}/${src#s3://}" "${dst}"
    fi
    ;;
  ls)
    dir="${FAKE_S3_ROOT}/${3#s3://}"
    [[ -d "${dir}" ]] || exit 0
    for f in "${dir}"*; do
      [[ -f "${f}" ]] && printf '2026-01-01 00:00:00 %10d %s\n' "$(stat -c %s "${f}")" "$(basename -- "${f}")"
    done
    ;;
  *) echo "aws stub: unsupported s3 subcommand: $2" >&2; exit 1 ;;
esac
STUB
  chmod +x "$1"
}

# Fake docker for the cooldown test only: records the call, does nothing else,
# so that test can never restart the real app.
write_docker_stub() {
  cat >"$1" <<'STUB'
#!/usr/bin/env bash
printf 'docker %s\n' "$*" >>"${FAKE_DOCKER_LOG}"
exit 0
STUB
  chmod +x "$1"
}

preconditions() {
  require_cmd docker curl tar grep flock
  app_ok || die "the app is not answering on :8000. Start the stack first: make up"
  docker volume inspect infrapulse_grafana-data >/dev/null 2>&1 || die "volume infrapulse_grafana-data not found. Start the stack first: make up"
  docker image inspect alpine:3.22 >/dev/null 2>&1 || { info "pulling alpine:3.22 (one time)"; docker pull -q alpine:3.22 >/dev/null; }
}

main() {
  case "${1:-}" in
    -h | --help) usage; exit 0 ;;
    "") ;;
    *) usage_error "unknown argument: $1" ;;
  esac
  install_cleanup_trap
  preconditions
  make_temp_dir
  local tmp="${TEMP_DIR}"

  # --- environment: nothing here can reach real AWS ----------------------------
  mkdir -p "${tmp}/bin" "${tmp}/fakebin" "${tmp}/s3" "${tmp}/backups"
  while read -r var; do unset "${var}"; done < <(env | grep -o '^AWS_[A-Za-z_]*' || true)
  export AWS_CONFIG_FILE=/dev/null AWS_SHARED_CREDENTIALS_FILE=/dev/null
  export STUB_LOG="${tmp}/aws_calls.log" FAKE_S3_ROOT="${tmp}/s3" FAKE_DOCKER_LOG="${tmp}/docker_calls.log"
  : >"${STUB_LOG}"
  : >"${FAKE_DOCKER_LOG}"
  write_aws_stub "${tmp}/bin/aws"
  write_docker_stub "${tmp}/fakebin/docker"
  export PATH="${tmp}/bin:${PATH}"
  # Common settings for every script under test.
  export INFRAPULSE_ENV_FILE=/dev/null INFRAPULSE_DIR="${ROOT}" BACKUP_DIR="${tmp}/backups"
  export BACKUP_BUCKET=infrapulse-test-bucket

  section "0. Setup: the fake aws is first on PATH"
  expect "aws resolves to the stub (${tmp}/bin/aws)" eq "$(command -v aws)" "${tmp}/bin/aws"

  # ------------------------------------------------------------------------------
  section "1. backup.sh against the real Grafana volume (upload goes to the stub)"
  run "${SCRIPT_DIR}/backup.sh"
  expect "backup exits 0" rc_is 0
  local want='^aws s3 cp .*/infrapulse-backup-[0-9]{8}T[0-9]{6}Z\.tar\.gz s3://infrapulse-test-bucket/backups/infrapulse-backup-[0-9]{8}T[0-9]{6}Z\.tar\.gz --only-show-errors$'
  expect "stub received: aws s3 cp <archive> s3://infrapulse-test-bucket/backups/<name>" grep -Eq "${want}" "${STUB_LOG}"
  local uploaded
  uploaded="$(find "${tmp}/s3/infrapulse-test-bucket/backups" -name 'infrapulse-backup-*.tar.gz' | head -n 1)"
  expect "archive landed in the fake bucket at the right key" non_empty "${uploaded}"
  expect "uploaded archive is a valid tar.gz (tar -tzf)" tar -tzf "${uploaded}"
  expect "archive contains grafana-data/grafana.db" bash -c "tar -tzf '${uploaded}' | grep -qx 'grafana-data/grafana.db'"
  expect "archive contains monitoring/prometheus.yml" bash -c "tar -tzf '${uploaded}' | grep -qx 'monitoring/prometheus.yml'"
  expect "archive does NOT contain any .env file" bash -c "! tar -tzf '${uploaded}' | grep -Eq '(^|/)\\.env\$'"
  expect "local archive deleted after upload" eq "$(find "${tmp}/backups" \( -name '*.tar.gz' -o -name '*.partial' \) | wc -l)" "0"

  section "2. backup.sh --dry-run (no upload)"
  local calls_before
  calls_before="$(wc -l <"${STUB_LOG}")"
  run "${SCRIPT_DIR}/backup.sh" --dry-run
  expect "dry-run exits 0" rc_is 0
  expect "dry-run says the upload was skipped" out_has "upload skipped"
  expect "stub received no new calls" eq "$(wc -l <"${STUB_LOG}")" "${calls_before}"
  local kept
  kept="$(find "${tmp}/backups" -name 'infrapulse-backup-*.tar.gz' | head -n 1)"
  expect "dry-run archive kept locally" non_empty "${kept}"
  expect "dry-run archive is a valid tar.gz" tar -tzf "${kept}"
  rm -f -- "${tmp}"/backups/*.tar.gz

  # ------------------------------------------------------------------------------
  section "3. healthcheck.sh on the healthy stack"
  run env INFRAPULSE_STATE_DIR="${tmp}/state0" "${SCRIPT_DIR}/healthcheck.sh"
  expect "healthy stack: exit 0" rc_is 0
  expect "five checks, all OK" eq "$(grep -c '\[CHECK\] OK' <<<"${OUT}")" "5"
  run env DISK_THRESHOLD=1 INFRAPULSE_STATE_DIR="${tmp}/state0" "${SCRIPT_DIR}/healthcheck.sh"
  expect "threshold of 1% makes the run exit 1" rc_is 1
  expect "...with the disk check reported as FAIL" out_has '\[CHECK\] FAIL disk'

  section "4. cooldown: a broken app must not be restarted in a loop (fake docker, dead URL)"
  export DOCKER_BIN="${tmp}/fakebin/docker"
  run env APP_URL=http://127.0.0.1:9 HEAL_WAIT_SECONDS=2 INFRAPULSE_STATE_DIR="${tmp}/state1" "${SCRIPT_DIR}/healthcheck.sh" --heal
  expect "run 1: app still failing, exit 1" rc_is 1
  expect "run 1 restarted the app once" eq "$(grep -c 'restart app' "${FAKE_DOCKER_LOG}")" "1"
  run env APP_URL=http://127.0.0.1:9 HEAL_WAIT_SECONDS=2 INFRAPULSE_STATE_DIR="${tmp}/state1" "${SCRIPT_DIR}/healthcheck.sh" --heal
  expect "run 2 (inside 5 minutes) did NOT restart again" eq "$(grep -c 'restart app' "${FAKE_DOCKER_LOG}")" "1"
  expect "run 2 logged the cooldown" out_has "cooldown"
  unset DOCKER_BIN

  section "5. self-healing the real app: stop it, then healthcheck.sh --heal"
  docker compose --project-directory "${ROOT}" stop app >/dev/null
  APP_STOPPED=true
  expect "the app really is down" bash -c '! curl -fsS --max-time 3 -o /dev/null http://127.0.0.1:8000/health'
  run env INFRAPULSE_STATE_DIR="${tmp}/state2" "${SCRIPT_DIR}/healthcheck.sh"
  expect "without --heal: exit 1" rc_is 1
  expect "without --heal: app reported FAIL" out_has '\[CHECK\] FAIL app'
  run env INFRAPULSE_STATE_DIR="${tmp}/state2" "${SCRIPT_DIR}/healthcheck.sh" --heal
  expect "--heal: exit 0 after recovery" rc_is 0
  expect "log shows the restart" out_has "docker compose restart app"
  expect "log shows the recovery" out_has "app recovered"
  expect "app answers /health again" app_ok
  app_ok && APP_STOPPED=false

  # ------------------------------------------------------------------------------
  section "6. cleanup.sh: dry-run only, and no way to touch volumes"
  local images_before images_after
  images_before="$(docker image ls -q | sort | md5sum)"
  run "${SCRIPT_DIR}/cleanup.sh" --dry-run --max-age-hours 1
  expect "dry-run exits 0" rc_is 0
  expect "dry-run says DRY RUN" out_has "DRY RUN"
  images_after="$(docker image ls -q | sort | md5sum)"
  expect "image list identical before and after" eq "${images_before}" "${images_after}"
  run "${SCRIPT_DIR}/cleanup.sh"
  expect "without --yes or --dry-run it refuses (exit 2)" rc_is 2
  # Looks at executable lines only (comments and log messages may use these words).
  expect "cleanup.sh runs no docker volume/system/container/network command" bash -c "! grep -vE '^[[:space:]]*#' '${SCRIPT_DIR}/cleanup.sh' | grep -Eq 'DOCKER_BIN}\" (volume|system|container|network)|--volumes'"

  # ------------------------------------------------------------------------------
  section "7. restore.sh: safety gates, then a real round trip into a scratch volume"
  run "${SCRIPT_DIR}/restore.sh" --backup latest
  expect "without --yes it refuses (exit 2)" rc_is 2
  expect "...with a clear message" out_has "refusing to restore without --yes"
  run "${SCRIPT_DIR}/restore.sh" --list
  expect "--list shows the backup uploaded in step 1" out_has "infrapulse-backup-"
  run "${SCRIPT_DIR}/restore.sh" --backup latest --dry-run
  expect "--dry-run exits 0" rc_is 0
  expect "--dry-run changes nothing" out_has "Nothing was changed"

  docker volume create "${SCRATCH_VOLUME}" >/dev/null
  docker run -d --name "${HOLDER}" -v "${SCRATCH_VOLUME}:/x" alpine:3.22 sleep 120 >/dev/null
  run env GRAFANA_VOLUME="${SCRATCH_VOLUME}" "${SCRIPT_DIR}/restore.sh" --backup latest --yes
  expect "refuses (exit 1) while a container is using the volume" rc_is 1
  expect "...telling the user to stop Grafana first" out_has "Stop Grafana first"
  docker rm -f "${HOLDER}" >/dev/null

  run env GRAFANA_VOLUME="${SCRATCH_VOLUME}" "${SCRIPT_DIR}/restore.sh" --backup latest --yes
  expect "restore into the scratch volume exits 0" rc_is 0
  expect "restored volume contains grafana.db" docker run --rm -v "${SCRATCH_VOLUME}:/r:ro" alpine:3.22 test -s /r/grafana.db
  local newest expected restored
  newest="$(find "${tmp}/s3/infrapulse-test-bucket/backups" -name 'infrapulse-backup-*.tar.gz' | sort | tail -n 1)"
  expected="$(tar -tzf "${newest}" | grep -c '^grafana-data/.')"
  restored="$(docker run --rm -v "${SCRATCH_VOLUME}:/r:ro" alpine:3.22 sh -c 'find /r -mindepth 1 | wc -l')"
  expect "restored ${restored} entries, same as the archive (${expected})" eq "${expected}" "${restored}"
  expect "current volume was saved before wiping" non_empty "$(find "${tmp}/backups" -name 'pre-restore-*.tar.gz' | head -n 1)"

  # ------------------------------------------------------------------------------
  section "8. the stack is still running"
  run env INFRAPULSE_STATE_DIR="${tmp}/state3" "${SCRIPT_DIR}/healthcheck.sh"
  expect "final healthcheck: all OK" rc_is 0
  docker compose --project-directory "${ROOT}" ps --format '      | {{.Name}}: {{.Status}}'

  printf '\n=== RESULT: %s passed, %s failed ===\n' "${PASSED}" "${FAILED}"
  ((FAILED == 0)) || exit 1
}

main "$@"
