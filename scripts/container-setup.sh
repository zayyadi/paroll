#!/usr/bin/env bash
# One-shot container bootstrap: migrate, build the tenant template if missing,
# close the platform database to tenant roles. Safe to re-run.
set -euo pipefail
cd /app

python scripts/container_wait.py --db

echo "[setup] migrating platform database"
python manage.py migrate --noinput

echo "[setup] ensuring tenant template"
python manage.py build_tenant_template --if-missing

echo "[setup] hardening platform database"
python manage.py harden_platform_db

echo "[setup] done"
