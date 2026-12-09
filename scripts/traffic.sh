#!/usr/bin/env bash
# Generate demo traffic against the InfraPulse API so the dashboards have data.
#
# Usage:   scripts/traffic.sh [BASE_URL]
# Env:     DURATION  seconds to run   (default 120)
#          PAUSE     sleep between calls in seconds (default 0.2)
# Example: DURATION=30 scripts/traffic.sh http://localhost:8000

set -euo pipefail

BASE_URL="${1:-http://localhost:8000}"
DURATION="${DURATION:-120}"
PAUSE="${PAUSE:-0.2}"
ENDPOINTS=(/api/items /api/slow /api/error)

# Fail fast with a clear message instead of logging 000s for two minutes.
if ! curl -fsS --max-time 3 -o /dev/null "${BASE_URL}/health"; then
  echo "App not reachable at ${BASE_URL}/health. Is the stack up? (make up)" >&2
  exit 1
fi

echo "Sending traffic to ${BASE_URL} for ${DURATION}s (Ctrl+C to stop early)..."

declare -A codes=()   # HTTP status code -> count
total=0
end=$((SECONDS + DURATION))   # SECONDS is a bash builtin: seconds since start

while ((SECONDS < end)); do
  for ep in "${ENDPOINTS[@]}"; do
    # -w prints only the status code; 000 means no HTTP response (timeout, refused).
    code=$(curl -s -o /dev/null --max-time 5 -w '%{http_code}' "${BASE_URL}${ep}" || true)
    codes[$code]=$(( ${codes[$code]:-0} + 1 ))
    total=$((total + 1))
    sleep "$PAUSE"
  done
done

echo "Done: ${total} requests."
for code in "${!codes[@]}"; do
  echo "  HTTP ${code}: ${codes[$code]}"
done
