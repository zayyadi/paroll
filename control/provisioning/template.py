"""Build the pre-migrated ``tenant_template`` database.

The template is rebuilt by the deploy pipeline on every release, never at
signup. A new tenant is a clone of it, so signup never runs migrations and a
broken migration can only affect *new* tenants, never existing ones.
"""

from __future__ import annotations

import time

from django.conf import settings
from django.core.management import call_command
from django.db import connections

from control.provisioning import database


def template_name() -> str:
    return getattr(settings, "TENANT_TEMPLATE_NAME", "tenant_template")


def template_owner() -> str:
    return getattr(settings, "TENANT_TEMPLATE_OWNER", "paroll_template_owner")


def _template_alias_config(db_name: str, password: str) -> dict:
    cfg = database.admin_config()
    return {
        "ENGINE": getattr(settings, "TENANT_DB_ENGINE", "django.db.backends.postgresql"),
        "NAME": db_name,
        "USER": template_owner(),
        "PASSWORD": password,
        "HOST": cfg.host,
        "PORT": cfg.port,
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "OPTIONS": {"connect_timeout": 10},
        "TIME_ZONE": None,
        "TEST": {},
    }


def build_template(*, force: bool = False, verbosity: int = 1) -> str:
    """(Re)create and migrate the template database. Returns its name."""
    name = template_name()
    owner = template_owner()
    database.validate_identifier(name)
    database.validate_identifier(owner)

    password = getattr(settings, "TENANT_TEMPLATE_OWNER_PASSWORD", "") or ""
    if not password:
        raise database.ProvisioningError(
            "TENANT_TEMPLATE_OWNER_PASSWORD must be set to build the template."
        )

    if database.role_exists(owner):
        database.rotate_role_password(owner, password)
    else:
        database.create_role(owner, password)

    if database.database_exists(name):
        if not force:
            raise database.ProvisioningError(
                f"{name} already exists; pass --force to rebuild it. Existing tenants "
                "keep their own copies, so a rebuild never touches live data."
            )
        database.unlock_template(name)
        database.terminate_connections(name)
        database.drop_database(name)

    started = time.monotonic()
    database.create_database(name, owner=owner)

    config = _template_alias_config(name, password)
    connections.databases["template"] = config
    settings.DATABASES["template"] = config
    try:
        call_command(
            "migrate",
            database="template",
            interactive=False,
            verbosity=verbosity,
            run_syncdb=True,
        )
    finally:
        connections["template"].close()

    with database.connect(name, user=owner, password=password) as conn, conn.cursor() as cur:
        cur.execute("VACUUM ANALYZE")

    database.lock_template(name)

    elapsed = time.monotonic() - started
    return f"{name} built in {elapsed:.1f}s"
