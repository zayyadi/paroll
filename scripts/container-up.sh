#!/usr/bin/env bash
# Bring up the containerised tenancy stack (Podman or Docker).
#
#   scripts/container-up.sh up      # build + start + wait for the homepage
#   scripts/container-up.sh down
#   scripts/container-up.sh reset   # down + delete volumes (destroys data)
#   scripts/container-up.sh logs [service]
#   scripts/container-up.sh ps
set -euo pipefail
cd "$(dirname "$0")/.."

if docker compose version >/dev/null 2>&1; then
  DC=(docker compose)
elif command -v podman-compose >/dev/null 2>&1; then
  DC=(podman-compose)
elif podman compose version >/dev/null 2>&1; then
  DC=(podman compose)
else
  echo "No compose provider found (docker compose, podman-compose, or podman compose)." >&2
  exit 1
fi

FILE=docker-compose.dev.yml
PROJECT=paroll_tenancy
ACTION="${1:-up}"
shift || true

case "$ACTION" in
  up)
    # --force-recreate makes image rebuilds actually take effect; named
    # volumes keep database and backup data across recreations.
    "${DC[@]}" -p "$PROJECT" -f "$FILE" up -d --build --force-recreate
    echo "Waiting for http://127.0.0.1:8085/health/ ..."
    for _ in $(seq 1 90); do
      if curl -fsS http://127.0.0.1:8085/health/ >/dev/null 2>&1; then
        echo "Ready:  http://127.0.0.1:8085/"
        echo "Signup: http://127.0.0.1:8085/start/"
        echo "Tenant: http://<slug>.localhost:8085/"
        exit 0
      fi
      sleep 2
    done
    echo "Timed out waiting for the web service. Recent logs:" >&2
    "${DC[@]}" -p "$PROJECT" -f "$FILE" logs --tail=60 web setup >&2 || true
    exit 1
    ;;
  down)
    "${DC[@]}" -p "$PROJECT" -f "$FILE" down "$@"
    ;;
  reset)
    "${DC[@]}" -p "$PROJECT" -f "$FILE" down -v "$@"
    ;;
  logs)
    "${DC[@]}" -p "$PROJECT" -f "$FILE" logs -f "$@"
    ;;
  ps)
    "${DC[@]}" -p "$PROJECT" -f "$FILE" ps
    ;;
  exec)
    "${DC[@]}" -p "$PROJECT" -f "$FILE" exec "$@"
    ;;
  *)
    echo "usage: $0 {up|down|reset|logs [service]|ps|exec service cmd...}" >&2
    exit 2
    ;;
esac
