"""Tenant lookup by host, with a short cache in front of the registry."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache

CACHE_PREFIX = "control:tenant"
CACHE_SECONDS = 30


def normalize_host(host: str) -> str:
    """Lowercase a Host header and drop any port."""
    return (host or "").split(":", 1)[0].strip().lower().rstrip(".")


def base_domain() -> str:
    return normalize_host(getattr(settings, "TENANT_BASE_DOMAIN", ""))


def reserved_slugs() -> set[str]:
    configured = getattr(settings, "TENANT_RESERVED_SLUGS", None)
    if configured:
        return {slug.lower() for slug in configured}
    return {
        "www",
        "app",
        "api",
        "admin",
        "static",
        "media",
        "docs",
        "status",
        "support",
        "help",
        "mail",
        "smtp",
        "start",
        "signup",
        "login",
    }


def slug_from_host(host: str) -> str | None:
    """Return the tenant label for ``slug.<base>``, else ``None``.

    A bare host (``paroll.ng``, ``localhost``, a bare IP) is the platform, not
    a tenant. Anything at or below a reserved label is also platform.
    """
    host = normalize_host(host)
    base = base_domain()
    if not host or not base:
        return None
    if host == base:
        return None
    suffix = "." + base
    if not host.endswith(suffix):
        # A customer's own domain: resolved by an explicit CustomDomain
        # mapping in the future; never guessed from the host string.
        return None
    label = host[: -len(suffix)]
    if not label or "." in label:
        return None
    if label in reserved_slugs():
        return None
    return label


def get_tenant_by_slug(slug: str):
    """Cached tenant lookup. Returns ``None`` when the slug is unknown."""
    from control.models import Tenant

    key = f"{CACHE_PREFIX}:{slug}"
    tenant = cache.get(key)
    if tenant is not None:
        return tenant
    tenant = (
        Tenant.objects.select_related("company")
        .filter(slug=slug)
        .only(
            "id",
            "slug",
            "state",
            "db_name",
            "db_user",
            "db_password_encrypted",
            "db_host",
            "db_port",
            "company_id",
            "company__name",
        )
        .first()
    )
    if tenant is not None:
        cache.set(key, tenant, CACHE_SECONDS)
    return tenant


def invalidate_tenant_cache(slug: str) -> None:
    cache.delete(f"{CACHE_PREFIX}:{slug}")
