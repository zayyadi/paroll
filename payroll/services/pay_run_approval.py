"""Maker-checker approval for pay runs.

The only way a pay run moves from Calculated to Locked:

    submit_for_approval  Calculated → Reviewed   (preparer)
    approve              Reviewed   → Approved   (a different user, or the
                                                  company owner with a reason)
    lock_and_post        Approved   → Locked     (posts the payroll journal)
    send_back            Reviewed/Approved → Calculated

Locking flips ``PayrollRun.closed``, which triggers the payroll journal via
the pre_save signal in ``payroll.signals``. ``PayrollRun.save`` refuses any
other attempt to set ``closed``.
"""

from __future__ import annotations

from typing import Any

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from company.models import CompanyMembership
from payroll.models import PayrollRun
from payroll.models.utils import AuditTrail
from payroll.services.payslips import queue_payslip_emails

Status = PayrollRun.Status


def _locked_run(run: PayrollRun) -> PayrollRun:
    """Re-read the run under a row lock so two clicks can't both transition it."""
    fresh = PayrollRun.all_objects.select_for_update().get(pk=run.pk)
    return fresh


def _sync(run: PayrollRun, fresh: PayrollRun) -> None:
    """Copy the persisted state back onto the caller's instance."""
    for field in (
        "status",
        "closed",
        "submitted_by_id",
        "submitted_at",
        "approved_by_id",
        "approved_at",
        "approval_override_reason",
        "locked_by_id",
        "locked_at",
    ):
        setattr(run, field, getattr(fresh, field))


def _require_status(run: PayrollRun, allowed: tuple, action: str) -> None:
    if run.status not in allowed:
        labels = ", ".join(Status(s).label for s in allowed)
        raise ValidationError(
            f"Cannot {action} a payroll run that is {run.get_status_display()}; "
            f"it must be {labels}."
        )


def _audit(run: PayrollRun, user: Any, action: str, changes: dict | None = None) -> None:
    AuditTrail.objects.create(
        company=run.company,
        user=user,
        action=action,
        content_type=ContentType.objects.get_for_model(PayrollRun),
        object_id=run.pk,
        changes=changes or {},
    )


def is_company_owner(user: Any, company: Any) -> bool:
    if user is None or company is None:
        return False
    return CompanyMembership.objects.filter(
        user=user, company=company, role=CompanyMembership.ROLE_OWNER
    ).exists()


def submit_for_approval(run: PayrollRun, user: Any) -> PayrollRun:
    with transaction.atomic():
        fresh = _locked_run(run)
        _require_status(fresh, (Status.DRAFT, Status.CALCULATED), "submit")
        if not fresh.payroll_run_entries.exists():
            raise ValidationError("Add at least one employee before submitting.")
        if fresh.status == Status.DRAFT:
            fresh.transition_to(Status.CALCULATED)
        fresh.submitted_by = user
        fresh.submitted_at = timezone.now()
        fresh.transition_to(
            Status.REVIEWED,
            update_fields=["status", "closed", "submitted_by", "submitted_at"],
        )
        _audit(fresh, user, "PAYROLL_RUN_SUBMITTED")
    _sync(run, fresh)
    return run


def approve(run: PayrollRun, user: Any, override_reason: str = "") -> PayrollRun:
    override_reason = (override_reason or "").strip()
    with transaction.atomic():
        fresh = _locked_run(run)
        _require_status(fresh, (Status.REVIEWED,), "approve")

        self_approval = fresh.submitted_by_id is not None and fresh.submitted_by_id == user.pk
        if self_approval:
            if not is_company_owner(user, fresh.company):
                raise ValidationError(
                    "A different user must approve a payroll run you submitted."
                )
            if not override_reason:
                raise ValidationError(
                    "Give a reason to approve a payroll run you submitted yourself."
                )

        fresh.approved_by = user
        fresh.approved_at = timezone.now()
        fresh.approval_override_reason = override_reason if self_approval else ""
        fresh.transition_to(
            Status.APPROVED,
            update_fields=[
                "status",
                "closed",
                "approved_by",
                "approved_at",
                "approval_override_reason",
            ],
        )
        if self_approval:
            _audit(fresh, user, "PAYROLL_RUN_SELF_APPROVED", {"reason": override_reason})
        else:
            _audit(fresh, user, "PAYROLL_RUN_APPROVED")
    _sync(run, fresh)
    return run


def send_back(run: PayrollRun, user: Any, reason: str = "") -> PayrollRun:
    with transaction.atomic():
        fresh = _locked_run(run)
        _require_status(fresh, (Status.REVIEWED, Status.APPROVED), "send back")
        if fresh.status == Status.APPROVED:
            fresh.transition_to(Status.REVIEWED)
        fresh.approved_by = None
        fresh.approved_at = None
        fresh.approval_override_reason = ""
        fresh.transition_to(
            Status.CALCULATED,
            update_fields=[
                "status",
                "closed",
                "approved_by",
                "approved_at",
                "approval_override_reason",
            ],
        )
        _audit(fresh, user, "PAYROLL_RUN_SENT_BACK", {"reason": (reason or "").strip()})
    _sync(run, fresh)
    return run


def lock_and_post(run: PayrollRun, user: Any) -> PayrollRun:
    with transaction.atomic():
        fresh = _locked_run(run)
        _require_status(fresh, (Status.APPROVED,), "lock")
        fresh.locked_by = user
        fresh.locked_at = timezone.now()
        # Flipping closed here fires the payroll journal signal; a posting
        # failure raises and rolls the whole transition back.
        fresh.transition_to(
            Status.LOCKED,
            update_fields=["status", "closed", "locked_by", "locked_at"],
        )
        _audit(fresh, user, "PAYROLL_RUN_LOCKED")
        # Employees only receive payslips for approved, posted pay; the job is
        # enqueued after commit, so a failed lock sends nothing.
        queue_payslip_emails(fresh)
    _sync(run, fresh)
    return run
