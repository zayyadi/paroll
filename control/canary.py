"""Canary rows: a cheap tripwire against cross-tenant reads.

Each tenant gets one department whose name contains an HMAC of the tenant id.
If that string ever appears in another tenant's database, either a restore or a
query crossed a boundary. The token is derived, not stored, so planting a
canary requires no schema change.
"""

from __future__ import annotations

import hashlib
import hmac

from django.conf import settings

from control.db import TENANT_ALIAS, tenant_context
from control.models import Tenant, TenantState

PREFIX = "__canary_"


def token_for(tenant: Tenant) -> str:
    secret = getattr(settings, "SECRET_KEY", "")
    digest = hmac.new(
        secret.encode(), f"canary:{tenant.pk}:{tenant.slug}".encode(), hashlib.sha256
    ).hexdigest()
    return digest[:16]


def canary_name(tenant: Tenant) -> str:
    return f"{PREFIX}{token_for(tenant)}__"


def plant(tenant: Tenant) -> str:
    """Create (or reuse) the canary department inside the tenant's database."""
    from payroll.models import Department

    name = canary_name(tenant)
    with tenant_context(tenant):
        Department.objects.using(TENANT_ALIAS).get_or_create(
            company_id=tenant.company_id,
            name=name,
            defaults={"description": "Paroll isolation canary"},
        )
    return name


def remove(tenant: Tenant) -> int:
    from payroll.models import Department

    with tenant_context(tenant):
        return (
            Department.objects.using(TENANT_ALIAS)
            .filter(name=canary_name(tenant))
            .delete()[0]
        )


def scan() -> list[dict]:
    """Return every canary found in a tenant database, with its owner.

    ``ok`` is False when a token does not belong to the tenant that stores it,
    or when a tenant's own canary is missing.
    """
    from payroll.models import Department

    tenants = list(Tenant.objects.filter(state=TenantState.READY))
    owners = {token_for(tenant): tenant for tenant in tenants}
    findings: list[dict] = []

    for tenant in tenants:
        with tenant_context(tenant):
            names = list(
                Department.objects.using(TENANT_ALIAS)
                .filter(name__startswith=PREFIX)
                .values_list("name", flat=True)
            )
        own = canary_name(tenant)
        if own not in names:
            findings.append(
                {
                    "tenant": tenant.slug,
                    "ok": False,
                    "code": "canary_missing",
                    "detail": "own canary department was not found",
                }
            )
        for name in names:
            token = name.removeprefix(PREFIX).removesuffix("__")
            owner = owners.get(token)
            if owner is None or owner.slug != tenant.slug:
                findings.append(
                    {
                        "tenant": tenant.slug,
                        "ok": False,
                        "code": "foreign_canary",
                        "detail": f"canary {name!r} belongs to {owner.slug if owner else 'unknown'}",
                    }
                )
    return findings
