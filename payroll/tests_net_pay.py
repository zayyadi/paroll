"""Employee pension is withheld from net pay (docs/accounting_payroll_posting_policy_ng.md).

Worked example used throughout: ₦50,000/month gross (₦600,000/yr) split
60/25/15 basic/housing/transport (sums to 100%), no NHF/NHIA, at
minimum-wage-exempt level so PAYE is nil, default water rate ₦150.
  employee pension 8% of ₦50,000  = ₦4,000
  net = 50,000 − 4,000 − 150      = ₦45,850
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from accounting.models import Journal
from company.models import Company
from payroll.test_helpers import approve_and_lock
from payroll.models import CompanyPayrollSetting, EmployeeProfile, Payroll, PayrollEntry, PayrollRun, PayrollRunEntry


class EmployeePensionWithheldFromNetPayTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Pension Withholding Ltd")
        CompanyPayrollSetting.objects.create(
            company=self.company,
            basic_percentage=Decimal("60"),
            housing_percentage=Decimal("25"),
            transport_percentage=Decimal("15"),
        )
        self.payroll = Payroll.objects.create(
            company=self.company,
            basic_salary=Decimal("50000"),
        )
        self.employee = EmployeeProfile.objects.create(
            company=self.company,
            first_name="Amina",
            last_name="Usman",
            email="amina.usman@example.ng",
            employee_pay=self.payroll,
            status="active",
        )
        self.entry = PayrollEntry.objects.create(
            company=self.company,
            pays=self.employee,
            status="active",
        )

    def test_period_net_pay_excludes_employee_pension(self):
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.netpay, Decimal("45850.00"))

    def test_closing_run_posts_gross_salary_expense(self):
        run = PayrollRun.objects.create(
            company=self.company,
            name="Payroll 2026-01",
            paydays=date(2026, 1, 1),
            is_active=True,
        )
        PayrollRunEntry.objects.create(payroll_run=run, payroll_entry=self.entry)
        run.refresh_from_db()

        approve_and_lock(run)

        journal = Journal.objects.get(company=self.company, description__startswith="Payroll for period:")
        lines = {}
        for e in journal.entries.select_related("account"):
            key = (e.account.account_number, e.entry_type)
            lines[key] = lines.get(key, Decimal("0")) + e.amount
        self.assertEqual(lines[("6010", "DEBIT")], Decimal("50000.00"))
        self.assertEqual(lines[("2105", "CREDIT")], Decimal("45850.00"))  # Net Salaries Payable
        self.assertEqual(lines[("2120", "CREDIT")], Decimal("9000.00"))  # 4,000 employee + 5,000 employer
