"""Payroll moves through the ledger in three steps, and every liability clears.

1. Lock (accrual):  Dr salary & employer-cost expense
                    Cr Net Salaries Payable (2105) and one payable per body.
                    Cash/bank is not touched until money actually leaves.
2. Salary payment:  Dr Net Salaries Payable / Cr Bank (1020)
3. Remittance:      Dr the body's payable / Cr Bank, for exactly what the
                    period's payroll journals credited to it.

Worked example (as in tests_net_pay): ₦50,000/month, 60/25/15 split, PAYE nil,
water ₦150. Net pay ₦45,850; pension payable ₦4,000 employee + ₦5,000 employer.
ITF (when the company is liable): 1% of ₦600,000 annual gross / 12 = ₦500.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.test import TestCase
from django.urls import reverse

from accounting.models import Journal, JournalEntry
from company.models import Company
from payroll.models import (
    CompanyPayrollSetting,
    EmployeeProfile,
    Payroll,
    PayrollEntry,
    PayrollRun,
    PayrollRunEntry,
)
from payroll.models.payroll import BankPaymentFile
from payroll.services import payroll_settlement as settlement
from payroll.services.bank_payment_service import mark_confirmed
from payroll.test_helpers import approve_and_lock

User = get_user_model()

EFFECTIVE = [Journal.JournalStatus.POSTED, Journal.JournalStatus.REVERSED]


class PayrollSettlementTests(TestCase):
    itf_applicable = False

    def setUp(self):
        self.company = Company.objects.create(name="Settlement Ltd")
        CompanyPayrollSetting.objects.create(
            company=self.company,
            basic_percentage=Decimal("60"),
            housing_percentage=Decimal("25"),
            transport_percentage=Decimal("15"),
            itf_applicable=self.itf_applicable,
        )
        self.user = User.objects.create_user(
            email="finance@settlement.test",
            password="testpass123",
            company=self.company,
            active_company=self.company,
        )
        self.user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="payroll",
                codename__in=["view_payrollrun", "change_payrollrun", "approve_payrollrun"],
            )
        )
        employee = EmployeeProfile.objects.create(
            company=self.company,
            first_name="Amina",
            last_name="Usman",
            email="amina@settlement.test",
            employee_pay=Payroll.objects.create(
                company=self.company, basic_salary=Decimal("50000")
            ),
            status="active",
        )
        self.run = PayrollRun.objects.create(
            company=self.company,
            name="Payroll 2026-01",
            paydays=date(2026, 1, 1),
            is_active=True,
        )
        PayrollRunEntry.objects.create(
            payroll_run=self.run,
            payroll_entry=PayrollEntry.objects.create(
                company=self.company, pays=employee, status="active"
            ),
        )
        self.run.refresh_from_db()
        approve_and_lock(self.run)

    # --- helpers -----------------------------------------------------------

    def balance(self, account_number):
        """Debit-positive balance of an account across effective journals."""
        lines = JournalEntry.objects.filter(
            journal__company=self.company,
            journal__status__in=EFFECTIVE,
            account__account_number=account_number,
        )
        debit = lines.filter(entry_type="DEBIT").aggregate(t=Sum("amount"))["t"] or 0
        credit = lines.filter(entry_type="CREDIT").aggregate(t=Sum("amount"))["t"] or 0
        return Decimal(debit) - Decimal(credit)

    def journals(self):
        return Journal.objects.filter(company=self.company)

    def remit(self, obligation, unmark=False):
        self.client.force_login(self.user)
        return self.client.post(
            reverse(
                "payroll:mark_remittance",
                kwargs={"obligation": obligation, "period": "2026-01"},
            ),
            {"unmark": "1"} if unmark else {},
        )

    def bank_file(self, amount):
        return BankPaymentFile.objects.create(
            company=self.company,
            payroll_run=self.run,
            bank_code="057",
            bank_name="Zenith",
            file_name="nip.csv",
            total_amount=Decimal(amount),
            total_records=1,
            status="SUBMITTED",
        )


class AccrualOnLockTests(PayrollSettlementTests):
    def test_lock_credits_net_salaries_payable_not_cash(self):
        self.assertEqual(self.balance("2105"), Decimal("-45850.00"))
        self.assertEqual(self.balance("1100"), Decimal("0"))
        self.assertEqual(self.balance("1020"), Decimal("0"))

    def test_accrual_journal_has_a_posting_key(self):
        journal = self.journals().get(description__startswith="Payroll for period:")
        self.assertEqual(journal.posting_key, f"payroll_run:{self.run.pk}:accrual")

    def test_accrual_cannot_be_posted_twice(self):
        from payroll.services.payroll_accounting_service import (
            handle_payroll_period_closure,
        )

        handle_payroll_period_closure(self.run)
        self.assertEqual(
            self.journals().filter(description__startswith="Payroll for period:").count(), 1
        )


class ItfAccrualTests(PayrollSettlementTests):
    itf_applicable = True

    def test_itf_is_accrued_when_company_is_liable(self):
        self.assertEqual(self.balance("6050"), Decimal("500.00"))
        self.assertEqual(self.balance("2180"), Decimal("-500.00"))


class SalaryPaymentTests(PayrollSettlementTests):
    def test_marking_paid_clears_net_salaries_payable(self):
        settlement.record_salary_payment(self.run, self.user)

        self.assertEqual(self.balance("2105"), Decimal("0"))
        self.assertEqual(self.balance("1020"), Decimal("-45850.00"))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.PAID)

    def test_a_paid_run_cannot_be_paid_again(self):
        settlement.record_salary_payment(self.run, self.user)
        with self.assertRaises(ValidationError):
            settlement.record_salary_payment(self.run, self.user)
        self.assertEqual(self.balance("1020"), Decimal("-45850.00"))

    def test_cannot_pay_an_unlocked_run(self):
        draft = PayrollRun.objects.create(
            company=self.company, name="Draft", paydays=date(2026, 2, 1), is_active=True
        )
        with self.assertRaises(ValidationError):
            settlement.record_salary_payment(draft, self.user)

    def test_bank_file_confirmation_posts_its_total_once(self):
        payment_file = self.bank_file("45850.00")
        mark_confirmed(payment_file=payment_file)
        mark_confirmed(payment_file=payment_file)

        self.assertEqual(self.balance("2105"), Decimal("0"))
        self.assertEqual(self.balance("1020"), Decimal("-45850.00"))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.PAID)

    def test_partial_bank_file_leaves_run_locked_until_remainder_is_paid(self):
        mark_confirmed(payment_file=self.bank_file("40000.00"))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.LOCKED)
        self.assertEqual(self.balance("2105"), Decimal("-5850.00"))

        settlement.record_salary_payment(self.run, self.user)
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.PAID)
        self.assertEqual(self.balance("2105"), Decimal("0"))
        self.assertEqual(self.balance("1020"), Decimal("-45850.00"))

    def test_mark_paid_button(self):
        self.client.force_login(self.user)
        self.client.post(reverse("payroll:pay_period_mark_paid", kwargs={"slug": self.run.slug}))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, PayrollRun.Status.PAID)
        self.assertEqual(self.balance("2105"), Decimal("0"))


class RemittanceTests(PayrollSettlementTests):
    def test_remittance_clears_what_the_period_accrued(self):
        self.remit("pension")
        self.assertEqual(self.balance("2120"), Decimal("0"))
        self.assertEqual(self.balance("1020"), Decimal("-9000.00"))

    def test_unmarking_reverses_and_remarking_posts_again(self):
        self.remit("pension")
        self.remit("pension", unmark=True)
        self.assertEqual(self.balance("2120"), Decimal("-9000.00"))
        self.assertEqual(self.balance("1020"), Decimal("0"))

        self.remit("pension")
        self.assertEqual(self.balance("2120"), Decimal("0"))

    def test_marking_twice_posts_once(self):
        self.remit("pension")
        self.remit("pension")
        self.assertEqual(self.balance("1020"), Decimal("-9000.00"))

    def test_filing_only_obligation_posts_nothing(self):
        before = self.journals().count()
        self.remit("paye_annual")
        self.assertEqual(self.journals().count(), before)

    def test_statutory_liabilities_net_to_zero_once_paid_and_remitted(self):
        settlement.record_salary_payment(self.run, self.user)
        for obligation in ("paye", "pension", "nhf", "nhia", "nsitf"):
            self.remit(obligation)

        for account in ("2105", "2110", "2120", "2130", "2140", "2150"):
            self.assertEqual(self.balance(account), Decimal("0"), account)
