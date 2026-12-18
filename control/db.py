"""Tenant binding: one contextvar, one mutable connection alias, one guard.

The rule this module enforces: a tenant-scoped query either runs bound to the
right database or raises. It never silently falls back to another tenant, and
it never falls back to the platform database for business tables.
"""

from __future__ import annotations

import contextvars
import logging
from contextlib import contextmanager
from typing import Iterator

from django.conf import settings
from django.db import connections
from django.db.backends.signals import connection_created

logger = logging.getLogger(__name__)

TENANT_ALIAS = "tenant"


class TenantContextRequired(Exception):
    """A tenant-scoped query ran with no tenant bound.

    This is a programming error, not a user error: only request middleware,
    a Celery task wrapper, or an explicit ``tenant_context`` may bind.
    """


class TenantConnectionMismatch(Exception):
    """The bound connection points at a different database than the context."""


_tenant = contextvars.ContextVar("paroll_tenant", default=None)
_routing_override = contextvars.ContextVar("paroll_tenant_routing", default=False)


def get_tenant():
    """Return the tenant bound in the current context, or ``None``."""
    return _tenant.get()


def set_tenant(tenant) -> None:
    """Bind (or clear, with ``None``) the tenant for the current context."""
    _tenant.set(tenant)


def routing_active() -> bool:
    """True when ORM calls should be routed to the bound tenant database.

    A mode flag alone is not enough: platform pages (login, admin, signup)
    legitimately query ``users`` and ``company`` with no tenant. Routing is
    active only while a tenant is bound.
    """
    if get_tenant() is None:
        return False
    mode = getattr(settings, "TENANCY_MODE", "isolated")
    return mode == "isolated" or bool(_routing_override.get())


def aliases_for_tenant(tenant) -> dict:
    """Build a Django DATABASES entry for ``tenant``'s dedicated database."""
    return {
        "ENGINE": getattr(settings, "TENANT_DB_ENGINE", "django.db.backends.postgresql"),
        "NAME": tenant.db_name,
        "USER": tenant.db_user,
        "PASSWORD": tenant.database_password,
        "HOST": tenant.db_host or getattr(settings, "TENANT_DB_HOST", "127.0.0.1"),
        "PORT": tenant.db_port or getattr(settings, "TENANT_DB_PORT", 5432),
        # PgBouncer owns reuse. Persistent app connections across alias
        # rebinding are how one tenant's connection gets reused for another.
        "CONN_MAX_AGE": 0,
        "CONN_HEALTH_CHECKS": False,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "OPTIONS": {"connect_timeout": 5},
        "TIME_ZONE": None,
        "TEST": {},
    }


def configure_tenant_alias(tenant) -> None:
    """Point the ``tenant`` alias at ``tenant``'s database.

    Django caches a ``DatabaseWrapper`` per alias per thread; mutating
    ``settings.DATABASES`` alone is not enough. We close the live wrapper and
    rewrite its ``settings_dict`` in place, which is the only supported way to
    repoint an alias at runtime.
    """
    config = aliases_for_tenant(tenant)
    connections.databases[TENANT_ALIAS] = config
    connection = connections[TENANT_ALIAS]
    connection.close()
    connection.settings_dict.update(config)


def close_tenant_connection() -> None:
    """Close the tenant connection, if one was opened in this thread."""
    try:
        connections[TENANT_ALIAS].close()
    except Exception:  # pragma: no cover - never mask the original error
        logger.debug("closing tenant connection failed", exc_info=True)


def reset_tenant_alias() -> None:
    """Forget the tenant alias entirely.

    Removing the alias (not just closing it) means no warm ``DatabaseWrapper``
    can survive into the next request, and it keeps Django's test harness and
    management commands from seeing an alias that only exists mid-request.
    """
    close_tenant_connection()
    connections.databases.pop(TENANT_ALIAS, None)
    try:
        delattr(connections._connections, TENANT_ALIAS)
    except AttributeError:
        pass


@contextmanager
def tenant_context(tenant) -> Iterator[None]:
    """Bind ``tenant`` for a block and guarantee cleanup afterwards.

    Use in Celery tasks, management commands and tests. Requests get this via
    ``control.middleware.TenantHostMiddleware``, which also closes the
    connection in ``finally`` so a warm connection cannot survive into the
    next request on the same thread.
    """
    token = _tenant.set(tenant)
    override_token = _routing_override.set(True)
    try:
        configure_tenant_alias(tenant)
        yield
    finally:
        reset_tenant_alias()
        _routing_override.reset(override_token)
        _tenant.reset(token)


def _guard_execute(execute, sql, params, many, context):
    tenant = get_tenant()
    connection = context["connection"]
    if tenant is None:
        raise TenantContextRequired(
            f"Query on '{connection.alias}' ran with no tenant bound: {str(sql)[:120]}"
        )
    if connection.settings_dict.get("NAME") != tenant.db_name:
        raise TenantConnectionMismatch(
            "Bound connection points at "
            f"{connection.settings_dict.get('NAME')!r} but the context tenant is "
            f"{tenant.db_name!r}"
        )
    return execute(sql, params, many, context)


def _on_connection_created(sender, connection, **kwargs):
    """Attach the guard once per physical tenant connection."""
    if connection.alias != TENANT_ALIAS:
        return
    connection.execute_wrapper(_guard_execute)


def install_tenant_guard() -> None:
    """Connect the guard signal. Called from ``ControlConfig.ready``."""
    connection_created.connect(
        _on_connection_created,
        dispatch_uid="control.tenant_connection_guard",
        weak=False,
    )
