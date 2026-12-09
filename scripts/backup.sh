#!/usr/bin/env bash
# Back up the Grafana data volume and the monitoring config to S3.
#
# Usage:   backup.sh [--dry-run] [-h|--help]
#
#   --dry-run   build and verify the archive locally, but do NOT upload it
#               (the archive is kept so you can inspect it).
#
# The archive contains grafana-data/ (the volume, mounted read-only into a
# throwaway container) and monitoring/ (Prometheus/Grafana config). The .env
# file is never included because it holds the Grafana password.
# Exit code: 0 = ok, 1 = failure, 2 = usage error.
#
# Environment:
#   BACKUP_BUCKET      S3 bucket name (required unless --dry-run)
#   BACKUP_PREFIX=backups                 GRAFANA_VOLUME=infrapulse_grafana-data
#   INFRAPULSE_DIR=/opt/infrapulse        BACKUP_DIR  local working directory
#   ALPINE_IMAGE=alpine:3.22              DOCKER_BIN=docker   AWS_BIN=aws
#   Defaults can also be set in /etc/infrapulse/ops.env.
# AWS credentials come from the instance role; they are never read or printed here.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

DRY_RUN=false
parse_args() {
  while (($#)); do
    case "$1" in
      --dry-run) DRY_RUN=true ;;
      -h | --help) usage; exit 0 ;;
      *) usage_error "unknown argument: $1" ;;
    esac
    shift
  done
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

  # S3 bucket naming rules: 3-63 chars, lowercase letters, digits, dots, hyphens.
  if [[ "${DRY_RUN}" == false ]]; then
    [[ -n "${BACKUP_BUCKET}" ]] || usage_error "BACKUP_BUCKET is not set (see /etc/infrapulse/ops.env)"
  fi
  if [[ -n "${BACKUP_BUCKET}" ]]; then
    [[ "${BACKUP_BUCKET}" =~ ^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$ ]] || usage_error "BACKUP_BUCKET is not a valid bucket name"
  fi
  [[ "${BACKUP_PREFIX}" =~ ^[A-Za-z0-9._/-]+$ ]] || usage_error "BACKUP_PREFIX contains unsafe characters"
  [[ -d "${INFRAPULSE_DIR}/monitoring" ]] || die "monitoring config not found at ${INFRAPULSE_DIR}/monitoring (set INFRAPULSE_DIR)"
}

# Build the archive. The throwaway container sees both inputs READ-ONLY, has no
# network, and streams the tar to stdout, so the file on the host belongs to the
# current user. Only grafana-data and monitoring are mounted, so .env (in the
# repo root) cannot end up in the archive.
build_archive() {
  local out="$1"
  "${DOCKER_BIN}" volume inspect "${GRAFANA_VOLUME}" >/dev/null 2>&1 || die "docker volume not found: ${GRAFANA_VOLUME}"
  info "archiving volume ${GRAFANA_VOLUME} and monitoring config"
  "${DOCKER_BIN}" run --rm --network none \
    -v "${GRAFANA_VOLUME}:/backup/grafana-data:ro" \
    -v "${INFRAPULSE_DIR}/monitoring:/backup/monitoring:ro" \
    "${ALPINE_IMAGE}" tar -czf - -C /backup grafana-data monitoring >"${out}"
}

# Never trust a backup you have not read back.
verify_archive() {
  local archive="$1" listing
  # Capture the listing first: piping tar straight into "grep -q" can make tar
  # die from SIGPIPE, which "pipefail" would report as a failure.
  listing="$(tar -tzf "${archive}")" || die "archive is corrupt: tar could not read ${archive}"
  grep -q '^grafana-data/' <<<"${listing}" || die "archive has no grafana-data/ entries"
  grep -q '^monitoring/prometheus.yml$' <<<"${listing}" || die "archive has no monitoring/prometheus.yml"
  if grep -Eq '(^|/)\.env$' <<<"${listing}"; then
    die "archive contains a .env file; refusing to keep it"
  fi
  info "verified archive: $(wc -l <<<"${listing}") entries, readable, no .env"
}

main() {
  parse_args "$@"
  # Backups hold dashboards and user data: files are created owner-only (0600).
  umask 077
  install_cleanup_trap
  load_config
  require_cmd "${DOCKER_BIN}" tar grep date
  [[ "${DRY_RUN}" == true ]] || require_cmd "${AWS_BIN}"
  acquire_lock backup

  mkdir -p "${BACKUP_DIR}"
  chmod 700 "${BACKUP_DIR}"

  local name partial archive
  name="infrapulse-backup-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
  partial="${BACKUP_DIR}/${name}.partial"
  archive="${BACKUP_DIR}/${name}"
  # A half-written file is removed on any exit; it is renamed only once verified.
  register_cleanup "${partial}"

  build_archive "${partial}"
  verify_archive "${partial}"
  mv -- "${partial}" "${archive}"
  info "archive ready: ${archive} ($(du -h "${archive}" | cut -f1))"

  if [[ "${DRY_RUN}" == true ]]; then
    info "DRY RUN: upload skipped, nothing was sent to S3. Archive kept at ${archive}"
    return 0
  fi

  local destination="s3://${BACKUP_BUCKET}/${BACKUP_PREFIX}/${name}"
  info "uploading to ${destination}"
  if "${AWS_BIN}" s3 cp "${archive}" "${destination}" --only-show-errors; then
    rm -f -- "${archive}"
    info "upload ok, local archive removed"
  else
    error "upload failed; local archive kept at ${archive} for a retry"
    exit 1
  fi
}

main "$@"
