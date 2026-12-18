"""Transactional email for the signup and provisioning flow."""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

logger = logging.getLogger(__name__)


def _from_address() -> str:
    return getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@paroll.ng")


def send_verification_email(request, tenant, token: str) -> int:
    path = reverse("control:verify", kwargs={"token": token})
    url = request.build_absolute_uri(path)
    context = {"tenant": tenant, "verify_url": url}
    subject = "Confirm your PayNest workspace"
    body = render_to_string("control/email/verify.txt", context)
    html = render_to_string("control/email/verify.html", context)
    return send_mail(subject, body, _from_address(), [tenant.owner_email], html_message=html)


def send_welcome_email(tenant) -> int:
    context = {"tenant": tenant, "workspace_url": tenant.base_url}
    subject = f"Your workspace is ready — {tenant.company.name}"
    body = render_to_string("control/email/welcome.txt", context)
    html = render_to_string("control/email/welcome.html", context)
    return send_mail(subject, body, _from_address(), [tenant.owner_email], html_message=html)
