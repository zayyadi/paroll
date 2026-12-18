"""Signup and onboarding orchestration (no HTTP concerns)."""

from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import IntegrityError, transaction
from django.utils.text import slugify

from control.crypto import encrypt
from control.lookup import reserved_slugs
from control.models import (
    Plan,
    ProvisioningEvent,
    Tenant,
    TenantState,
    new_database_identifiers,
    new_database_password,
)
from control.state import transition

logger = logging.getLogger(__name__)

VERIFY_SALT = "control.verify-email"
VERIFY_MAX_AGE = 60 * 60 * 24 * 3  # three days


class SignupError(Exception):
    """A signup cannot proceed (duplicate email, taken name, ...)."""


def employment_band_label(value: str) -> str:
    return dict(
        [
            ("1-10", "1-10 employees"),
            ("11-50", "11-50 employees"),
            ("51-200", "51-200 employees"),
            ("201-500", "201-500 employees"),
            ("500+", "500+ employees"),
        ]
    ).get(value, value)


def make_tenant_slug(company_name: str) -> str:
    """A unique, host-safe label derived from the company name."""
    base = slugify(company_name)[:40].strip("-") or "workspace"
    if base in reserved_slugs():
        base = f"{base}-hq"
    candidate = base
    counter = 1
    while Tenant.objects.filter(slug=candidate).exists():
        counter += 1
        candidate = f"{base}-{counter}"[:63]
    return candidate


def split_name(full_name: str) -> tuple[str, str]:
    parts = [part for part in (full_name or "").strip().split() if part]
    if not parts:
        return "", ""
    return parts[0][:50], " ".join(parts[1:])[:50]


@transaction.atomic
def create_signup(
    *,
    company_name: str,
    owner_email: str,
    password: str,
    full_name: str = "",
    phone: str = "",
    industry: str = "",
    employee_band: str = "",
    plan: Plan | None = None,
) -> Tenant:
    """Create the platform rows for a new workspace.

    No database is created here: the row starts in ``requested`` and only the
    provisioning saga may move it forward.
    """
    from company.models import Company

    email = owner_email.strip().lower()
    name = company_name.strip()
    if not name:
        raise SignupError("Company name is required.")
    if not email:
        raise SignupError("Work email is required.")

    User = get_user_model()
    if User.objects.filter(email__iexact=email).exists():
        raise SignupError(
            "An account with this email already exists. Sign in and create another workspace."
        )
    if Company.objects.filter(name__iexact=name).exists():
        raise SignupError(
            "A workspace with this company name already exists. Add a distinguishing word."
        )

    first_name, last_name = split_name(full_name)

    try:
        with transaction.atomic():
            company = Company.objects.create(name=name)
            user = User.objects.create_user(
                email=email,
                password=password,
                first_name=first_name,
                last_name=last_name,
                company=company,
                active_company=company,
            )
            # The workspace owner is the first administrator: mark the
            # membership as owner and grant the Admin role so the dashboard
            # and payroll screens are usable immediately.
            from django.contrib.auth.models import Group

            from company.models import CompanyMembership

            CompanyMembership.objects.filter(user=user, company=company).update(
                role=CompanyMembership.ROLE_OWNER,
                is_default=True,
            )
            admin_group = Group.objects.filter(name="Admin").first()
            if admin_group is not None:
                user.groups.add(admin_group)
            db_name, db_user = new_database_identifiers()
            tenant = Tenant.objects.create(
                company=company,
                slug=make_tenant_slug(name),
                state=TenantState.REQUESTED,
                db_name=db_name,
                db_user=db_user,
                db_password_encrypted=encrypt(new_database_password()),
                db_host=getattr(settings, "TENANT_DB_HOST", ""),
                db_port=int(getattr(settings, "TENANT_DB_PORT", 5432)),
                plan=plan,
                owner=user,
                owner_email=email,
                owner_name=full_name.strip()[:150],
                industry=industry[:80],
                employee_band=employee_band[:20],
            )
    except IntegrityError as exc:
        raise SignupError("That email or company name is already in use.") from exc

    ProvisioningEvent.objects.create(
        tenant=tenant,
        step="signup",
        status=ProvisioningEvent.Status.OK,
        message=f"phone={phone[:30]}" if phone else "",
        actor="signup",
    )
    return tenant


def verification_token(tenant: Tenant) -> str:
    return signing.dumps(
        {"t": tenant.pk, "e": tenant.owner_email},
        salt=VERIFY_SALT,
        compress=True,
    )


def tenant_from_token(token: str) -> Tenant:
    try:
        payload = signing.loads(token, salt=VERIFY_SALT, max_age=VERIFY_MAX_AGE)
    except signing.BadSignature as exc:
        raise SignupError("This confirmation link is invalid or has expired.") from exc
    tenant = Tenant.objects.select_related("company", "plan", "owner").get(
        pk=payload.get("t")
    )
    if payload.get("e", "").lower() != tenant.owner_email.lower():
        raise SignupError("This confirmation link does not match the workspace.")
    return tenant


def verify_email(tenant: Tenant) -> Tenant:
    """Move a requested workspace to validated and enqueue provisioning."""
    if tenant.state == TenantState.REQUESTED:
        transition(tenant, TenantState.VALIDATED, reason="email confirmed", actor="signup")
    elif tenant.state not in {
        TenantState.VALIDATED,
        TenantState.AWAITING_PAYMENT,
        TenantState.PROVISIONING,
        TenantState.SEEDING,
        TenantState.READY,
    }:
        raise SignupError(f"Workspace is {tenant.state} and cannot be confirmed.")
    enqueue_provisioning(tenant)
    return tenant


def enqueue_provisioning(tenant: Tenant) -> None:
    """Queue the saga, falling back to synchronous execution in development.

    Synchronous fallback exists so a local checkout with no worker still ends
    with a usable workspace; it is never enabled in production.
    """
    from control.tasks import provision_tenant_task

    if getattr(settings, "TENANCY_PROVISION_SYNC", False):
        from control.provisioning.steps import provision_tenant

        provision_tenant(tenant.pk, actor="sync")
        return

    try:
        provision_tenant_task.delay(tenant.pk)
        ProvisioningEvent.objects.create(
            tenant=tenant,
            step="enqueue",
            status=ProvisioningEvent.Status.OK,
            actor="signup",
        )
    except Exception:
        if not getattr(settings, "DEBUG", False):
            raise
        logger.warning("broker unavailable; provisioning %s synchronously", tenant.slug)
        from control.provisioning.steps import provision_tenant

        provision_tenant(tenant.pk, actor="sync")


def subscription_for(tenant: Tenant):
    return getattr(tenant, "subscription", None)
