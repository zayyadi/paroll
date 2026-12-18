"""The provisioning saga, step by step.

Every step is idempotent: it checks for the artefact it creates (role,
database, row) before creating it, so retrying after a worker death resumes
rather than duplicating. Compensation is explicit in :func:`deprovision`.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from control import state as state_machine
from control.db import TENANT_ALIAS, tenant_context
from control.lookup import invalidate_tenant_cache
from control.models import (
    ProvisioningEvent,
    Subscription,
    Tenant,
    TenantState,
)
from control.provisioning import database
from control.provisioning.template import template_name, template_owner

logger = logging.getLogger(__name__)


class ProvisioningFailed(Exception):
    """A saga step failed; the tenant is left in ``failed`` with a reason."""


@dataclass
class Step:
    name: str
    run: callable


def _run_step(tenant: Tenant, step: Step, actor: str) -> None:
    started = time.monotonic()
    state_machine.record_event(tenant, step.name, ProvisioningEvent.Status.STARTED, actor=actor)
    try:
        step.run(tenant)
    except Exception as exc:
        duration = int((time.monotonic() - started) * 1000)
        state_machine.record_event(
            tenant,
            step.name,
            ProvisioningEvent.Status.FAILED,
            str(exc),
            duration_ms=duration,
            actor=actor,
        )
        raise
    duration = int((time.monotonic() - started) * 1000)
    state_machine.record_event(
        tenant,
        step.name,
        ProvisioningEvent.Status.OK,
        duration_ms=duration,
        actor=actor,
    )


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def _validate(tenant: Tenant) -> None:
    if tenant.company_id is None:
        raise ProvisioningFailed("tenant has no company row")
    database.validate_identifier(tenant.db_name)
    database.validate_identifier(tenant.db_user)

    name = template_name()
    if not database.database_exists(name):
        raise ProvisioningFailed(
            f"template database {name!r} is missing; run `manage.py build_tenant_template`"
        )
    if database.allows_connections(name):
        raise ProvisioningFailed(
            f"template {name!r} still allows connections; new clones would block on it"
        )


def _create_database(tenant: Tenant) -> None:
    password = tenant.database_password
    if not password:
        raise ProvisioningFailed("tenant has no database password")

    if database.role_exists(tenant.db_user):
        database.rotate_role_password(tenant.db_user, password)
    else:
        database.create_role(tenant.db_user, password)

    if not database.database_exists(tenant.db_name):
        database.create_database_from_template(
            tenant.db_name,
            owner=tenant.db_user,
            template=template_name(),
        )


def _apply_grants(tenant: Tenant) -> None:
    database.apply_grants(
        tenant.db_name,
        tenant.db_user,
        owner=template_owner(),
    )


def _seed_tenant(tenant: Tenant) -> None:
    """Create the tenant-local rows for the company and its owner.

    The company primary key is shared with the platform row on purpose: a
    ``company_id`` stored in a business table then resolves inside the tenant
    database without a cross-database join.
    """
    if tenant.state != TenantState.SEEDING:
        state_machine.transition(tenant, TenantState.SEEDING, actor="provisioner")

    from company.models import Company, CompanyMembership
    from django.contrib.auth.hashers import make_password
    from users.models import CustomUser

    company = tenant.company
    with tenant_context(tenant):
        Company.objects.using(TENANT_ALIAS).update_or_create(
            pk=company.pk,
            defaults={
                "name": company.name,
                "slug": company.slug,
                "is_active": True,
            },
        )

        if tenant.owner_id:
            owner = CustomUser.objects.using(TENANT_ALIAS).filter(pk=tenant.owner_id).first()
            defaults = {
                "email": tenant.owner_email or (owner.email if owner else ""),
                "first_name": (owner.first_name if owner else "") or tenant.owner_name,
                "last_name": owner.last_name if owner else "",
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
                "company_id": company.pk,
                "active_company_id": company.pk,
                # Authentication happens on the platform host; the tenant row
                # is a shadow that must never accept a password.
                "password": make_password(None),
            }
            CustomUser.objects.using(TENANT_ALIAS).update_or_create(
                pk=tenant.owner_id,
                defaults=defaults,
            )
            CompanyMembership.objects.using(TENANT_ALIAS).update_or_create(
                user_id=tenant.owner_id,
                company_id=company.pk,
                defaults={
                    "role": CompanyMembership.ROLE_OWNER,
                    "is_default": True,
                },
            )

        if getattr(settings, "TENANT_SEED_CHART_OF_ACCOUNTS", True):
            from accounting.models import Account
            from django.core.management import call_command

            if not Account.objects.using(TENANT_ALIAS).filter(company_id=company.pk).exists():
                call_command(
                    "create_initial_accounts",
                    "--company-id",
                    str(company.pk),
                    verbosity=0,
                )

        # Migration 0035's backfill creates a placeholder "Default Company"
        # when it runs against an empty database, which every tenant clone is.
        # Delete it with raw SQL: the ORM collector would walk relations into
        # platform-only models (control.Tenant) that do not exist here.
        placeholders = list(
            Company.objects.using(TENANT_ALIAS)
            .exclude(pk=company.pk)
            .filter(
                name="Default Company",
                users__isnull=True,
                memberships__isnull=True,
                employees__isnull=True,
            )
            .values_list("pk", flat=True)
        )
        if placeholders:
            from django.db import connections

            with connections[TENANT_ALIAS].cursor() as cur:
                cur.execute(
                    "DELETE FROM company_company WHERE id = ANY(%s)",
                    [placeholders],
                )


def _smoke_test(tenant: Tenant) -> None:
    """Prove the tenant database is real, reachable and empty of other tenants."""
    with database.connect(
        tenant.db_name, user=tenant.db_user, password=tenant.database_password
    ) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        current = cur.fetchone()[0]
        if current != tenant.db_name:
            raise ProvisioningFailed(
                f"connected to {current!r} instead of {tenant.db_name!r}"
            )
        cur.execute("SELECT count(*) FROM company_company")
        count = cur.fetchone()[0]
        if count != 1:
            raise ProvisioningFailed(
                f"tenant database holds {count} companies; expected exactly 1"
            )

    if getattr(settings, "TENANCY_VERIFY_ROLE_ISOLATION", False):
        platform_db = settings.DATABASES["default"]["NAME"]
        database.assert_role_cannot_reach(
            tenant.db_user,
            tenant.database_password,
            platform_db,
        )


def _activate(tenant: Tenant) -> None:
    if tenant.state != TenantState.READY:
        state_machine.transition(tenant, TenantState.READY, actor="provisioner")
    invalidate_tenant_cache(tenant.slug)
    _ensure_subscription(tenant)


def _ensure_subscription(tenant: Tenant) -> None:
    if not tenant.plan_id:
        return
    from datetime import timedelta

    now = timezone.now()
    trial_end = now + timedelta(days=tenant.plan.trial_days)
    Subscription.objects.get_or_create(
        tenant=tenant,
        defaults={
            "plan": tenant.plan,
            "status": Subscription.Status.TRIALING,
            "seats": tenant.plan.seats_included,
            "trial_ends_at": trial_end,
            "current_period_start": now,
            "current_period_end": trial_end,
            "next_charge_at": trial_end,
        },
    )


STEPS = [
    Step("validate", _validate),
    Step("database", _create_database),
    Step("grants", _apply_grants),
    Step("seed", _seed_tenant),
    Step("smoke", _smoke_test),
    Step("activate", _activate),
]


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def provision_tenant(tenant_id: int, *, actor: str = "system") -> Tenant:
    """Run (or resume) the provisioning saga for one tenant."""
    tenant = Tenant.objects.select_related("company", "plan", "owner").get(pk=tenant_id)
    if tenant.state == TenantState.READY:
        return tenant

    resume_states = {
        TenantState.PROVISIONING,
        TenantState.SEEDING,
    }
    if tenant.state not in resume_states:
        if tenant.state not in state_machine.RETRYABLE_STATES:
            raise ProvisioningFailed(
                f"{tenant.slug} is {tenant.state}; provisioning cannot start from here"
            )
        state_machine.transition(
            tenant,
            TenantState.PROVISIONING,
            reason="provisioning started",
            actor=actor,
        )

    try:
        for step in STEPS:
            _run_step(tenant, step, actor)
    except Exception as exc:
        logger.exception("provisioning failed for %s", tenant.slug)
        tenant.refresh_from_db()
        # ``activate`` may have already moved the row to ready before a
        # non-critical step (subscription, email) failed; never mask that.
        if tenant.state != TenantState.FAILED and state_machine.can_transition(
            tenant.state, TenantState.FAILED
        ):
            with transaction.atomic():
                state_machine.transition(
                    tenant,
                    TenantState.FAILED,
                    reason=str(exc),
                    actor=actor,
                )
        invalidate_tenant_cache(tenant.slug)
        raise

    tenant.refresh_from_db()
    invalidate_tenant_cache(tenant.slug)
    _send_welcome_email(tenant)
    return tenant


def _send_welcome_email(tenant: Tenant) -> None:
    if getattr(settings, "TENANCY_SEND_WELCOME_EMAIL", True) is False:
        return
    try:
        from control.emails import send_welcome_email

        send_welcome_email(tenant)
    except Exception:  # welcome email must not fail a ready tenant
        logger.exception("welcome email failed for %s", tenant.slug)


def deprovision_tenant(tenant_id: int, *, actor: str = "system") -> Tenant:
    """Drop a tenant's database and role, then mark the record deleted."""
    tenant = Tenant.objects.get(pk=tenant_id)
    if tenant.state == TenantState.DELETED:
        return tenant
    if tenant.state != TenantState.DELETING:
        state_machine.transition(tenant, TenantState.DELETING, actor=actor)

    try:
        database.drop_database(tenant.db_name)
        database.drop_role(tenant.db_user)
    except Exception as exc:
        state_machine.record_event(
            tenant,
            "deprovision",
            ProvisioningEvent.Status.FAILED,
            str(exc),
            actor=actor,
        )
        raise

    tenant.db_password_encrypted = ""
    tenant.save(update_fields=["db_password_encrypted", "updated_at"])
    state_machine.transition(tenant, TenantState.DELETED, actor=actor)
    invalidate_tenant_cache(tenant.slug)
    return tenant
