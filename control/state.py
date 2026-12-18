"""The tenant state machine.

Exactly one function writes ``Tenant.state``: :func:`transition`. It takes a
row lock, validates the edge, stamps the relevant timestamp and appends a
``ProvisioningEvent`` in the same transaction. Any other writer makes the
machine decorative, so keep it that way.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from control.models import ProvisioningEvent, Tenant, TenantState

#: Allowed edges. Anything not listed here is a programming error.
ALLOWED: dict[str, set[str]] = {
    TenantState.REQUESTED: {
        TenantState.VALIDATED,
        TenantState.FAILED,
        TenantState.DELETING,
    },
    TenantState.VALIDATED: {
        TenantState.AWAITING_PAYMENT,
        TenantState.PROVISIONING,
        TenantState.FAILED,
        TenantState.DELETING,
    },
    TenantState.AWAITING_PAYMENT: {
        TenantState.PROVISIONING,
        TenantState.FAILED,
        TenantState.DELETING,
    },
    TenantState.PROVISIONING: {
        TenantState.SEEDING,
        TenantState.FAILED,
    },
    TenantState.SEEDING: {
        TenantState.READY,
        TenantState.FAILED,
    },
    TenantState.READY: {
        TenantState.SUSPENDED,
        TenantState.DELETING,
    },
    # A failed provision may be retried or purged.
    TenantState.FAILED: {
        TenantState.PROVISIONING,
        TenantState.DELETING,
    },
    TenantState.SUSPENDED: {
        TenantState.READY,
        TenantState.DELETING,
    },
    TenantState.DELETING: {
        TenantState.DELETED,
        TenantState.FAILED,
    },
    TenantState.DELETED: set(),
}

#: States in which a tenant subdomain may serve traffic.
LIVE_STATES = {TenantState.READY, TenantState.SUSPENDED}

#: States in which provisioning work may be (re)started.
RETRYABLE_STATES = {
    TenantState.VALIDATED,
    TenantState.AWAITING_PAYMENT,
    TenantState.FAILED,
}


class InvalidTransition(Exception):
    """Raised when a caller attempts an edge the machine does not allow."""


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED.get(current, set())


def transition(
    tenant: Tenant,
    target: str,
    *,
    reason: str = "",
    actor: str = "",
) -> Tenant:
    """Move ``tenant`` to ``target``, or raise :class:`InvalidTransition`.

    Re-entering the current state is a no-op, which lets provisioning steps be
    retried safely: a step that already moved the row does not have to guess
    whether it is being replayed.
    """
    with transaction.atomic():
        locked = Tenant.objects.select_for_update().get(pk=tenant.pk)
        current = locked.state
        if current == target:
            tenant.refresh_from_db()
            return tenant
        if not can_transition(current, target):
            raise InvalidTransition(f"{locked.slug}: {current} -> {target} is not allowed")

        now = timezone.now()
        locked.state = target
        update_fields = ["state", "updated_at"]

        if target == TenantState.PROVISIONING:
            locked.provisioning_started_at = locked.provisioning_started_at or now
            locked.failure_reason = ""
            update_fields += ["provisioning_started_at", "failure_reason"]
        elif target == TenantState.READY:
            locked.ready_at = now
            locked.failure_reason = ""
            update_fields += ["ready_at", "failure_reason"]
        elif target == TenantState.SUSPENDED:
            locked.suspended_at = now
            update_fields.append("suspended_at")
        elif target == TenantState.DELETED:
            locked.deleted_at = now
            update_fields.append("deleted_at")
        elif target == TenantState.FAILED:
            locked.failure_reason = reason[:4000]
            update_fields.append("failure_reason")

        locked.save(update_fields=update_fields)
        ProvisioningEvent.objects.create(
            tenant=locked,
            step=f"state:{target}",
            status=ProvisioningEvent.Status.OK,
            message=reason[:4000],
            actor=actor[:120],
        )

    # Host lookups cache the tenant for 30 seconds; a transition must be
    # visible to the next request, not the next half minute.
    from control.lookup import invalidate_tenant_cache

    invalidate_tenant_cache(locked.slug)

    tenant.refresh_from_db()
    return tenant


def record_event(
    tenant: Tenant,
    step: str,
    status: str,
    message: str = "",
    *,
    duration_ms: int | None = None,
    actor: str = "",
) -> ProvisioningEvent:
    """Append an event without changing state."""
    return ProvisioningEvent.objects.create(
        tenant=tenant,
        step=step[:60],
        status=status,
        message=message[:4000],
        duration_ms=duration_ms,
        actor=actor[:120],
    )
