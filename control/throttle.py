"""Cheap cache-backed throttles for public endpoints.

Signup is the expensive path: each accepted request eventually creates a role,
a database and a bucket. Nothing expensive happens before email verification,
and this throttle keeps that verification queue honest.
"""

from __future__ import annotations

from django.core.cache import cache

SIGNUP_LIMIT_PER_HOUR = 10


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_CF_CONNECTING_IP") or request.META.get(
        "HTTP_X_FORWARDED_FOR", ""
    )
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "0.0.0.0")


def signup_allowed(request, limit: int = SIGNUP_LIMIT_PER_HOUR) -> bool:
    ip = _client_ip(request)
    key = f"control:signup:ip:{ip}"
    if cache.add(key, 1, timeout=3600):
        return True
    try:
        count = cache.incr(key)
    except ValueError:  # key expired between add and incr
        cache.add(key, 1, timeout=3600)
        return True
    return count <= limit
