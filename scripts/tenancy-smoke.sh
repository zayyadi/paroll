#!/usr/bin/env bash
# End-to-end tenancy test: disposable Postgres -> migrate -> template ->
# real signup -> backup -> drill -> audit -> restore -> deprovision.
#
#   scripts/tenancy-smoke.sh            # full run, cluster left stopped
#   scripts/tenancy-smoke.sh --keep     # leave the cluster running for poking
set -euo pipefail

cd "$(dirname "$0")/.."

KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

export TENANCY_PGPORT="${TENANCY_PGPORT:-55440}"
export PGHOST=127.0.0.1
export PGPORT="${TENANCY_PGPORT}"
export PGUSER="${TENANCY_PGUSER:-$(id -un)}"
export PGDATABASE="${TENANCY_PGDATABASE:-paroll_tenancy}"

scripts/tenancy-cluster.sh start

export DEBUG=True
export SECRET_KEY="${SECRET_KEY:-tenancy-smoke-secret}"
export DB_NAME="${PGDATABASE}"
export DB_USER="${PGUSER}"
export DB_PASSWORD=""
export DB_HOST="${PGHOST}"
export DB_PORT="${PGPORT}"
export TENANT_DB_HOST="${PGHOST}"
export TENANT_DB_PORT="${PGPORT}"
export TENANT_ADMIN_DB_HOST="${PGHOST}"
export TENANT_ADMIN_DB_PORT="${PGPORT}"
export TENANT_ADMIN_DB_USER="${PGUSER}"
export TENANT_ADMIN_DB_PASSWORD=""
export TENANT_TEMPLATE_OWNER_PASSWORD="${TENANT_TEMPLATE_OWNER_PASSWORD:-template-pw}"
export TENANT_BACKUP_DIR="${TENANT_BACKUP_DIR:-/tmp/paroll-tenancy-backups}"
export TENANCY_MODE=isolated
export TENANT_BASE_DOMAIN=localhost
export TENANCY_PROVISION_SYNC=True
export TENANCY_INTEGRATION=1
export TENANCY_SEND_WELCOME_EMAIL=False
export SECURE_SSL_REDIRECT=False
export EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend

cleanup() {
  if [ "${KEEP}" -eq 0 ]; then
    scripts/tenancy-cluster.sh stop
  else
    echo "cluster left running on ${PGHOST}:${PGPORT} (stop with scripts/tenancy-cluster.sh stop)"
  fi
}
trap cleanup EXIT

echo "== migrate platform database =="
.venv/bin/python manage.py migrate --noinput

echo "== build tenant template =="
.venv/bin/python manage.py build_tenant_template --force

echo "== close PUBLIC CONNECT on the platform database =="
.venv/bin/python manage.py harden_platform_db

echo "== unit tests: control =="
TENANCY_INTEGRATION=0 .venv/bin/python manage.py test control.tests control.tests_backups --settings=core.settings_test

echo "== integration: provision -> backup -> drill -> audit -> restore -> delete =="
DJANGO_SETTINGS_MODULE=core.settings .venv/bin/python manage.py test control.tests_integration --noinput

echo
echo "Tenancy smoke test passed."
