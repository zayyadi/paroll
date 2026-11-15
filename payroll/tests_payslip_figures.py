"""Payslip figures must add up: gross for period − total deductions = net pay.

Worked example: ₦50,000/month salary split 60/25/15 basic/housing/transport,
plus a ₦1,000 allowance in the period; no NHF/NHIA, PAYE nil (minimum-wage
exempt), default water rate ₦150.
  Earnings:   basic 30,000 + housing 12,500 + transport 7,500
              + allowance 1,000                               = gross 51,000
  Deductions: employee pension (8% only, not the employer 10%) 4,000
              + water 150                                     = total 4,150
  Net pay:    51,000 − 4,150                                  = 46,850
"""

import re
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from company.models import Company
from payroll.models import (
    Allowance,
    CompanyPayrollSetting,
    EmployeeProfile,
    Payroll,
    PayrollEntry,
    PayrollRun,
    PayrollRunEntry,
)

User = get_user_model()


def amount_after(html: str, label: str) -> str:
    """The first money figure rendered after ``label`` in the payslip HTML."""
    match = re.search(re.escape(label) + r"\s*</td>\s*<td[^>]*>\s*₦?([\d,]+\.\d{2})", html)
    assert match, f"no amount rendered after {label!r}"
    return match.group(1)


class PayslipFiguresAddUpTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Payslip Figures Ltd")
        CompanyPayrollSetting.objects.create(
            company=self.company,
            basic_percentage=Decimal("60"),
            housing_percentage=Decimal("25"),
            transport_percentage=Decimal("15"),
        )
        self.user = User.objects.create_user(
            email="amina@payslip.test",
            password="testpass123",
            first_name="Amina",
            last_name="Usman",
            company=self.company,
            active_company=self.company,
        )
        employee = EmployeeProfile.objects.get(user=self.user)
        employee.company = self.company
        employee.status = "active"
        employee.employee_pay = Payroll.objects.create(
            company=self.company, basic_salary=Decimal("50000")
        )
        employee.save(update_fields=["company", "status", "employee_pay"])
        run = PayrollRun.objects.create(
            company=self.company,
            name="January 2026 Payroll",
            paydays=date(2026, 1, 1),
            is_active=True,
        )
        self.entry = PayrollEntry.objects.create(
            company=self.company, pays=employee, status="active"
        )
        self.payslip = PayrollRunEntry.objects.create(
            payroll_run=run, payroll_entry=self.entry
        )
        Allowance.objects.create(
            employee=employee, amount=Decimal("1000.00"), created_at=date(2026, 1, 15)
        )
        self.entry.save()  # recompute period net pay with the allowance
        self.entry.refresh_from_db()
        self.client.login(email=self.user.email, password="testpass123")

    def assert_figures(self, html):
        self.assertEqual(amount_after(html, "Gross for Period"), "51,000.00")
        self.assertEqual(amount_after(html, "Employee Pension"), "4,000.00")
        self.assertEqual(amount_after(html, "Total Deductions"), "4,150.00")
        self.assertEqual(amount_after(html, "Net Pay"), "46,850.00")

    def test_web_payslip_figures_add_up(self):
        response = self.client.get(reverse("payroll:payslip", kwargs={"id": self.payslip.id}))
        self.assertEqual(response.status_code, 200)
        self.assert_figures(response.content.decode())

    def test_pdf_payslip_figures_add_up(self):
        html = render_to_string("pay/payslip_pdf.html", {"payroll": self.entry})
        self.assert_figures(html)
