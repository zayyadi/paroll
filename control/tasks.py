"""Celery tasks for the control plane.

All tasks take a tenant id, never a model instance, and bind the tenant
context themselves. A task never guesses which tenant it is for.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from control.models import (
    ProvisioningEvent,
    Subscription,
    Tenant,
    TenantState,
)

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    name="control.provision_tenant",
    max_retries=2,
    acks_late=True,
    reject_on_worker_lost=True,
)
def provision_tenant_task(self, tenant_id: int, actor: str = "celery"):
    from control.provisioning.steps import ProvisioningFailed, provision_tenant

    try:
        tenant = provision_tenant(tenant_id, actor=actor)
    except ProvisioningFailed as exc:
        # Deterministic failures (bad template, missing company) are not
        # retried; the reconciler and the admin retry action exist for those.
        logger.error("provisioning rejected for tenant %s: %s", tenant_id, exc)
        return {"tenant": tenant_id, "ok": False, "error": str(exc)}
    except Exception as exc:
        logger.exception("provisioning crashed for tenant %s", tenant_id)
        if self.request.retries >= self.max_retries:
            return {"tenant": tenant_id, "ok": False, "error": str(exc)}
        raise self.retry(exc=exc, countdown=30 * (self.request.retries + 1))
    return {"tenant": tenant_id, "ok": True, "state": tenant.state}


@shared_task(name="control.deprovision_tenant")
def deprovision_tenant_task(tenant_id: int, actor: str = "celery"):
    from control.provisioning.steps import deprovision_tenant

    tenant = deprovision_tenant(tenant_id, actor=actor)
    return {"tenant": tenant_id, "state": tenant.state}


@shared_task(name="control.reconcile_tenants")
def reconcile_tenants_task(stuck_after_minutes: int = 15):
    """Re-queue tenants whose worker died mid-provision.

    Only rows that have been in a provisioning state longer than the timeout
    are touched; a healthy in-flight provision is left alone.
    """
    cutoff = timezone.now() - timedelta(minutes=stuck_after_minutes)
    stuck = Tenant.objects.filter(
        state__in=[TenantState.PROVISIONING, TenantState.SEEDING],
        updated_at__lt=cutoff,
    )
    queued = 0
    for tenant in stuck.iterator():
        ProvisioningEvent.objects.create(
            tenant=tenant,
            step="reconcile",
            status=ProvisioningEvent.Status.STARTED,
            message=f"stuck in {tenant.state} since {tenant.updated_at}",
            actor="reconciler",
        )
        provision_tenant_task.delay(tenant.pk)
        queued += 1
    return {"queued": queued}


@shared_task(name="control.charge_due_subscriptions")
def charge_due_subscriptions_task(limit: int = 50):
    """Drive the billing clock.

    Paystack does not retry failed subscription charges, so Paroll charges the
    stored authorization code itself and owns dunning.
    """
    from control.integrations import paystack

    if not paystack.is_configured():
        return {"charged": 0, "reason": "paystack not configured"}

    now = timezone.now()
    due = (
        Subscription.objects.select_related("tenant", "plan")
        .filter(
            status__in=[Subscription.Status.TRIALING, Subscription.Status.ACTIVE],
            next_charge_at__lte=now,
        )
        .exclude(paystack_authorization_code="")
        .order_by("next_charge_at")[:limit]
    )

    charged = 0
    for subscription in due:
        amount_kobo = int(subscription.plan.monthly_price_ngn * 100)
        if amount_kobo <= 0:
            continue
        try:
            result = paystack.charge_authorization(
                authorization_code=subscription.authorization_code,
                email=subscription.tenant.owner_email,
                amount_kobo=amount_kobo,
                reference=f"paroll-{subscription.tenant.slug}-{int(now.timestamp())}",
                metadata={"tenant_id": subscription.tenant_id},
            )
        except Exception as exc:
            logger.warning("charge failed for %s: %s", subscription.tenant.slug, exc)
            subscription.failed_charge_count += 1
            subscription.status = Subscription.Status.PAST_DUE
            subscription.save(update_fields=["failed_charge_count", "status", "updated_at"])
            continue

        if result.get("status"):
            period_end = now + timedelta(days=30)
            subscription.status = Subscription.Status.ACTIVE
            subscription.current_period_start = now
            subscription.current_period_end = period_end
            subscription.next_charge_at = period_end
            subscription.last_charge_at = now
            subscription.last_charge_reference = result.get("reference", "")
            subscription.failed_charge_count = 0
            subscription.save()
            charged += 1
        else:
            subscription.failed_charge_count += 1
            subscription.status = Subscription.Status.PAST_DUE
            subscription.save(update_fields=["failed_charge_count", "status", "updated_at"])

    return {"charged": charged}


@shared_task(name="control.backup_tenants")
def backup_tenants_task(limit: int | None = None):
    """Nightly encrypted logical backup of every ready tenant."""
    from django.conf import settings as django_settings

    if not getattr(django_settings, "TENANT_BACKUP_ENABLED", True):
        return {"skipped": "TENANT_BACKUP_ENABLED is false"}
    from control.backups.dump import dump_due_tenants

    summary = dump_due_tenants(limit=limit)
    if summary["failed"]:
        logger.error("tenant backups failed: %s", summary["failed"])
    return summary


@shared_task(name="control.restore_drill")
def restore_drill_task(limit: int = 1):
    """Prove one backup restores, by restoring it to a scratch database."""
    from control.backups.files import list_manifests
    from control.backups.restore import RestoreError, drill_tenant

    candidates = [
        tenant
        for tenant in Tenant.objects.filter(state=TenantState.READY).order_by("?")[: max(limit * 5, 5)]
        if list_manifests(tenant.slug)
    ]
    drilled, failed = 0, []
    for tenant in candidates[:limit]:
        try:
            drill_tenant(tenant)
            drilled += 1
        except RestoreError as exc:
            failed.append({"slug": tenant.slug, "error": str(exc)})
    if failed:
        logger.error("restore drills failed: %s", failed)
    return {"drilled": drilled, "failed": failed}
