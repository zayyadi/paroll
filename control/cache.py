"""Cache key namespacing.

Applied as Django's ``KEY_FUNCTION`` for every cache backend. When no tenant is
bound the key is unchanged, so platform caches (sessions, rate limits, plans)
behave exactly as before.
"""

from __future__ import annotations

from django.core.cache.backends.base import default_key_func

from control.db import get_tenant


def tenant_key_function(key, key_prefix, version) -> str:
    base = default_key_func(key, key_prefix, version)
    tenant = get_tenant()
    if tenant is None:
        return base
    return f"t:{tenant.slug}:{base}"
