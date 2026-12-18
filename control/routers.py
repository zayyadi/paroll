"""Database routing between the platform and tenant databases."""

from __future__ import annotations

from django.conf import settings

from control.db import TENANT_ALIAS, routing_active

#: Apps whose tables live in the tenant database.
DEFAULT_TENANT_DB_APPS = frozenset(
    {
        # Business data only. Identity (users, company) always stays on the
        # platform database: the tenant copy is a shadow used for SQL joins,
        # never for authentication or membership lookups.
        "payroll",
        "accounting",
        "compliance",
        "standup",
    }
)

#: Apps that must never be migrated into a tenant database.
PLATFORM_ONLY_APPS = frozenset({"control"})

#: Identity apps that must stay readable on the platform even when no tenant
#: is bound (login, signup, admin, billing).
PLATFORM_IDENTITY_APPS = frozenset({"company", "users"})


def tenant_db_apps() -> frozenset[str]:
    configured = getattr(settings, "TENANT_DB_APPS", None)
    return frozenset(configured) if configured else DEFAULT_TENANT_DB_APPS


class TenantRouter:
    """Route business tables to the tenant alias while a tenant is bound.

    Returning ``None`` means "no opinion" and leaves the default database in
    place, which keeps shared-schema deployments working unchanged.

    With ``TENANCY_FAIL_CLOSED=True`` (enable after existing companies have
    moved), a business query with no bound tenant raises instead of reading the
    platform database. Identity apps (``company``, ``users``) stay readable
    because login, signup and admin legitimately need them.
    """

    def _route(self, model):
        app_label = model._meta.app_label
        if app_label not in tenant_db_apps():
            return None
        if routing_active():
            return TENANT_ALIAS
        if (
            app_label not in PLATFORM_IDENTITY_APPS
            and getattr(settings, "TENANCY_FAIL_CLOSED", False)
        ):
            from control.db import TenantContextRequired

            raise TenantContextRequired(
                f"{app_label}.{model.__name__} queried with no tenant bound "
                "(TENANCY_FAIL_CLOSED=True)"
            )
        return None

    def db_for_read(self, model, **hints):
        return self._route(model)

    def db_for_write(self, model, **hints):
        return self._route(model)

    def allow_relation(self, obj1, obj2, **hints):
        if not routing_active():
            return None
        # Business rows may reference the identity layer (company/user) that
        # lives on the platform; the tenant database carries a shadow copy of
        # those rows so the SQL join still resolves on the tenant connection.
        return {obj1._state.db, obj2._state.db} <= {"default", TENANT_ALIAS}

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if db in (TENANT_ALIAS, "template"):
            # Control-plane tables belong to the platform only. Keeping them
            # out of the template means clones never carry empty platform
            # tables (and never a future accidental FK into them).
            return app_label not in PLATFORM_ONLY_APPS
        if db == "default":
            return True
        return None
