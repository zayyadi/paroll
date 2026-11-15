"""Clearing payroll liabilities when money actually leaves the bank.

Locking a run posts the accrual (payroll_accounting_service): expense against
Net Salaries Payable and one payable per statutory body. This module posts
the settlements that clear them:

    record_salary_payment   Dr Net Salaries Payable / Cr Bank
    record_remittance       Dr <body> Payable       / Cr Bank
    reverse_remittance      reverses the remittance journal (undo)

Amounts come from the ledger itself, i.e. what the accrual journals credited,
so payables clear to exactly zero. Every journal carries a posting_key, unique
among non-reversed journals, so a retried click or a re-confirmed bank file
can't post twice.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet, Sum
from django.utils import timezone

from accounting.models import Journal, JournalEntry
from accounting.utils import (
    create_journal_with_entries,
    get_or_create_fiscal_year,
    get_or_create_period,
)
from payroll.models import PayrollRun, RemittanceRecord
from payroll.services.payroll_accounting_service import PAYROLL_ACCOUNTS, get_account

logger = logging.getLogger(__name__)

Status = PayrollRun.Status
ZERO = Decimal("0.00")

# Remittance obligation -> the payable it clears. Obligations missing here
# (paye_annual) are filings with no money attached.
REMITTANCE_ACCOUNTS = {
    "paye": "paye_payable",
    "pension": "pension_payable",
    "nhf": "nhf_payable",
    "nhia": "health_payable",
    "nsitf": "nsitf_payable",
    "itf": "itf_payable",
}
ANNUAL_OBLIGATIONS = {"itf"}


def _account_number(key: str) -> str:
    return PAYROLL_ACCOUNTS[key][2]


def _effective_lines(company: Any, account_key: str) -> QuerySet:
    return JournalEntry.objects.filter(
        journal__company=company,
        journal__status=Journal.JournalStatus.POSTED,
        account__account_number=_account_number(account_key),
    )


def _total(lines: QuerySet, entry_type: str) -> Decimal:
    return Decimal(lines.filter(entry_type=entry_type).aggregate(t=Sum("amount"))["t"] or 0)


def _post(company: Any, posting_key: str, description: str, entries: list,
          source: Any, user: Any, on: Any) -> Journal:
    fiscal_year = get_or_create_fiscal_year(on.year, company=company)
    period = get_or_create_period(fiscal_year, on.month, company=company)
    return create_journal_with_entries(
        company=company,
        date=on,
        description=description,
        entries=entries,
        fiscal_year=fiscal_year,
        period=period,
        source_object=source,
        user=user,
        auto_post=True,
        validate_balances=False,
        posting_key=posting_key,
    )


# --- salary payment ----------------------------------------------------------


def _payment_key_prefix(run: PayrollRun) -> str:
    return f"payroll_run:{run.pk}:payment:"


def net_salary_outstanding(run: PayrollRun) -> Decimal:
    """Net pay accrued for ``run`` that hasn't been paid out yet."""
    accrual = _effective_lines(run.company, "net_salaries_payable").filter(
        journal__posting_key=f"payroll_run:{run.pk}:accrual"
    )
    payments = _effective_lines(run.company, "net_salaries_payable").filter(
        journal__posting_key__startswith=_payment_key_prefix(run)
    )
    return _total(accrual, "CREDIT") - _total(payments, "DEBIT")


