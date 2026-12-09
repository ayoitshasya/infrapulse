#!/usr/bin/env bash
# Remove old dangling Docker images and old build cache to protect the disk.
#
# Usage:   cleanup.sh --dry-run
#          cleanup.sh --yes [--max-age-hours N]
#
#   --dry-run          show what would be removed; remove nothing
#   --yes              REQUIRED to really delete (a prune is destructive)
#   --max-age-hours N  only touch things older than N hours
#                      (default CLEANUP_MAX_AGE_HOURS or 168 = 7 days)
#
# Only two things are ever removed: dangling (untagged, unused) images and build
# cache. Named volumes are NEVER touched: this script contains no volume,
# container, network or "system prune" command, so Grafana/Prometheus data is safe.
# Exit code: 0 = ok, 1 = failure, 2 = usage error (including a missing --yes).
#
# Environment: CLEANUP_MAX_AGE_HOURS, DOCKER_BIN=docker.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

DRY_RUN=false
ASSUME_YES=false
MAX_AGE_HOURS=""

parse_args() {
  while (($#)); do
    case "$1" in
      --dry-run) DRY_RUN=true ;;
      --yes) ASSUME_YES=true ;;
      --max-age-hours)
        (($# >= 2)) || usage_error "--max-age-hours needs a value"
        MAX_AGE_HOURS="$2"
        shift
        ;;
      -h | --help) usage; exit 0 ;;
      *) usage_error "unknown argument: $1" ;;
    esac
    shift
  done

  load_env_file "${INFRAPULSE_ENV_FILE:-/etc/infrapulse/ops.env}"
  MAX_AGE_HOURS="${MAX_AGE_HOURS:-${CLEANUP_MAX_AGE_HOURS:-168}}"
  DOCKER_BIN="${DOCKER_BIN:-docker}"
  is_uint "${MAX_AGE_HOURS}" || usage_error "max age must be a whole number of hours, got '${MAX_AGE_HOURS}'"
  ((MAX_AGE_HOURS >= 1)) || usage_error "max age must be at least 1 hour"

  if [[ "${DRY_RUN}" == false && "${ASSUME_YES}" == false ]]; then
    usage_error "refusing to delete without --yes. Use --dry-run to preview."
  fi
}

# Docker's prune has no dry-run, so the preview lists the same candidates:
# dangling images whose creation time is older than the cutoff.
preview_images() {
  local cutoff id created created_epoch found=0
  cutoff=$(($(date +%s) - MAX_AGE_HOURS * 3600))
  while IFS= read -r id; do
    [[ -n "${id}" ]] || continue
    created="$("${DOCKER_BIN}" image inspect --format '{{.Created}}' "${id}")"
    created_epoch="$(date -d "${created}" +%s)"
    if ((created_epoch < cutoff)); then
      info "WOULD REMOVE image ${id} (created ${created}, $("${DOCKER_BIN}" image inspect --format '{{.Size}}' "${id}") bytes)"
      found=$((found + 1))
    fi
  done < <("${DOCKER_BIN}" image ls --filter dangling=true --quiet | sort -u)
  info "dry run: ${found} dangling image(s) older than ${MAX_AGE_HOURS}h"
}

preview_build_cache() {
  info "build cache older than ${MAX_AGE_HOURS}h that a real run would remove:"
  if ! "${DOCKER_BIN}" buildx du --filter "until=${MAX_AGE_HOURS}h" 2>/dev/null | tail -n 5; then
    warn "could not list build cache (buildx not available); a real run still applies until=${MAX_AGE_HOURS}h"
  fi
}

main() {
  parse_args "$@"
  install_cleanup_trap
  require_cmd "${DOCKER_BIN}" date sort
  acquire_lock cleanup

  if [[ "${DRY_RUN}" == true ]]; then
    info "DRY RUN: nothing will be removed"
    preview_images
    preview_build_cache
    return 0
  fi

  # No "-a": without it only DANGLING images are pruned, never tagged ones.
  info "removing dangling images older than ${MAX_AGE_HOURS}h"
  "${DOCKER_BIN}" image prune --force --filter "until=${MAX_AGE_HOURS}h"
  info "removing build cache older than ${MAX_AGE_HOURS}h"
  "${DOCKER_BIN}" builder prune --force --filter "until=${MAX_AGE_HOURS}h"
  info "cleanup finished (volumes were not touched)"
}

main "$@"
