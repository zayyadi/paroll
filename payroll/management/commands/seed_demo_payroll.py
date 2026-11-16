"""Seed a Company with demo staff and several months of completed payroll.

Everything goes through the same code the app uses, so the result looks like
real usage rather than rows written straight to the database:

  * chart of accounts      accounting `create_chart_of_accounts`
  * opening bank balance   Dr Bank / Cr Opening Balance Equity
  * users + employees      CustomUser (its signal creates the EmployeeProfile)
  * salary config          Payroll, linked as EmployeeProfile.employee_pay
  * each month's pay run   PayrollRunCreateForm (the "new pay period" form)
                           -> submit (HR preparer) -> approve (finance approver,
                           maker-checker) -> lock (posts the accrual journal)
                           -> salary payment journal (run becomes Paid)
                           -> statutory remittances (PAYE, pension, NHF, NHIA,
                              NSITF), each clearing its payable

Demo users get unusable passwords (nobody can sign in as them) and addresses
on the reserved ``.invalid`` domain. No email or notification is sent: the
command turns notifications off, never queues payslip emails, and blocks the
shared email task, then reports how many sends it held back.

The whole seed runs in one transaction; if any step fails nothing is kept.
"""

from __future__ import annotations

import datetime
import random
from contextlib import ExitStack
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.test.utils import override_settings
from django.utils import timezone as django_timezone

from accounting.utils import (
    create_journal_with_entries,
    get_or_create_fiscal_year,
    get_or_create_period,
)
from company.models import Company, CompanyMembership
from payroll.forms import PayrollRunCreateForm
from payroll.management.commands.nigeria_fakes import (
    FIRST_NAMES,
    LAST_NAMES,
    nigerian_address,
    nigerian_bank,
    nigerian_hmo_provider,
    nigerian_name,
    nigerian_nin,
    nigerian_pension_fund_manager,
    nigerian_pension_rsa,
    nigerian_phone_number,
    nigerian_tin,
)
from payroll.models import Department, EmployeeProfile, Payroll, PayrollRun, RemittanceRecord
from payroll.services import pay_run_approval, payroll_settlement
from payroll.services.payroll_accounting_service import get_account

User = get_user_model()

DEFAULT_EMAIL_DOMAIN = "demo.paroll.invalid"

DEPARTMENTS = [
    ("Human Resources", "Personnel management and administration"),
    ("Finance", "Financial planning and accounting"),
    ("Engineering", "Software development and IT infrastructure"),
    ("Operations", "Day-to-day business operations"),
    ("Sales & Marketing", "Sales and marketing activities"),
    ("Customer Service", "Customer support and relations"),
    ("Administration", "General administrative tasks"),
    ("Logistics", "Warehousing, fleet and distribution"),
]

# Job level -> (share of headcount, monthly gross salary range in NGN).
LEVELS = {
    "C": (0.12, 70_000, 120_000),
    "JS": (0.34, 120_000, 250_000),
    "OP": (0.22, 200_000, 400_000),
    "SU": (0.17, 400_000, 700_000),
    "M": (0.14, 700_000, 1_500_000),
}
COO_SALARY = (2_500_000, 3_500_000)

# Monthly obligations remitted for each pay period, and the day of the
# following month they are paid. Pension is handled separately (7 working
# days after salaries are paid). ITF is annual and not due yet.
REMITTANCE_DAY = {"paye": 10, "nhf": 15, "nhia": 10, "nsitf": 16}


class _FrozenClock:
    """Stand-in for django.utils.timezone inside the payroll services, so the
    approval timestamps and payment journals carry the historical date."""

    def __init__(self, moment: datetime.datetime):
        self._moment = moment

    def now(self):
        return self._moment

    def localdate(self, *args, **kwargs):
        return self._moment.date()

    def __getattr__(self, name):
        return getattr(django_timezone, name)


def _at(day: datetime.date, hour: int) -> datetime.datetime:
    return django_timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))


def _last_working_day_on_or_before(day: datetime.date) -> datetime.date:
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


def _add_working_days(day: datetime.date, count: int) -> datetime.date:
    while count:
        day += datetime.timedelta(days=1)
        if day.weekday() < 5:
            count -= 1
    return day


