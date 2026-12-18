#!/usr/bin/env bash
# Start/stop a disposable PostgreSQL 16 cluster for tenancy testing.
#
#   scripts/tenancy-cluster.sh start
#   scripts/tenancy-cluster.sh status
#   scripts/tenancy-cluster.sh stop
#   scripts/tenancy-cluster.sh reset    # stop, delete data, start again
#
# The cluster uses trust auth on 127.0.0.1 and lives under /tmp. It is for
# tests only: never point this at production.
set -euo pipefail

PGBIN="${PGBIN:-$(ls -d /usr/lib/postgresql/*/bin 2>/dev/null | tail -1)}"
PGDATA="${TENANCY_PGDATA:-/tmp/paroll-tenancy-pgdata}"
PGSOCK="${TENANCY_PGSOCK:-/tmp/paroll-tenancy-pgsock}"
PGPORT="${TENANCY_PGPORT:-55440}"
PGUSER="${TENANCY_PGUSER:-$(id -un)}"
PGDATABASE="${TENANCY_PGDATABASE:-paroll_tenancy}"

if [ -z "${PGBIN}" ] || [ ! -x "${PGBIN}/pg_ctl" ]; then
  echo "PostgreSQL server binaries not found; set PGBIN=/usr/lib/postgresql/16/bin" >&2
  exit 1
fi

start() {
  mkdir -p "${PGSOCK}"
  if [ ! -d "${PGDATA}" ]; then
    "${PGBIN}/initdb" -D "${PGDATA}" -U "${PGUSER}" --auth=trust >/dev/null
  fi
  if "${PGBIN}/pg_ctl" -D "${PGDATA}" status >/dev/null 2>&1; then
    echo "cluster already running on ${PGPORT}"
  else
    "${PGBIN}/pg_ctl" -D "${PGDATA}" \
      -o "-p ${PGPORT} -k ${PGSOCK} -c listen_addresses=127.0.0.1" \
      -l "${PGDATA}/server.log" start >/dev/null
    echo "cluster started on 127.0.0.1:${PGPORT}"
  fi
  if ! "${PGBIN}/psql" -h 127.0.0.1 -p "${PGPORT}" -U "${PGUSER}" -d postgres \
      -tAc "SELECT 1 FROM pg_database WHERE datname='${PGDATABASE}'" | grep -q 1; then
    "${PGBIN}/createdb" -h 127.0.0.1 -p "${PGPORT}" -U "${PGUSER}" "${PGDATABASE}"
    echo "database ${PGDATABASE} created"
  fi
}

stop() {
  if "${PGBIN}/pg_ctl" -D "${PGDATA}" status >/dev/null 2>&1; then
    "${PGBIN}/pg_ctl" -D "${PGDATA}" stop -m fast >/dev/null
    echo "cluster stopped"
  else
    echo "cluster not running"
  fi
}

status() {
  "${PGBIN}/pg_ctl" -D "${PGDATA}" status || true
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  reset)
    stop || true
    rm -rf "${PGDATA}" "${PGSOCK}"
    start
    ;;
  *)
    echo "usage: $0 {start|stop|status|reset}" >&2
    exit 2
    ;;
esac
