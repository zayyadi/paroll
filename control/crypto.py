"""Encryption for per-tenant database credentials.

The control plane stores each tenant's database password so workers can bind a
connection at request time. That password must never sit in plaintext in a
backup or a support dump, so it is encrypted with Fernet (AES-128-CBC + HMAC).

Key material comes from ``TENANT_SECRET_KEY`` when set (a urlsafe-base64
32-byte key, suitable for Docker/SOPS)::

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Otherwise the key is derived from ``SECRET_KEY`` with a domain separator. The
derived form is fine for a single-VPS deployment but means rotating
``SECRET_KEY`` also invalidates stored credentials; set ``TENANT_SECRET_KEY``
before the first production tenant to keep those rotations independent.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

_DERIVATION_SALT = b"paroll/tenant-db-credentials/v1"


def _fernet() -> Fernet:
    configured = getattr(settings, "TENANT_SECRET_KEY", "") or ""
    if configured:
        key = configured.encode()
        try:
            return Fernet(key)
        except (ValueError, TypeError) as exc:  # malformed key, fail loudly
            raise ImproperlyConfigured(
                "TENANT_SECRET_KEY must be a urlsafe-base64 32-byte Fernet key."
            ) from exc

    secret = getattr(settings, "SECRET_KEY", "")
    if not secret:
        raise ImproperlyConfigured("SECRET_KEY is required to derive tenant keys.")
    digest = hashlib.sha256(secret.encode() + _DERIVATION_SALT).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(value: str) -> str:
    """Encrypt a secret for storage in a ``TextField``."""
    if value is None:
        return ""
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    """Decrypt a value produced by :func:`encrypt`."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ImproperlyConfigured(
            "Stored tenant credential cannot be decrypted with the current key. "
            "Was TENANT_SECRET_KEY or SECRET_KEY rotated without re-encrypting?"
        ) from exc