def record_salary_payment(
    run: PayrollRun,
    user: Any = None,
    *,
    amount: Decimal | None = None,
    source: Any = None,
    reference: str = "final",
) -> Journal | None:
    """
    Post Dr Net Salaries Payable / Cr Bank for ``amount`` (default: whatever
    is still outstanding), then mark the run Paid once nothing is left.

    ``reference`` makes the posting key unique per payment source, e.g. a
    bank payment file id. Runs locked before the payable existed (accrual
    credited Cash directly) have nothing outstanding and just become Paid.
    """
    with transaction.atomic():
        fresh = PayrollRun.all_objects.select_for_update().get(pk=run.pk)
        if fresh.status != Status.LOCKED:
            raise ValidationError(
                f"Only a Locked payroll run can be paid; this one is {fresh.get_status_display()}."
            )

        outstanding = net_salary_outstanding(fresh)
        pay = outstanding if amount is None else min(Decimal(amount), outstanding)
        if amount is not None and Decimal(amount) > outstanding:
            logger.warning(
                "Payment of %s for payroll run %s exceeds outstanding net pay %s; capped.",
                amount, fresh.pk, outstanding,
            )

        journal = None
        today = timezone.localdate()
        if pay > ZERO:
            journal = _post(
                fresh.company,
                f"{_payment_key_prefix(fresh)}{reference}",
                f"Salary payment: {fresh.name}",
                [
                    {
                        "account": get_account(fresh.company, "net_salaries_payable"),
                        "entry_type": "DEBIT",
                        "amount": pay,
                        "memo": f"Net salaries paid - {fresh.name}",
                    },
                    {
                        "account": get_account(fresh.company, "bank"),
                        "entry_type": "CREDIT",
                        "amount": pay,
                        "memo": f"Net salaries paid - {fresh.name}",
                    },
                ],
                source if source is not None else fresh,
                user,
                today,
            )

        if outstanding - pay <= ZERO:
            if not fresh.payment_date:
                fresh.payment_date = today
            fresh.transition_to(
                Status.PAID, update_fields=["status", "closed", "payment_date"]
            )

    run.status, run.closed, run.payment_date = fresh.status, fresh.closed, fresh.payment_date
    return journal


# --- statutory remittances ---------------------------------------------------


def _remittance_key(record: RemittanceRecord) -> str:
    return f"remittance:{record.pk}"


def locked_runs_for(company: Any, obligation: str, period: Any) -> QuerySet:
    """Locked/paid runs whose accruals an obligation-period remits."""
    runs = PayrollRun.all_objects.filter(
        company=company, status__in=[Status.LOCKED, Status.PAID]
    )
    if obligation in ANNUAL_OBLIGATIONS:
        return runs.filter(paydays__year=period.year)
    return runs.filter(paydays__year=period.year, paydays__month=period.month)


def accrued_amount(company: Any, obligation: str, period: Any) -> Decimal:
    """What the period's accrual journals credited to this obligation's payable."""
    account_key = REMITTANCE_ACCOUNTS.get(obligation)
    if account_key is None or period is None:
        return ZERO
    keys = [
        f"payroll_run:{pk}:accrual"
        for pk in locked_runs_for(company, obligation, period).values_list("pk", flat=True)
    ]
    lines = _effective_lines(company, account_key).filter(journal__posting_key__in=keys)
    return _total(lines, "CREDIT")


def remittance_amount(record: RemittanceRecord) -> Decimal:
    return accrued_amount(record.company, record.obligation, record.period)


def record_remittance(record: RemittanceRecord, user: Any = None) -> Journal | None:
    """Post Dr <body> Payable / Cr Bank for the period's accrued amount (once)."""
    account_key = REMITTANCE_ACCOUNTS.get(record.obligation)
    if account_key is None:
        return None
    with transaction.atomic():
        RemittanceRecord.objects.select_for_update().filter(pk=record.pk).first()
        existing = Journal.objects.filter(
            company=record.company,
            posting_key=_remittance_key(record),
            status=Journal.JournalStatus.POSTED,
        ).first()
        if existing is not None:
            return existing

        amount = remittance_amount(record)
        if amount <= ZERO:
            return None
        label = f"{record.get_obligation_display()} remittance {record.period}"
        return _post(
            record.company,
            _remittance_key(record),
            label,
            [
                {
                    "account": get_account(record.company, account_key),
                    "entry_type": "DEBIT",
                    "amount": amount,
                    "memo": label,
                },
                {
                    "account": get_account(record.company, "bank"),
                    "entry_type": "CREDIT",
                    "amount": amount,
                    "memo": label,
                },
            ],
            record,
            user,
            record.remitted_on or timezone.localdate(),
        )


def reverse_remittance(record: RemittanceRecord, user: Any, reason: str = "") -> Journal | None:
    """Undo a remittance: reverse its journal so the payable reopens."""
    journal = Journal.objects.filter(
        company=record.company,
        posting_key=_remittance_key(record),
        status=Journal.JournalStatus.POSTED,
    ).first()
    if journal is None:
        return None
    return journal.reverse(user, reason or "Remittance marked as not done")
