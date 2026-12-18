#!/usr/bin/env bash
# Wait for a usable platform before starting gunicorn / celery, then exec the
# given command. Keeps startup order correct even if the orchestrator does not
# honour depends_on conditions.
set -euo pipefail
cd /app

python scripts/container_wait.py --db --schema --template

exec "$@"
