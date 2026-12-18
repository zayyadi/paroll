"""Host-based tenant resolution.

Tenant identity comes from the ``Host`` header, never from a session or a
query parameter. That gives cookie isolation for free and makes per-tenant
rate limits and log attribution possible.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.shortcuts import render

from control.db import reset_tenant_alias, set_tenant, tenant_context
from control.lookup import get_tenant_by_slug, slug_from_host
from control.models import TenantState

logger = logging.getLogger(__name__)

EXEMPT_PREFIXES = ("/health", "/ready", "/static/", "/media/", "/favicon.ico")


class TenantHostMiddleware:
    """Resolve ``<slug>.<base>`` to a tenant and bind its database.

    Platform hosts (the bare domain, ``www``, the API host, localhost) pass
    through untouched. An unknown subdomain is a 404, not a fallback to a
    default tenant — falling back is how cross-tenant leaks start.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.tenant = None
        try:
            try:
                tenant = self._resolve(request)
            except TenantNotFound:
                return render(request, "404.html", status=404)
            if tenant is None:
                return self.get_response(request)

            request.tenant = tenant
            if tenant.state == TenantState.SUSPENDED:
                return self._suspended(request, tenant)
            if tenant.state != TenantState.READY and not getattr(
                settings, "TENANCY_ALLOW_UNREADY_HOSTS", False
            ):
                return self._not_ready(request, tenant)
            if getattr(settings, "TENANCY_MODE", "shared") != "isolated":
                # Shared-schema mode: resolve for display/logging only.
                return self.get_response(request)

            with tenant_context(tenant):
                return self.get_response(request)
        finally:
            reset_tenant_alias()
            set_tenant(None)

    # -- resolution ------------------------------------------------------

    def _resolve(self, request):
        host_slug = slug_from_host(request.get_host())
        if host_slug is None and getattr(settings, "DEBUG", False):
            header_slug = request.headers.get("X-Tenant-Slug", "")
            if getattr(settings, "TENANCY_DEV_HEADER", False) and header_slug:
                host_slug = header_slug.strip().lower()
        if not host_slug:
            return None

        tenant = get_tenant_by_slug(host_slug)
        if tenant is None:
            logger.info("unknown tenant host", extra={"slug": host_slug})
            raise TenantNotFound(host_slug)
        return tenant

    # -- responses -------------------------------------------------------

    def _suspended(self, request, tenant):
        if request.path.startswith(EXEMPT_PREFIXES):
            return self.get_response(request)
        return render(
            request,
            "control/suspended.html",
            {"tenant": tenant},
            status=402,
        )

    def _not_ready(self, request, tenant):
        if request.path.startswith(EXEMPT_PREFIXES):
            return self.get_response(request)
        return render(
            request,
            "control/not_ready.html",
            {"tenant": tenant},
            status=503,
        )


class TenantNotFound(Exception):
    """A tenant subdomain that does not exist in the registry."""

    def __init__(self, slug: str = ""):
        self.slug = slug
        super().__init__(f"Unknown tenant: {slug}")
