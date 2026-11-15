"""Canonical monthly net-pay calculator (L2/E2 foundation).

Unifies three competing definitions:
- payroll/utils.py:get_net_pay (annual gross/12 - health/12 - nhf/12 - payee_monthly - water)
- payroll/models/payroll.py:PayrollEntry.get_netpay (stored net + allowances - deductions)
- payroll/utils.py:monthly_cost_breakdown (employer-cost view)

Canonical rule (documented here, locked by tests):
  monthly_gross = annual_gross / 12
  monthly_health = employee_health_monthly      (stored monthly: % of monthly salary)
  monthly_nhf = annual_nhf / 12
  monthly_pension = annual_employee_pension / 12   (withheld, remitted to the PFA)
  net = monthly_gross - monthly_pension - monthly_health - monthly_nhf
        - payee_monthly - water_monthly
        + allowances_monthly - deductions_monthly

All annual→monthly divisions are explicit per-field. Renderers must NOT divide
ad hoc (/12 in templates/views). Follow-up: migrate get_net_pay,
PayrollEntry.get_netpay, and monthly_cost_breakdown to delegate here.
"""

from decimal import Decimal
from typing import Any, Union

Numeric = Union[int, float, str, Decimal, None]


def _d(value: Numeric) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except Exception:
        return Decimal(0)


def monthly_net_pay(
    gross_annual: Numeric = 0,
    employee_health_monthly: Numeric = 0,
    nhf_annual: Numeric = 0,
    pension_employee_annual: Numeric = 0,
    payee_monthly: Numeric = 0,
    water_monthly: Numeric = 0,
    allowances_monthly: Numeric = 0,
    deductions_monthly: Numeric = 0,
) -> dict:
    gross_annual = _d(gross_annual)
    employee_health_monthly = _d(employee_health_monthly)
    nhf_annual = _d(nhf_annual)
    pension_employee_annual = _d(pension_employee_annual)
    payee_monthly = _d(payee_monthly)
    water_monthly = _d(water_monthly)
    allowances_monthly = _d(allowances_monthly)
    deductions_monthly = _d(deductions_monthly)

    monthly_gross = gross_annual / Decimal(12)
    monthly_health = employee_health_monthly
    monthly_nhf = nhf_annual / Decimal(12)
    monthly_pension = pension_employee_annual / Decimal(12)

    net = (
        monthly_gross
        - monthly_pension
        - monthly_health
        - monthly_nhf
        - payee_monthly
        - water_monthly
        + allowances_monthly
        - deductions_monthly
    )
    return {
        "monthly_gross": monthly_gross,
        "monthly_health": monthly_health,
        "monthly_nhf": monthly_nhf,
        "monthly_pension": monthly_pension,
        "payee_monthly": payee_monthly,
        "water_monthly": water_monthly,
        "allowances_monthly": allowances_monthly,
        "deductions_monthly": deductions_monthly,
        "net": net,
    }


def payslip_breakdown(payroll_entry: Any) -> dict:
    """
    Every figure a payslip shows for one PayrollEntry, computed once in Python.

    Templates must render these values rather than doing arithmetic with
    filters, so that gross_for_period − total_deductions == net_pay always.
    Stored units: pension and NHF annual; health, PAYE and water monthly.
    """
    cents = Decimal("0.01")
    config = getattr(payroll_entry.pays, "employee_pay", None)

    def annual(field: str) -> Decimal:
        return _d(getattr(config, field, 0) if config is not None else 0)

    allowances = _d(payroll_entry.calc_allowance)
    iou = _d(payroll_entry.calc_iou_deduction)
    other = _d(payroll_entry.calc_standard_deduction)

    base = monthly_net_pay(
        gross_annual=annual("gross_income"),
        employee_health_monthly=annual("employee_health"),
        nhf_annual=annual("nhf"),
        pension_employee_annual=annual("pension_employee"),
        payee_monthly=annual("payee"),
        water_monthly=annual("water_rate"),
        allowances_monthly=allowances,
        deductions_monthly=iou + other,
    )

    earnings = {
        "basic": annual("basic") / Decimal(12),
        "housing": annual("housing") / Decimal(12),
        "transport": annual("transport") / Decimal(12),
        "allowances": allowances,
    }
    deductions = {
        "pension": base["monthly_pension"],
        "nhf": base["monthly_nhf"],
        "health": base["monthly_health"],
        "paye": base["payee_monthly"],
        "water": base["water_monthly"],
        "iou": iou,
        "other": other,
    }
    earnings = {k: v.quantize(cents) for k, v in earnings.items()}
    deductions = {k: v.quantize(cents) for k, v in deductions.items()}
    gross_for_period = (base["monthly_gross"] + allowances).quantize(cents)
    total_deductions = sum(deductions.values(), Decimal("0.00"))

    return {
        "earnings": earnings,
        "deductions": deductions,
        "gross_for_period": gross_for_period,
        "total_deductions": total_deductions,
        "net_pay": gross_for_period - total_deductions,
    }
