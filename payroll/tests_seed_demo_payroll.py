"""The demo seed must leave the books exactly as real usage would."""

from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Sum
from django.test import TestCase, override_settings

from accounting.models import Journal, JournalEntry
from company.models import Company
from payroll.models import EmployeeProfile, PayrollRun, PayslipEmailJob, RemittanceRecord

LOCMEM_CACHE = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


@override_settings(CACHES=LOCMEM_CACHE)
class SeedDemoPayrollTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name="Seed Target Ltd")
        cls.out = StringIO()
        call_command(
            "seed_demo_payroll",
            company_id=cls.company.pk,
            employees=12,
            months=2,
            end_month="2026-10",
            stdout=cls.out,
        )

    def balance(self, account_number):
        lines = JournalEntry.objects.filter(
            journal__company=self.company,
            journal__status=Journal.JournalStatus.POSTED,
            account__account_number=account_number,
        )
        debit = lines.filter(entry_type="DEBIT").aggregate(s=Sum("amount"))["s"] or Decimal("0")
        credit = lines.filter(entry_type="CREDIT").aggregate(s=Sum("amount"))["s"] or Decimal("0")
        return debit - credit

    def test_creates_employees_with_salary_and_no_login(self):
        employees = EmployeeProfile.objects.filter(company=self.company)
        self.assertEqual(employees.count(), 12)
        for employee in employees:
            self.assertIsNotNone(employee.employee_pay)
            self.assertGreater(employee.net_pay, 0)
            self.assertIsNotNone(employee.department)
            self.assertFalse(employee.user.has_usable_password())
            self.assertTrue(employee.user.email.endswith("@demo.paroll.invalid"))

    def test_every_run_is_paid_after_maker_checker_approval(self):
        runs = PayrollRun.objects.filter(company=self.company).order_by("paydays")
        self.assertEqual(runs.count(), 2)
        for run in runs:
            self.assertEqual(run.status, PayrollRun.Status.PAID)
            self.assertEqual(run.payroll_run_entries.count(), 12)
            self.assertNotEqual(run.submitted_by_id, run.approved_by_id)
            self.assertEqual(run.approved_at.date().month, run.payment_date.month)

    def test_every_journal_balances(self):
        for journal in Journal.objects.filter(company=self.company):
            lines = journal.entries.all() if hasattr(journal, "entries") else JournalEntry.objects.filter(journal=journal)
            debit = sum(l.amount for l in lines if l.entry_type == "DEBIT")
            credit = sum(l.amount for l in lines if l.entry_type == "CREDIT")
            self.assertEqual(debit, credit, journal.description)

    def test_net_pay_and_monthly_remittances_clear_to_zero(self):
        # Net salaries, PAYE, pension, NHF, NHIA, NSITF payables.
        for number in ["2105", "2110", "2120", "2130", "2140", "2150"]:
            self.assertEqual(self.balance(number), Decimal("0"), number)

    def test_remittances_recorded_for_each_month(self):
        self.assertEqual(
            RemittanceRecord.objects.filter(company=self.company, remitted_on__isnull=False).count(),
            2 * 5,
        )

    def test_bank_stays_positive(self):
        self.assertGreater(self.balance("1020"), 0)

    def test_sends_no_email_or_payslip_jobs(self):
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(PayslipEmailJob.objects.filter(payroll_run__company=self.company).exists())

    def test_refuses_to_seed_twice(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo_payroll", company_id=self.company.pk, employees=3, months=1, stdout=StringIO())
