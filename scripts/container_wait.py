#!/usr/bin/env python
"""Wait for the database, schema or tenant template before starting a service.

Used by the container bootstrap. Exits non-zero after the timeout so an
orchestrator restarts the container instead of serving broken requests.
"""

from __future__ import annotations

import argparse
import os
import sys
import time

# The script is executed as /app/scripts/container_wait.py, which puts
# /app/scripts on sys.path; Django needs the project root instead.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings_saas")

import django  # noqa: E402

django.setup()

import psycopg  # noqa: E402
from django.conf import settings  # noqa: E402


def _connect():
    db = settings.DATABASES["default"]
    return psycopg.connect(
        host=db.get("HOST") or "127.0.0.1",
        port=int(db.get("PORT") or 5432),
        dbname=db["NAME"],
        user=db.get("USER") or "",
        password=db.get("PASSWORD") or "",
        connect_timeout=5,
        autocommit=True,
    )


def db_ready() -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1")
        return cur.fetchone()[0] == 1


def schema_ready() -> bool:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.control_tenant')")
        return cur.fetchone()[0] is not None


def template_ready() -> bool:
    name = getattr(settings, "TENANT_TEMPLATE_NAME", "tenant_template")
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT datallowconn FROM pg_database WHERE datname = %s",
            (name,),
        )
        row = cur.fetchone()
        return bool(row) and row[0] is False


def wait(checks: list[tuple[str, callable]], timeout: int) -> None:
    deadline = time.monotonic() + timeout
    pending = list(checks)
    while pending:
        still: list[tuple[str, callable]] = []
        for label, check in pending:
            try:
                if check():
                    print(f"[wait] {label}: ready", flush=True)
                    continue
            except Exception as exc:  # transient connection errors are normal
                print(f"[wait] {label}: {exc}", flush=True)
            still.append((label, check))
        pending = still
        if not pending:
            return
        if time.monotonic() > deadline:
            labels = ", ".join(label for label, _ in pending)
            raise SystemExit(f"timed out waiting for: {labels}")
        time.sleep(2)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", action="store_true")
    parser.add_argument("--schema", action="store_true")
    parser.add_argument("--template", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    checks: list[tuple[str, callable]] = []
    if args.db:
        checks.append(("database", db_ready))
    if args.schema:
        checks.append(("schema", schema_ready))
    if args.template:
        checks.append(("tenant template", template_ready))
    if not checks:
        parser.error("nothing to wait for")
    wait(checks, args.timeout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