def _next_month(day: datetime.date) -> datetime.date:
    return (day.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def _months_ending(end: datetime.date, count: int) -> list[datetime.date]:
    months = [end.replace(day=1)]
    while len(months) < count:
        months.insert(0, (months[0] - datetime.timedelta(days=1)).replace(day=1))
    return months


class Command(BaseCommand):
    help = "Seed a company with demo employees and fully completed monthly payroll."

    def add_arguments(self, parser):
        parser.add_argument("--company-id", type=int, required=True)
        parser.add_argument("--employees", type=int, default=100)
        parser.add_argument("--months", type=int, default=6)
        parser.add_argument(
            "--end-month",
            help="Last pay month, YYYY-MM. Defaults to the last completed month.",
        )
        parser.add_argument("--email-domain", default=DEFAULT_EMAIL_DOMAIN)
        parser.add_argument("--seed", type=int, default=20261116, help="Random seed.")

    def handle(self, *args, **options):
        try:
            self.company = Company.objects.get(pk=options["company_id"])
        except Company.DoesNotExist as exc:
            raise CommandError(f"Company {options['company_id']} does not exist.") from exc
        if options["employees"] < 3:
            raise CommandError("Need at least 3 employees (preparer, approver, staff).")

        self.domain = options["email_domain"]
        if User.objects.filter(email__iendswith=f"@{self.domain}").exists():
            raise CommandError(
                f"Demo users @{self.domain} already exist; refusing to seed twice."
            )

        if options["end_month"]:
            year, month = (int(part) for part in options["end_month"].split("-"))
            end = datetime.date(year, month, 1)
        else:
            end = (django_timezone.localdate().replace(day=1) - datetime.timedelta(days=1))
        self.months = _months_ending(end, options["months"])
        self.rng = random.Random(options["seed"])
        self.blocked_emails = 0

        with ExitStack() as stack:
            self._silence_outbound_messages(stack)
            with transaction.atomic():
                self._seed(options["employees"])

        self._report()

    # --- safety ----------------------------------------------------------------

    def _silence_outbound_messages(self, stack: ExitStack) -> None:
        stack.enter_context(
            override_settings(
                NOTIFICATION_SIGNALS_ENABLED=False,
                EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            )
        )
        stack.enter_context(
            mock.patch.object(pay_run_approval, "queue_payslip_emails", lambda run: None)
        )

        def _block(*args, **kwargs):
            self.blocked_emails += 1

        blocked_task = mock.Mock()
        blocked_task.delay.side_effect = _block
        blocked_task.apply_async.side_effect = _block
        stack.enter_context(
            mock.patch("users.email_backend.send_custom_mail_task", blocked_task)
        )

    # --- seeding ---------------------------------------------------------------

    def _seed(self, headcount: int) -> None:
        self.stdout.write(f"Seeding '{self.company.name}' for {self.months[0]:%b %Y}–{self.months[-1]:%b %Y}")
        call_command("create_chart_of_accounts", company_id=self.company.pk, stdout=self._quiet())

        self.departments = {
            name: Department.objects.get_or_create(
                company=self.company, name=name, defaults={"description": description}
            )[0]
            for name, description in DEPARTMENTS
        }

        self.employees = self._create_staff(headcount)
        self._post_opening_balance()
        self.runs = [self._run_month(month) for month in self.months]

    def _quiet(self):
        import io

        return io.StringIO()

    def _create_staff(self, headcount: int) -> list[EmployeeProfile]:
        groups = {name: Group.objects.get(name=name) for name in ("HR", "Admin", "Employee")}
        levels = self._level_plan(headcount)
        employees = []
        for index, level in enumerate(levels, start=1):
            if index == 1:
                department, groups_for, role = "Human Resources", ["HR"], CompanyMembership.ROLE_ADMIN
            elif index == 2:
                department, groups_for, role = "Finance", ["Admin"], CompanyMembership.ROLE_ADMIN
            elif level == "COO":
                department, groups_for, role = "Administration", ["Employee"], CompanyMembership.ROLE_MEMBER
            else:
                department = self.rng.choice(list(self.departments)[2:])
                groups_for, role = ["Employee"], CompanyMembership.ROLE_MEMBER
            employees.append(
                self._create_employee(index, level, department, [groups[g] for g in groups_for], role)
            )
        self.preparer = employees[0].user
        self.approver = employees[1].user
        return employees

    def _level_plan(self, headcount: int) -> list[str]:
        # Index 0 (HR manager) and 1 (finance manager) are managers; one COO.
        plan = ["M", "M", "COO"]
        remaining = headcount - len(plan)
        for level, (share, _low, _high) in LEVELS.items():
            plan += [level] * round(share * remaining)
        while len(plan) < headcount:
            plan.append("JS")
        return plan[:headcount]

    def _create_employee(self, index, level, department, groups, role) -> EmployeeProfile:
        first = self.rng.choice(FIRST_NAMES)
        last = self.rng.choice(LAST_NAMES)
        email = f"{first}.{last}.{index:03d}@{self.domain}".lower()

        user = User.objects.create_user(
            email=email,
            password=None,  # unusable: demo staff cannot sign in
            first_name=first,
            last_name=last,
            company=self.company,
            active_company=self.company,
            is_active=True,
        )
        user.groups.add(*groups)
        CompanyMembership.objects.filter(user=user, company=self.company).update(role=role)

        low, high = COO_SALARY if level == "COO" else LEVELS[level][1:]
        salary = Decimal(self.rng.randrange(low, high + 1, 5_000))
        payroll = Payroll.objects.create(
            company=self.company,
            basic_salary=salary,
            is_housing=self.rng.random() < 0.6,  # NHF (voluntary, private sector)
            is_nhif=self.rng.random() < 0.85,  # NHIA health scheme
            status="active",
        )

        first_month = self.months[0]
        employed = first_month - datetime.timedelta(days=self.rng.randint(240, 6 * 365))
        bank_code = nigerian_bank()[0]
        employee = user.employee_user  # created by the CustomUser post_save signal
        for field, value in {
            "department": self.departments[department],
            "job_title": level,
            "contract_type": "P" if self.rng.random() < 0.9 else "T",
            "gender": self.rng.choice(["male", "female"]),
            "date_of_birth": employed - datetime.timedelta(days=self.rng.randint(22 * 365, 40 * 365)),
            "date_of_employment": employed,
            "probation_start_date": employed,
            "probation_end_date": employed + datetime.timedelta(days=180),
            "probation_status": "confirmed",
            "confirmed_at": _at(employed + datetime.timedelta(days=180), 10),
            "phone": nigerian_phone_number(),
            "address": nigerian_address(),
            "emergency_contact_name": nigerian_name(),
            "emergency_contact_relationship": self.rng.choice(["Spouse", "Parent", "Sibling"]),
            "emergency_contact_phone": nigerian_phone_number(),
            "next_of_kin_name": nigerian_name(),
            "next_of_kin_relationship": self.rng.choice(["Spouse", "Parent", "Sibling"]),
            "next_of_kin_phone": nigerian_phone_number(),
            "bank": bank_code,
            "bank_account_name": f"{first} {last}",
            "bank_account_number": f"{self.rng.randint(0, 99_999_999):08d}{index:02d}"[-10:],
            "nin": nigerian_nin(),
            "tin_no": nigerian_tin(),
            "pension_rsa": nigerian_pension_rsa(),
            "pension_fund_manager": nigerian_pension_fund_manager(),
            "hmo_provider": nigerian_hmo_provider(),
            "rent_paid": Decimal(self.rng.choice([0, 0, 600_000, 1_200_000, 1_800_000, 2_400_000])),
            "status": "active",
            "employee_pay": payroll,
        }.items():
            setattr(employee, field, value)
        employee.confirmed_by = user
        employee.save()  # signal recomputes payroll figures and net pay
        return employee

    def _post_opening_balance(self) -> None:
        """Fund the bank so six months of salaries and remittances don't
        overdraw it: Dr Bank / Cr Opening Balance Equity."""
        monthly_gross = sum(e.employee_pay.basic_salary for e in self.employees)
        amount = (monthly_gross * Decimal("1.25") * len(self.months) / 1_000_000).quantize(
            Decimal("1")
        ) * 1_000_000
        on = self.months[0] - datetime.timedelta(days=1)
        fiscal_year = get_or_create_fiscal_year(on.year, company=self.company)
        create_journal_with_entries(
            company=self.company,
            date=on,
            description="Opening bank balance",
            entries=[
                {"account": get_account(self.company, "bank"), "entry_type": "DEBIT",
                 "amount": amount, "memo": "Opening bank balance"},
                {"account": self._opening_equity(), "entry_type": "CREDIT",
                 "amount": amount, "memo": "Opening bank balance"},
            ],
            fiscal_year=fiscal_year,
            period=get_or_create_period(fiscal_year, on.month, company=self.company),
            user=self.approver,
            auto_post=True,
            validate_balances=False,
            posting_key=f"opening_balance:{self.company.pk}:bank",
        )
        self.opening_balance = amount

    def _opening_equity(self):
        from accounting.models import Account

        return Account.objects.get(company=self.company, account_number="3000")

    def _run_month(self, month: datetime.date) -> PayrollRun:
        pay_day = _last_working_day_on_or_before(month.replace(day=25))
        form = PayrollRunCreateForm(
            data={
                "name": f"{month:%B %Y} Payroll",
                "paydays": f"{month:%Y-%m}",
                "payment_date": pay_day.isoformat(),
                "is_active": "on",
                "payroll_payday": ",".join(str(e.pk) for e in self.employees),
            },
            user=self.preparer,
        )
        if not form.is_valid():
            raise CommandError(f"{month:%b %Y} pay run form invalid: {form.errors.as_text()}")
        run = form.save()
        skipped = getattr(run, "_skipped_employee_reasons", [])
        if skipped:
            raise CommandError(f"{month:%b %Y}: employees skipped: {', '.join(skipped)}")

        def clock(day, hour):
            return mock.patch.multiple(
                pay_run_approval, timezone=_FrozenClock(_at(day, hour))
            )

        with clock(pay_day - datetime.timedelta(days=5), 10):
            pay_run_approval.submit_for_approval(run, self.preparer)
        with clock(pay_day - datetime.timedelta(days=4), 15):
            pay_run_approval.approve(run, self.approver)
        with clock(pay_day - datetime.timedelta(days=3), 11):
            pay_run_approval.lock_and_post(run, self.approver)
        with mock.patch.object(payroll_settlement, "timezone", _FrozenClock(_at(pay_day, 9))):
            payroll_settlement.record_salary_payment(run, self.approver, reference="bank-transfer")

        run.refresh_from_db()
        if run.status != PayrollRun.Status.PAID:
            raise CommandError(f"{run.name} ended {run.status}, expected Paid.")

        self._remit(month, pay_day)
        self.stdout.write(f"  {run.name}: {run.payroll_run_entries.count()} employees, Paid, remitted")
        return run

    def _remit(self, month: datetime.date, pay_day: datetime.date) -> None:
        following = _next_month(month)
        dates = {ob: following.replace(day=day) for ob, day in REMITTANCE_DAY.items()}
        dates["pension"] = _add_working_days(pay_day, 7)
        today = django_timezone.localdate()
        for obligation, remitted_on in dates.items():
            if remitted_on > today:
                continue  # not due yet: leave it outstanding on the calendar
            record, _ = RemittanceRecord.objects.get_or_create(
                company=self.company,
                obligation=obligation,
                period=month,
                defaults={"remitted_on": None},
            )
            record.remitted_on = remitted_on
            record.reference = f"{obligation.upper()}-{month:%Y%m}"
            record.save(update_fields=["remitted_on", "reference", "updated_at"])
            payroll_settlement.record_remittance(record, self.approver)

    # --- summary ---------------------------------------------------------------

    def _report(self) -> None:
        from accounting.models import Journal

        journals = Journal.objects.filter(company=self.company)
        self.stdout.write(self.style.SUCCESS("\nDone."))
        self.stdout.write(f"  Employees:        {len(self.employees)} (demo users cannot sign in)")
        self.stdout.write(f"  Preparer (HR):    {self.preparer.email}")
        self.stdout.write(f"  Approver (Admin): {self.approver.email}")
        self.stdout.write(f"  Pay runs:         {len(self.runs)}, all Paid")
        self.stdout.write(f"  Opening bank:     NGN {self.opening_balance:,.2f}")
        self.stdout.write(f"  Journals:         {journals.count()}")
        self.stdout.write(f"  Emails held back: {self.blocked_emails}")
