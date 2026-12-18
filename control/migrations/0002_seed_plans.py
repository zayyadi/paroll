from __future__ import annotations

from decimal import Decimal

from django.db import migrations

PLANS = [
    {
        "slug": "starter",
        "name": "Starter",
        "tagline": "For the first ten employees, done properly.",
        "monthly_price_ngn": Decimal("9500.00"),
        "annual_monthly_price_ngn": Decimal("7916.67"),
        "seats_included": 10,
        "max_seats": 10,
        "per_extra_seat_ngn": Decimal("0.00"),
        "sort_order": 10,
        "features": [
            "Payroll runs with PAYE, pension, NHF and NHIA schedules",
            "Employee records and leave",
            "Payslips by email and PDF",
            "Bank-ready payment files",
            "Two admin users",
        ],
    },
    {
        "slug": "growth",
        "name": "Growth",
        "tagline": "For teams that have outgrown spreadsheets.",
        "monthly_price_ngn": Decimal("24000.00"),
        "annual_monthly_price_ngn": Decimal("20000.00"),
        "seats_included": 40,
        "max_seats": 60,
        "per_extra_seat_ngn": Decimal("600.00"),
        "sort_order": 20,
        "features": [
            "Everything in Starter",
            "Accounting journals and chart of accounts",
            "Approval workflows and segregation of duties",
            "Compliance calendar with penalty flags",
            "Unlimited admins, audit trail",
        ],
    },
    {
        "slug": "scale",
        "name": "Scale",
        "tagline": "Multi-department payroll with controls.",
        "monthly_price_ngn": Decimal("72000.00"),
        "annual_monthly_price_ngn": Decimal("60000.00"),
        "seats_included": 150,
        "max_seats": None,
        "per_extra_seat_ngn": Decimal("450.00"),
        "sort_order": 30,
        "features": [
            "Everything in Growth",
            "Departments, cost centres and inventory",
            "Advanced approvals and period locking",
            "Priority onboarding and support",
            "Dedicated database with its own backups",
        ],
    },
]


def seed(apps, schema_editor):
    Plan = apps.get_model("control", "Plan")
    for payload in PLANS:
        Plan.objects.update_or_create(slug=payload["slug"], defaults=payload)


def unseed(apps, schema_editor):
    Plan = apps.get_model("control", "Plan")
    Plan.objects.filter(slug__in=[plan["slug"] for plan in PLANS]).delete()


class Migration(migrations.Migration):
    dependencies = [("control", "0001_initial")]

    operations = [migrations.RunPython(seed, unseed)]
