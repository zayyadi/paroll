"""Pay runs move Calculated → Reviewed → Approved → Locked, with a second approver.

The preparer submits, a different user approves, then the run is locked and
its journal posted. Only the company owner may approve a run they submitted
themselves, and only with a written reason that lands in the audit trail.
Nothing else can lock a run or post its journal.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import TestCase

from accounting.models import Journal
from company.models import Company, CompanyMembership
from payroll.models import (
    EmployeeProfile,
    Payroll,
    PayrollEntry,
    PayrollRun,
    PayrollRunEntry,
)
from payroll.models.utils import AuditTrail
from payroll.services import pay_run_approval as approval

User = get_user_model()


def make_user(company, email, role=CompanyMembership.ROLE_ADMIN):
    user = User.objects.create_user(
        email=email,
        password="testpass123",
        first_name=email.split("@")[0],
        last_name="Tester",
        company=company,
        active_company=company,
    )
    CompanyMembership.objects.update_or_create(
        user=user, company=company, defaults={"role": role}
    )
    return user


class PayRunApprovalTestBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Approval Flow Ltd")
        self.preparer = make_user(self.company, "preparer@flow.test")
        self.approver = make_user(self.company, "approver@flow.test")
        self.owner = make_user(self.company, "owner@flow.test", CompanyMembership.ROLE_OWNER)

        employee = EmployeeProfile.objects.create(
            company=self.company,
            first_name="Ngozi",
            last_name="Okafor",
            email="ngozi@flow.test",
            employee_pay=Payroll.objects.create(
                company=self.company, basic_salary=Decimal("150000")
            ),
            status="active",
        )
        self.run = PayrollRun.objects.create(
            company=self.company,
            name="Payroll 2026-03",
            paydays=date(2026, 3, 1),
            is_active=True,
        )
        PayrollRunEntry.objects.create(
            payroll_run=self.run,
            payroll_entry=PayrollEntry.objects.create(
                company=self.company, pays=employee, status="active"
            ),
        )
        self.run.refresh_from_db()

    def journal_count(self):
        return Journal.objects.filter(
            content_type=ContentType.objects.get_for_model(PayrollRun),
            object_id=self.run.pk,
        ).count()

    def reload(self):
        self.run.refresh_from_db()
        return self.run


class PayRunApprovalServiceTests(PayRunApprovalTestBase):
    def test_full_flow_locks_run_and_posts_journal_once(self):
        approval.submit_for_approval(self.run, self.preparer)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)
        self.assertEqual(self.run.submitted_by, self.preparer)

        approval.approve(self.run, self.approver)
        self.assertEqual(self.reload().status, PayrollRun.Status.APPROVED)
        self.assertEqual(self.run.approved_by, self.approver)
        self.assertIsNotNone(self.run.approved_at)
        self.assertEqual(self.journal_count(), 0)

        approval.lock_and_post(self.run, self.approver)
        self.assertEqual(self.reload().status, PayrollRun.Status.LOCKED)
        self.assertTrue(self.run.closed)
        self.assertEqual(self.run.locked_by, self.approver)
        self.assertEqual(self.journal_count(), 1)

    def test_preparer_cannot_approve_own_run(self):
        approval.submit_for_approval(self.run, self.preparer)
        with self.assertRaises(ValidationError):
            approval.approve(self.run, self.preparer, override_reason="I am sure")
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)

    def test_owner_self_approval_needs_a_reason(self):
        approval.submit_for_approval(self.run, self.owner)
        with self.assertRaises(ValidationError):
            approval.approve(self.run, self.owner)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)

    def test_owner_self_approval_with_reason_is_recorded(self):
        approval.submit_for_approval(self.run, self.owner)
        approval.approve(self.run, self.owner, override_reason="Sole payroll admin")

        self.assertEqual(self.reload().status, PayrollRun.Status.APPROVED)
        self.assertEqual(self.run.approval_override_reason, "Sole payroll admin")
        audit = AuditTrail.objects.get(
            content_type=ContentType.objects.get_for_model(PayrollRun),
            object_id=self.run.pk,
            action="PAYROLL_RUN_SELF_APPROVED",
        )
        self.assertEqual(audit.user, self.owner)
        self.assertEqual(audit.company, self.company)
        self.assertEqual(audit.changes["reason"], "Sole payroll admin")

    def test_cannot_lock_before_approval(self):
        approval.submit_for_approval(self.run, self.preparer)
        with self.assertRaises(ValidationError):
            approval.lock_and_post(self.run, self.approver)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)
        self.assertEqual(self.journal_count(), 0)

    def test_send_back_returns_run_to_calculated_and_clears_approval(self):
        approval.submit_for_approval(self.run, self.preparer)
        approval.approve(self.run, self.approver)
        approval.send_back(self.run, self.approver, reason="PAYE looks wrong")

        self.assertEqual(self.reload().status, PayrollRun.Status.CALCULATED)
        self.assertIsNone(self.run.approved_by)
        self.assertIsNone(self.run.approved_at)

    def test_cannot_submit_an_empty_run(self):
        empty = PayrollRun.objects.create(
            company=self.company, name="Empty", paydays=date(2026, 4, 1), is_active=True
        )
        with self.assertRaises(ValidationError):
            approval.submit_for_approval(empty, self.preparer)


class PayslipEmailOnLockTests(PayRunApprovalTestBase):
    """Employees get payslips only once the run is approved and locked."""

    def email_jobs(self):
        from payroll.models import PayslipEmailJob

        return PayslipEmailJob.objects.filter(payroll_run=self.run)

    def test_no_payslip_emails_before_lock(self):
        from unittest.mock import patch

        with patch("payroll.models.payroll.PayslipEmailJob.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                approval.submit_for_approval(self.run, self.preparer)
                approval.approve(self.run, self.approver)
        self.assertEqual(self.email_jobs().count(), 0)
        enqueue.assert_not_called()

    def test_lock_queues_payslip_emails_once_after_commit(self):
        from unittest.mock import patch

        approval.submit_for_approval(self.run, self.preparer)
        approval.approve(self.run, self.approver)
        with patch("payroll.models.payroll.PayslipEmailJob.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                approval.lock_and_post(self.run, self.approver)
        self.assertEqual(self.email_jobs().count(), 1)
        enqueue.assert_called_once_with()


class PayRunLockBackDoorTests(PayRunApprovalTestBase):
    def test_setting_closed_directly_is_refused_and_posts_nothing(self):
        self.run.closed = True
        with self.assertRaises(ValidationError):
            self.run.save(update_fields=["closed"])
        self.assertEqual(self.reload().status, PayrollRun.Status.DRAFT)
        self.assertFalse(self.run.closed)
        self.assertEqual(self.journal_count(), 0)


def grant(user, *codenames):
    from django.contrib.auth.models import Permission

    user.user_permissions.add(
        *Permission.objects.filter(content_type__app_label="payroll", codename__in=codenames)
    )


class PayRunApprovalViewTests(PayRunApprovalTestBase):
    """The pay period page's Submit / Approve / Send back / Lock buttons."""

    def setUp(self):
        super().setUp()
        for user in (self.preparer, self.approver, self.owner):
            grant(user, "view_payrollrun", "change_payrollrun")
        grant(self.approver, "approve_payrollrun")
        grant(self.owner, "approve_payrollrun")

    def post(self, user, action, data=None):
        from django.urls import reverse

        self.client.force_login(user)
        return self.client.post(
            reverse(f"payroll:pay_period_{action}", kwargs={"slug": self.run.slug}),
            data or {},
        )

    def test_buttons_walk_the_run_to_locked(self):
        from django.urls import reverse

        self.post(self.preparer, "submit")
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)
        self.post(self.approver, "approve")
        self.assertEqual(self.reload().status, PayrollRun.Status.APPROVED)
        response = self.post(self.approver, "lock")
        self.assertEqual(self.reload().status, PayrollRun.Status.LOCKED)
        self.assertEqual(self.journal_count(), 1)
        self.assertRedirects(
            response,
            reverse("payroll:pay_period_detail", kwargs={"slug": self.run.slug}),
            fetch_redirect_response=False,
        )

    def test_approve_requires_approve_permission(self):
        self.post(self.preparer, "submit")
        other = make_user(self.company, "clerk@flow.test")
        grant(other, "view_payrollrun", "change_payrollrun")
        response = self.post(other, "approve")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)

    def test_owner_override_reason_comes_from_the_form(self):
        self.post(self.owner, "submit")
        self.post(self.owner, "approve", {"override_reason": "Only admin this month"})
        self.assertEqual(self.reload().status, PayrollRun.Status.APPROVED)
        self.assertEqual(self.run.approval_override_reason, "Only admin this month")

    def test_refused_transition_shows_error_and_changes_nothing(self):
        self.post(self.preparer, "submit")
        response = self.post(self.preparer, "approve")
        self.assertEqual(response.status_code, 403)  # no approve permission
        grant(self.preparer, "approve_payrollrun")
        response = self.post(self.preparer, "approve")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)

    def test_detail_page_offers_the_next_step(self):
        from django.urls import reverse

        url = reverse("payroll:pay_period_detail", kwargs={"slug": self.run.slug})
        self.client.force_login(self.preparer)
        self.assertContains(self.client.get(url), "Submit for approval")
        self.post(self.preparer, "submit")
        self.client.force_login(self.approver)
        page = self.client.get(url)
        self.assertContains(page, ">Approve</button>")
        self.assertContains(page, "Send back")
        self.post(self.approver, "approve")
        self.client.force_login(self.approver)
        self.assertContains(self.client.get(url), "Lock &amp; post to ledger")

    def test_edit_page_refuses_runs_past_calculated(self):
        from django.urls import reverse

        self.post(self.preparer, "submit")
        response = self.client.get(
            reverse("payroll:pay_period_update", kwargs={"slug": self.run.slug})
        )
        self.assertEqual(response.status_code, 302)


