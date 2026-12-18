"""Paystack client for one-off charges and webhook verification.

Deliberately small: the platform only needs (a) initialize a checkout,
(b) verify a webhook, and (c) charge a stored authorization code. Plans are
NOT used for recurring billing because they are fixed-amount and Paroll's
prices are per-seat.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from decimal import Decimal

from django.conf import settings

logger = logging.getLogger(__name__)

API_BASE = "https://api.paystack.co"


def is_configured() -> bool:
    return bool(getattr(settings, "PAYSTACK_SECRET_KEY", ""))


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
        "Content-Type": "application/json",
    }


def _post(path: str, payload: dict) -> dict:
    import requests

    response = requests.post(
        f"{API_BASE}{path}",
        json=payload,
        headers=_headers(),
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def _get(path: str, params: dict | None = None) -> dict:
    import requests

    response = requests.get(
        f"{API_BASE}{path}",
        params=params,
        headers=_headers(),
        timeout=15,
    )
    response.raise_for_status()
    return response.json()


def initialize_transaction(
    *,
    email: str,
    amount_kobo: int,
    reference: str,
    callback_url: str,
    metadata: dict | None = None,
) -> dict:
    """Create a checkout and return ``{authorization_url, access_code, reference}``."""
    payload = {
        "email": email,
        "amount": amount_kobo,
        "reference": reference,
        "callback_url": callback_url,
        "metadata": metadata or {},
    }
    body = _post("/transaction/initialize", payload)
    data = body.get("data") or {}
    return {
        "authorization_url": data.get("authorization_url", ""),
        "access_code": data.get("access_code", ""),
        "reference": data.get("reference", reference),
        "raw": body,
    }


def verify_transaction(reference: str) -> dict:
    body = _get(f"/transaction/verify/{reference}")
    return body.get("data") or {}


def charge_authorization(
    *,
    authorization_code: str,
    email: str,
    amount_kobo: int,
    reference: str,
    metadata: dict | None = None,
) -> dict:
    payload = {
        "authorization_code": authorization_code,
        "email": email,
        "amount": amount_kobo,
        "reference": reference,
        "metadata": metadata or {},
    }
    body = _post("/transaction/charge_authorization", payload)
    return body.get("data") or {}


def verify_webhook_signature(raw_body: bytes, headers) -> bool:
    """Verify both Paystack webhook signature formats.

    Legacy: ``x-paystack-signature`` = hex HMAC-SHA512(body).
    Current: ``Paystack-Signature: t=<unix>,v1=<hex HMAC-SHA512(t + "." + body)>``
    with a five-minute tolerance. Events are deduplicated by the caller on
    ``(event, data.id)`` because Paystack sends no stable event id header.
    """
    secret = getattr(settings, "PAYSTACK_SECRET_KEY", "")
    if not secret:
        return False

    current = headers.get("Paystack-Signature", "")
    if current:
        parts = dict(
            piece.split("=", 1) for piece in current.split(",") if "=" in piece
        )
        timestamp = parts.get("t", "")
        signature = parts.get("v1", "")
        if not timestamp or not signature:
            return False
        try:
            age = abs(int(time.time()) - int(timestamp))
        except (TypeError, ValueError):
            return False
        tolerance = getattr(settings, "PAYSTACK_WEBHOOK_TOLERANCE_SECONDS", 300)
        if age > tolerance:
            return False
        signed = timestamp.encode() + b"." + raw_body
        expected = hmac.new(secret.encode(), signed, hashlib.sha512).hexdigest()
        return hmac.compare_digest(expected, signature)

    legacy = headers.get("x-paystack-signature", "")
    if not legacy:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, legacy)


def amount_for_plan(plan) -> int:
    return int(Decimal(plan.monthly_price_ngn) * 100)
