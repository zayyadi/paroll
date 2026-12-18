from __future__ import annotations

import os

from core.settings import *  # noqa: F401,F403


def _env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = _env_bool("USE_X_FORWARDED_HOST", True)

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = _env_bool("CSRF_COOKIE_SECURE", not DEBUG)
SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", not DEBUG)
# Container healthchecks probe gunicorn/daphne over plain HTTP on localhost;
# redirecting them to HTTPS makes every probe fail.
SECURE_REDIRECT_EXEMPT = [r"^health/$", r"^ready/$"]
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0" if DEBUG else "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS", not DEBUG
)
SECURE_HSTS_PRELOAD = _env_bool("SECURE_HSTS_PRELOAD", not DEBUG)

# SaaS defaults
MULTI_COMPANY_MEMBERSHIP_ENABLED = _env_bool("MULTI_COMPANY_MEMBERSHIP_ENABLED", True)
SAAS_ENFORCE_ACTIVE_COMPANY = _env_bool("SAAS_ENFORCE_ACTIVE_COMPANY", True)
ACCOUNTING_SUPERUSER_ONLY_UNTIL_TENANT_SCOPED = _env_bool(
    "ACCOUNTING_SUPERUSER_ONLY_UNTIL_TENANT_SCOPED",
    True,
)

# Tenant subdomains are wildcards: one certificate, one DNS record, every
# workspace served. Django needs both the host and the CSRF origin.
TENANT_BASE_DOMAIN = os.getenv("TENANT_BASE_DOMAIN", TENANT_BASE_DOMAIN)
if TENANT_BASE_DOMAIN:
    wildcard_host = f".{TENANT_BASE_DOMAIN}"
    if wildcard_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(wildcard_host)
    wildcard_origin = f"https://*.{TENANT_BASE_DOMAIN}"
    if wildcard_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(wildcard_origin)
    if f"http://*.{TENANT_BASE_DOMAIN}" not in CSRF_TRUSTED_ORIGINS and DEBUG:
        CSRF_TRUSTED_ORIGINS.append(f"http://*.{TENANT_BASE_DOMAIN}")