class PayRunFormAndApiBackDoorTests(PayRunApprovalTestBase):
    def test_run_forms_have_no_closed_checkbox(self):
        from payroll.forms import PayrollRunCreateForm, PayrollRunForm

        self.assertNotIn("closed", PayrollRunForm(user=self.preparer).fields)
        self.assertNotIn("closed", PayrollRunCreateForm(user=self.preparer).fields)

    def api(self, user):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_api_close_refuses_unapproved_run(self):
        grant(self.approver, "add_payrollrun", "change_payrollrun", "view_payrollrun", "approve_payrollrun")
        approval.submit_for_approval(self.run, self.preparer)
        response = self.api(self.approver).post(f"/api/v1/payroll-runs/{self.run.pk}/close/")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.reload().status, PayrollRun.Status.REVIEWED)
        self.assertEqual(self.journal_count(), 0)

    def test_api_close_locks_approved_run(self):
        grant(self.approver, "add_payrollrun", "change_payrollrun", "view_payrollrun", "approve_payrollrun")
        approval.submit_for_approval(self.run, self.preparer)
        approval.approve(self.run, self.approver)
        response = self.api(self.approver).post(f"/api/v1/payroll-runs/{self.run.pk}/close/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.reload().status, PayrollRun.Status.LOCKED)
        self.assertEqual(self.journal_count(), 1)

    def test_api_close_requires_approve_permission(self):
        grant(self.preparer, "add_payrollrun", "change_payrollrun", "view_payrollrun")
        approval.submit_for_approval(self.run, self.preparer)
        approval.approve(self.run, self.approver)
        response = self.api(self.preparer).post(f"/api/v1/payroll-runs/{self.run.pk}/close/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.reload().status, PayrollRun.Status.APPROVED)

    def test_api_cannot_patch_closed_or_status(self):
        grant(self.preparer, "change_payrollrun", "view_payrollrun")
        self.api(self.preparer).patch(
            f"/api/v1/payroll-runs/{self.run.pk}/",
            {"closed": True, "status": "locked"},
            format="json",
        )
        self.assertEqual(self.reload().status, PayrollRun.Status.DRAFT)
        self.assertFalse(self.run.closed)
        self.assertEqual(self.journal_count(), 0)
