"""Statutory amounts agree across net pay, the ledger and the compliance calendar.

Stored units (payroll/utils.py): pension and NHF are annual; health (NHIA)
contributions, NSITF, PAYE and water are monthly. Every consumer converts
from those units once.

Worked example: ₦50,000/month, 60/25/15 split (annual basic ₦360,000), PAYE nil
(minimum-wage exempt), water ₦150, NHIA on the basic basis, NHF voluntary,
NSITF and ITF applicable.
  Employee pension 8%                         4,000 /month
  Employer pension 10%                        5,000
  NHIA employee 5% of ₦50,000 monthly         2,500
  NHIA employer 10%                           5,000
  NHF 2.5% x ₦360,000 / 12                      750
  NSITF 1% of ₦50,000                           500
  ITF 1% x ₦600,000 / 12                        500
  Net pay 50,000 - 4,000 - 2,500 - 750 - 150 = 42,600
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase

from accounting.models import Journal, JournalEntry
from company.models import Company
from payroll.models import (
    CompanyPayrollSetting,
    EmployeeProfile,
    Payroll,
    PayrollEntry,
    PayrollRun,
    PayrollRunEntry,
    RemittanceRecord,
)
from payroll.services import compliance
from payroll.services import payroll_settlement as settlement
from payroll.test_helpers import approve_and_lock
from payroll import utils

User = get_user_model()

EXPECTED = {
    "pension": Decimal("9000.00"),
    "nhf": Decimal("750.00"),
    "nhia": Decimal("7500.00"),
    "nsitf": Decimal("500.00"),
}


class StatutoryAmountsTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Statutory Units Ltd")
        CompanyPayrollSetting.objects.create(
            company=self.company,
            basic_percentage=Decimal("60"),
            housing_percentage=Decimal("25"),
            transport_percentage=Decimal("15"),
            nhia_applicable=True,
            nsitf_applicable=True,
            itf_applicable=True,
        )
        self.config = Payroll.objects.create(
            company=self.company,
            basic_salary=Decimal("50000"),
            is_nhif=True,
            nhf_scheme="voluntary",
        )
        employee = EmployeeProfile.objects.create(
            company=self.company,
            first_name="Chidi",
            last_name="Eze",
            email="chidi@units.test",
            employee_pay=self.config,
            status="active",
        )
        self.entry = PayrollEntry.objects.create(
            company=self.company, pays=employee, status="active"
        )
        self.run = PayrollRun.objects.create(
            company=self.company,
            name="Payroll 2026-01",
            paydays=date(2026, 1, 1),
            is_active=True,
        )
        PayrollRunEntry.objects.create(payroll_run=self.run, payroll_entry=self.entry)
        self.entry.refresh_from_db()
        self.run.refresh_from_db()

    def credit(self, account_number):
        lines = JournalEntry.objects.filter(
            journal__company=self.company,
            journal__status=Journal.JournalStatus.POSTED,
            account__account_number=account_number,
        )
        return lines.filter(entry_type="CREDIT").aggregate(t=Sum("amount"))["t"] or Decimal("0")

    def calendar(self):
        rows = compliance.compliance_obligations(self.company, as_of=date(2026, 1, 5))
        return {o["key"]: o for o in rows if o["period"] == date(2026, 1, 1)}

    def test_net_pay_deducts_full_monthly_health_and_nhf(self):
        self.assertEqual(self.entry.netpay, Decimal("42600.00"))

    def test_lock_accrues_monthly_statutory_amounts(self):
        approve_and_lock(self.run)
        self.assertEqual(self.credit("2120"), EXPECTED["pension"])
        self.assertEqual(self.credit("2150"), EXPECTED["nhf"])
        self.assertEqual(self.credit("2130"), EXPECTED["nhia"])
        self.assertEqual(self.credit("2140"), EXPECTED["nsitf"])
        self.assertEqual(self.credit("2180"), Decimal("500.00"))
        self.assertEqual(self.credit("2105"), Decimal("42600.00"))

    def test_calendar_estimates_monthly_amounts_before_lock(self):
        rows = self.calendar()
        for key, amount in EXPECTED.items():
            self.assertEqual(rows[key]["amount"], amount, key)
            self.assertTrue(rows[key]["estimated"], key)

    def test_calendar_shows_what_was_posted_once_locked(self):
        approve_and_lock(self.run)
        rows = self.calendar()
        for key, amount in EXPECTED.items():
            self.assertEqual(rows[key]["amount"], amount, key)
            self.assertFalse(rows[key]["estimated"], key)
            record = RemittanceRecord.objects.create(
                company=self.company, obligation=key, period=date(2026, 1, 1)
            )
            self.assertEqual(settlement.remittance_amount(record), amount, key)

    def test_calendar_itf_once_locked_is_the_years_accrual(self):
        approve_and_lock(self.run)
        rows = compliance.compliance_obligations(self.company, as_of=date(2026, 1, 5))
        itf = next(o for o in rows if o["key"] == "itf")
        self.assertEqual(itf["amount"], Decimal("500.00"))
        self.assertFalse(itf["estimated"])

    def test_paye_relief_counts_a_full_year_of_health(self):
        # Annual gross 600,000 less reliefs: pension 48,000 + NHF 9,000 +
        # health 2,500 x 12 = 30,000 -> taxable 513,000.
        self.config.refresh_from_db()
        self.assertEqual(
            utils.calculate_taxable_income(self.config).quantize(Decimal("0.01")),
            Decimal("513000.00"),
        )
