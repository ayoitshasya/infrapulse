#!/usr/bin/env bash
# List S3 backups, or restore one into the Grafana data volume.
#
# Usage:
#   restore.sh --list
#   restore.sh --backup NAME|latest --dry-run
#   restore.sh --backup NAME|latest --yes [--stop-grafana]
#
#   --list           show the backups available in S3
#   --backup NAME    backup file name (infrapulse-backup-<UTC time>.tar.gz) or "latest"
#   --yes            REQUIRED for a real restore: it REPLACES everything in the volume
#   --dry-run        download and verify the backup and show the plan; change nothing
#   --stop-grafana   stop the Grafana container first and start it again afterwards.
#                    Without it, the script refuses if Grafana is still running:
#                    stop it yourself with "docker compose stop grafana".
#
# Before wiping, the current volume is saved to BACKUP_DIR/pre-restore-<time>.tar.gz.
# Only the Grafana volume is restored; monitoring/ in the archive is not applied
# (that config lives in git).
# Exit code: 0 = ok, 1 = failure, 2 = usage error (including a missing --yes).
#
# Environment: BACKUP_BUCKET (required), BACKUP_PREFIX=backups,
#   GRAFANA_VOLUME=infrapulse_grafana-data, INFRAPULSE_DIR=/opt/infrapulse,
#   BACKUP_DIR, ALPINE_IMAGE=alpine:3.22, DOCKER_BIN=docker, AWS_BIN=aws.
#   Defaults can also be set in /etc/infrapulse/ops.env.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

LIST=false
BACKUP_NAME=""
ASSUME_YES=false
DRY_RUN=false
STOP_GRAFANA=false

parse_args() {
  while (($#)); do
    case "$1" in
      --list) LIST=true ;;
      --backup)
        (($# >= 2)) || usage_error "--backup needs a value"
        BACKUP_NAME="$2"
        shift
        ;;
      --yes) ASSUME_YES=true ;;
      --dry-run) DRY_RUN=true ;;
      --stop-grafana) STOP_GRAFANA=true ;;
      -h | --help) usage; exit 0 ;;
      *) usage_error "unknown argument: $1" ;;
    esac
    shift
  done

  if [[ "${LIST}" == false && -z "${BACKUP_NAME}" ]]; then
    usage_error "choose --list or --backup NAME|latest"
  fi
  if [[ -n "${BACKUP_NAME}" && "${BACKUP_NAME}" != latest ]]; then
    [[ "${BACKUP_NAME}" =~ ^infrapulse-backup-[0-9]{8}T[0-9]{6}Z\.tar\.gz$ ]] || usage_error "invalid backup name: ${BACKUP_NAME}"
  fi
  # The safety gate: a destructive restore must be asked for explicitly.
  if [[ -n "${BACKUP_NAME}" && "${DRY_RUN}" == false && "${ASSUME_YES}" == false ]]; then
    usage_error "refusing to restore without --yes (this REPLACES the Grafana data). Use --dry-run to preview."
  fi
}

load_config() {
  load_env_file "${INFRAPULSE_ENV_FILE:-/etc/infrapulse/ops.env}"
  BACKUP_BUCKET="${BACKUP_BUCKET:-}"
  BACKUP_PREFIX="${BACKUP_PREFIX:-backups}"
  GRAFANA_VOLUME="${GRAFANA_VOLUME:-infrapulse_grafana-data}"
  INFRAPULSE_DIR="${INFRAPULSE_DIR:-/opt/infrapulse}"
  BACKUP_DIR="${BACKUP_DIR:-${TMPDIR:-/tmp}/infrapulse-backups-$(id -u)}"
  ALPINE_IMAGE="${ALPINE_IMAGE:-alpine:3.22}"
  DOCKER_BIN="${DOCKER_BIN:-docker}"
  AWS_BIN="${AWS_BIN:-aws}"

  [[ -n "${BACKUP_BUCKET}" ]] || usage_error "BACKUP_BUCKET is not set (see /etc/infrapulse/ops.env)"
  [[ "${BACKUP_BUCKET}" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]] || usage_error "BACKUP_BUCKET is not a valid bucket name"
  [[ "${BACKUP_PREFIX}" =~ ^[A-Za-z0-9._/-]+$ ]] || usage_error "BACKUP_PREFIX contains unsafe characters"
}

s3_prefix() { printf 's3://%s/%s/' "${BACKUP_BUCKET}" "${BACKUP_PREFIX}"; }

# Backup file names, one per line, oldest first (the UTC timestamp sorts correctly).
list_backups() {
  "${AWS_BIN}" s3 ls "$(s3_prefix)" | awk '{print $4}' | grep -E '^infrapulse-backup-[0-9]{8}T[0-9]{6}Z\.tar\.gz$' | sort || true
}

resolve_backup() {
  local names
  names="$(list_backups)"
  [[ -n "${names}" ]] || die "no backups found in $(s3_prefix)"
  if [[ "${BACKUP_NAME}" == latest ]]; then
    BACKUP_NAME="$(tail -n 1 <<<"${names}")"
    info "latest backup is ${BACKUP_NAME}"
  else
    grep -qx -- "${BACKUP_NAME}" <<<"${names}" || die "backup not found in S3: ${BACKUP_NAME} (try --list)"
  fi
}

download_and_verify() {
  local file="${TEMP_DIR}/${BACKUP_NAME}" listing
  info "downloading ${BACKUP_NAME}"
  "${AWS_BIN}" s3 cp "$(s3_prefix)${BACKUP_NAME}" "${file}" --only-show-errors
  listing="$(tar -tzf "${file}")" || die "downloaded archive is corrupt"
  grep -q '^grafana-data/' <<<"${listing}" || die "archive has no grafana-data/ entries"
  info "verified archive: $(wc -l <<<"${listing}") entries"
}

# IDs of running containers that have the target volume mounted.
containers_using_volume() { "${DOCKER_BIN}" ps -q --filter "volume=${GRAFANA_VOLUME}"; }

ensure_volume_idle() {
  local users
  users="$(containers_using_volume)"
  [[ -n "${users}" ]] || return 0
  if [[ "${STOP_GRAFANA}" == true ]]; then
    info "stopping Grafana (it is using ${GRAFANA_VOLUME})"
    "${DOCKER_BIN}" compose --project-directory "${INFRAPULSE_DIR}" stop grafana
    GRAFANA_WAS_STOPPED=true
    [[ -z "$(containers_using_volume)" ]] || die "volume ${GRAFANA_VOLUME} is still in use by another container"
  else
    die "volume ${GRAFANA_VOLUME} is in use. Stop Grafana first: docker compose stop grafana  (or add --stop-grafana)"
  fi
}

snapshot_current_volume() {
  local snap
  snap="${BACKUP_DIR}/pre-restore-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
  mkdir -p "${BACKUP_DIR}"
  chmod 700 "${BACKUP_DIR}"
  info "saving the current volume first: ${snap}"
  "${DOCKER_BIN}" run --rm --network none -v "${GRAFANA_VOLUME}:/data:ro" "${ALPINE_IMAGE}" \
    tar -czf - -C /data . >"${snap}"
}

# Wipe the volume and unpack grafana-data/ from the archive into it.
# Inside the container: the archive is read-only, there is no network, and
# root keeps the original file owners (Grafana's uid 472).
restore_into_volume() {
  # Quoted heredoc: the text below is sent to the container's shell untouched,
  # so $1 expands INSIDE the container (it is the archive file name).
  local script
  script="$(
    cat <<'INNER'
find /restore -mindepth 1 -delete
tar -xzf "/in/$1" -C /restore --strip-components=1 grafana-data
INNER
  )"
  info "restoring ${BACKUP_NAME} into volume ${GRAFANA_VOLUME}"
  "${DOCKER_BIN}" run --rm --network none \
    -v "${GRAFANA_VOLUME}:/restore" -v "${TEMP_DIR}:/in:ro" "${ALPINE_IMAGE}" \
    sh -euc "${script}" _ "${BACKUP_NAME}"
}

GRAFANA_WAS_STOPPED=false

main() {
  parse_args "$@"
  umask 077
  install_cleanup_trap
  load_config
  require_cmd "${AWS_BIN}" tar grep awk sort date

  if [[ "${LIST}" == true ]]; then
    info "backups in $(s3_prefix)"
    list_backups
    return 0
  fi

  require_cmd "${DOCKER_BIN}"
  acquire_lock restore
  make_temp_dir
  resolve_backup
  download_and_verify
  "${DOCKER_BIN}" volume inspect "${GRAFANA_VOLUME}" >/dev/null 2>&1 || die "docker volume not found: ${GRAFANA_VOLUME}"

  if [[ "${DRY_RUN}" == true ]]; then
    info "DRY RUN: would stop Grafana if running, save the current volume, wipe ${GRAFANA_VOLUME}"
    info "DRY RUN: and restore ${BACKUP_NAME} into it. Nothing was changed."
    [[ -z "$(containers_using_volume)" ]] || info "DRY RUN: Grafana is running now; a real restore needs --stop-grafana (or stop it first)"
    return 0
  fi

  ensure_volume_idle
  snapshot_current_volume
  restore_into_volume
  if [[ "${GRAFANA_WAS_STOPPED}" == true ]]; then
    info "starting Grafana again"
    "${DOCKER_BIN}" compose --project-directory "${INFRAPULSE_DIR}" start grafana
  else
    info "restore finished. Start Grafana when ready: docker compose start grafana"
  fi
}

main "$@"
