from __future__ import annotations

import hashlib
import hmac
import json
import time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from company.models import Company
from control import services
from control.crypto import decrypt, encrypt
from control.db import get_tenant, tenant_context
from control.forms import SignupForm
from control.integrations import paystack
from control.lookup import slug_from_host
from control.models import Plan, ProvisioningEvent, Tenant, TenantState
from control.state import InvalidTransition, transition

User = get_user_model()


class StateMachineTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="State Co")
        self.tenant = Tenant.objects.create(
            company=self.company,
            slug="state-co",
            db_name="t_stateco",
            db_user="r_stateco",
        )

    def test_valid_path_to_ready(self):
        transition(self.tenant, TenantState.VALIDATED)
        transition(self.tenant, TenantState.PROVISIONING)
        transition(self.tenant, TenantState.SEEDING)
        transition(self.tenant, TenantState.READY)

        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.READY)
        self.assertIsNotNone(self.tenant.ready_at)
        self.assertTrue(
            ProvisioningEvent.objects.filter(
                tenant=self.tenant, step="state:ready"
            ).exists()
        )

    def test_invalid_edge_raises(self):
        with self.assertRaises(InvalidTransition):
            transition(self.tenant, TenantState.READY)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.REQUESTED)

    def test_reentering_current_state_is_a_noop(self):
        transition(self.tenant, TenantState.VALIDATED)
        transition(self.tenant, TenantState.VALIDATED)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.VALIDATED)

    def test_failure_records_reason(self):
        transition(self.tenant, TenantState.VALIDATED)
        transition(self.tenant, TenantState.PROVISIONING)
        transition(self.tenant, TenantState.FAILED, reason="template missing")
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.FAILED)
        self.assertIn("template missing", self.tenant.failure_reason)


class CryptoTests(TestCase):
    def test_roundtrip(self):
        secret = "s3cret-db-password"
        token = encrypt(secret)
        self.assertNotIn(secret, token)
        self.assertEqual(decrypt(token), secret)

    def test_ciphertext_is_randomised(self):
        self.assertNotEqual(encrypt("same"), encrypt("same"))

    def test_tenant_password_property(self):
        company = Company.objects.create(name="Crypto Co")
        tenant = Tenant(company=company, slug="crypto", db_name="t_crypto", db_user="r_crypto")
        tenant.set_database_password("abc123")
        self.assertEqual(tenant.database_password, "abc123")


class LookupTests(TestCase):
    @override_settings(TENANT_BASE_DOMAIN="paynest.ng")
    def test_subdomain_extraction(self):
        self.assertEqual(slug_from_host("acme.paynest.ng"), "acme")
        self.assertEqual(slug_from_host("ACME.paynest.ng:443"), "acme")
        self.assertIsNone(slug_from_host("paynest.ng"))
        self.assertIsNone(slug_from_host("www.paynest.ng"))
        self.assertIsNone(slug_from_host("deep.acme.paynest.ng"))
        self.assertIsNone(slug_from_host("acme.example.com"))


class SlugTests(TestCase):
    @override_settings(TENANT_RESERVED_SLUGS=["app", "admin"])
    def test_reserved_and_duplicates_are_avoided(self):
        company = Company.objects.create(name="Admin")
        Tenant.objects.create(
            company=company, slug="admin-hq", db_name="t_a", db_user="r_a"
        )
        self.assertEqual(services.make_tenant_slug("Admin"), "admin-hq-2")

    def test_slug_is_host_safe(self):
        self.assertEqual(services.make_tenant_slug("  Acme & Sons Ltd "), "acme-sons-ltd")


class TokenTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Token Co")
        self.tenant = Tenant.objects.create(
            company=self.company,
            slug="token-co",
            db_name="t_token",
            db_user="r_token",
            owner_email="owner@token.ng",
        )

    def test_roundtrip(self):
        token = services.verification_token(self.tenant)
        self.assertEqual(services.tenant_from_token(token).pk, self.tenant.pk)

    def test_tampered_token_rejected(self):
        token = services.verification_token(self.tenant)
        with self.assertRaises(services.SignupError):
            services.tenant_from_token(token + "x")

    def test_expired_token_rejected(self):
        token = signing.dumps(
            {"t": self.tenant.pk, "e": self.tenant.owner_email},
            salt=services.VERIFY_SALT,
        )
        with patch("control.services.signing.loads", side_effect=signing.SignatureExpired):
            with self.assertRaises(services.SignupError):
                services.tenant_from_token(token)


class FormTests(TestCase):
    def base_data(self, **overrides):
        data = {
            "company_name": "Form Co",
            "industry": "technology",
            "employee_band": "11-50",
            "full_name": "Ada Okafor",
            "work_email": "ada@form.ng",
            "phone": "+2348012345678",
            "password1": "Str0ng-Pass-123!",
            "password2": "Str0ng-Pass-123!",
            "terms": "on",
            "website": "",
        }
        data.update(overrides)
        return data

    def test_valid_form(self):
        form = SignupForm(data=self.base_data())
        self.assertTrue(form.is_valid(), form.errors)

    def test_disposable_email_rejected(self):
        form = SignupForm(data=self.base_data(work_email="x@mailinator.com"))
        self.assertFalse(form.is_valid())
        self.assertIn("work_email", form.errors)

    def test_honeypot_rejected(self):
        form = SignupForm(data=self.base_data(website="http://spam.example"))
        self.assertFalse(form.is_valid())

    def test_password_mismatch_rejected(self):
        form = SignupForm(data=self.base_data(password2="different-123!"))
        self.assertFalse(form.is_valid())
        self.assertIn("password2", form.errors)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SignupFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.plan = Plan.objects.get(slug="growth")

    def test_homepage_renders_for_anonymous(self):
        response = self.client.get(reverse("root"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "control/home.html")
        self.assertContains(response, "own database")

    def test_signup_creates_workspace_and_sends_email(self):
        response = self.client.post(
            reverse("control:signup"),
            {
                "company_name": "Acme Foods Ltd",
                "industry": "manufacturing",
                "employee_band": "11-50",
                "full_name": "Ada Okafor",
                "work_email": "ada@acmefoods.ng",
                "phone": "",
                "password1": "Str0ng-Pass-123!",
                "password2": "Str0ng-Pass-123!",
                "plan": self.plan.pk,
                "terms": "on",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("control:signup_sent"))

        tenant = Tenant.objects.get(owner_email="ada@acmefoods.ng")
        self.assertEqual(tenant.state, TenantState.REQUESTED)
        self.assertEqual(tenant.company.name, "Acme Foods Ltd")
        self.assertEqual(tenant.plan, self.plan)
        self.assertTrue(tenant.db_name.startswith("t_"))
        self.assertTrue(tenant.db_user.startswith("r_"))
        # The password is stored encrypted, never in clear.
        self.assertNotIn("Str0ng", tenant.db_password_encrypted)
        self.assertTrue(tenant.database_password)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Confirm your PayNest workspace", mail.outbox[0].subject)

    def test_duplicate_email_is_rejected(self):
        services.create_signup(
            company_name="First Co",
            owner_email="dup@example.ng",
            password="Str0ng-Pass-123!",
        )
        response = self.client.post(
            reverse("control:signup"),
            {
                "company_name": "Second Co",
                "industry": "technology",
                "employee_band": "1-10",
                "full_name": "Ada",
                "work_email": "dup@example.ng",
                "password1": "Str0ng-Pass-123!",
                "password2": "Str0ng-Pass-123!",
                "terms": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")

    @patch("control.tasks.provision_tenant_task.delay")
    def test_verification_enqueues_provisioning(self, delay):
        tenant = services.create_signup(
            company_name="Verify Co",
            owner_email="owner@verify.ng",
            password="Str0ng-Pass-123!",
            plan=self.plan,
        )
        token = services.verification_token(tenant)
        response = self.client.get(reverse("control:verify", kwargs={"token": token}))
        self.assertEqual(response.status_code, 302)
        tenant.refresh_from_db()
        self.assertEqual(tenant.state, TenantState.VALIDATED)
        delay.assert_called_once_with(tenant.pk)

    @patch("control.tasks.provision_tenant_task.delay")
    def test_status_json_reports_state(self, delay):
        tenant = services.create_signup(
            company_name="Status Co",
            owner_email="owner@status.ng",
            password="Str0ng-Pass-123!",
        )
        token = services.verification_token(tenant)
        response = self.client.get(reverse("control:status_json", kwargs={"token": token}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], TenantState.REQUESTED)
        self.assertFalse(response.json()["ready"])

    @override_settings(PAYSTACK_SECRET_KEY="")
    @patch("control.tasks.provision_tenant_task.delay")
    def test_checkout_without_paystack_starts_trial(self, delay):
        tenant = services.create_signup(
            company_name="Trial Co",
            owner_email="owner@trial.ng",
            password="Str0ng-Pass-123!",
            plan=self.plan,
        )
        token = services.verification_token(tenant)
        response = self.client.post(
            reverse("control:checkout", kwargs={"token": token}), follow=False
        )
        self.assertEqual(response.status_code, 302)
        delay.assert_called_once()


class PaystackSignatureTests(TestCase):
    @override_settings(PAYSTACK_SECRET_KEY="sk_test_123")
    def test_legacy_signature(self):
        body = json.dumps({"event": "charge.success"}).encode()
        digest = hmac.new(b"sk_test_123", body, hashlib.sha512).hexdigest()
        self.assertTrue(
            paystack.verify_webhook_signature(body, {"x-paystack-signature": digest})
        )
        self.assertFalse(
            paystack.verify_webhook_signature(body, {"x-paystack-signature": "bad"})
        )

    @override_settings(PAYSTACK_SECRET_KEY="sk_test_123")
    def test_current_signature_with_tolerance(self):
        body = b'{"event":"charge.success"}'
        timestamp = str(int(time.time()))
        signed = timestamp.encode() + b"." + body
        digest = hmac.new(b"sk_test_123", signed, hashlib.sha512).hexdigest()
        headers = {"Paystack-Signature": f"t={timestamp},v1={digest}"}
        self.assertTrue(paystack.verify_webhook_signature(body, headers))

        stale = str(int(time.time()) - 3600)
        signed = stale.encode() + b"." + body
        digest = hmac.new(b"sk_test_123", signed, hashlib.sha512).hexdigest()
        self.assertFalse(
            paystack.verify_webhook_signature(
                body, {"Paystack-Signature": f"t={stale},v1={digest}"}
            )
        )

    @override_settings(PAYSTACK_SECRET_KEY="")
    def test_unconfigured_never_verifies(self):
        self.assertFalse(paystack.verify_webhook_signature(b"{}", {}))


class TenantContextTests(TestCase):
    def test_context_is_set_and_cleared(self):
        company = Company.objects.create(name="Ctx Co")
        tenant = Tenant.objects.create(
            company=company, slug="ctx-co", db_name="t_ctx", db_user="r_ctx"
        )
        self.assertIsNone(get_tenant())
        with tenant_context(tenant):
            self.assertEqual(get_tenant().pk, tenant.pk)
        self.assertIsNone(get_tenant())


class ProvisioningSagaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name="Saga Co")
        self.tenant = Tenant.objects.create(
            company=self.company,
            slug="saga-co",
            db_name="t_saga",
            db_user="r_saga",
            owner_email="owner@saga.ng",
            state=TenantState.VALIDATED,
        )
        self.tenant.set_database_password("pw")

    @patch("control.provisioning.steps.database.database_exists", return_value=False)
    def test_missing_template_fails_without_touching_state_machine_edges(self, _exists):
        from control.provisioning.steps import provision_tenant

        with self.assertRaises(Exception) as ctx:
            provision_tenant(self.tenant.pk)

        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.FAILED)
        self.assertIn("template", str(ctx.exception))
        self.assertTrue(
            ProvisioningEvent.objects.filter(
                tenant=self.tenant, step="validate", status="failed"
            ).exists()
        )

    def test_retry_after_failure_is_allowed(self):
        transition(self.tenant, TenantState.PROVISIONING)
        transition(self.tenant, TenantState.FAILED, reason="boom")
        transition(self.tenant, TenantState.PROVISIONING)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.PROVISIONING)
        self.assertEqual(self.tenant.failure_reason, "")

    @patch("control.provisioning.steps.database.drop_role")
    @patch("control.provisioning.steps.database.drop_database")
    def test_deprovision_drops_resources_and_scrubs_password(self, drop_db, drop_role):
        from control.provisioning.steps import deprovision_tenant

        transition(self.tenant, TenantState.PROVISIONING)
        transition(self.tenant, TenantState.SEEDING)
        transition(self.tenant, TenantState.READY)

        deprovision_tenant(self.tenant.pk)

        drop_db.assert_called_once_with(self.tenant.db_name)
        drop_role.assert_called_once_with(self.tenant.db_user)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.state, TenantState.DELETED)
        self.assertEqual(self.tenant.db_password_encrypted, "")


class GuardTests(TestCase):
    def test_unbound_tenant_query_raises(self):
        from control.db import TenantContextRequired, _guard_execute

        class FakeConnection:
            alias = "tenant"
            settings_dict = {"NAME": "t_somewhere"}

        with self.assertRaises(TenantContextRequired):
            _guard_execute(
                lambda *args: None,
                "SELECT 1",
                None,
                False,
                {"connection": FakeConnection()},
            )


@override_settings(
    TENANT_BASE_DOMAIN="example.test",
    ALLOWED_HOSTS=["testserver", ".example.test"],
    TENANCY_MODE="shared",
)
class HostResolutionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = Company.objects.create(name="Host Co")

    def test_unknown_subdomain_is_404_and_never_falls_back(self):
        response = self.client.get("/", HTTP_HOST="ghost.example.test")
        self.assertEqual(response.status_code, 404)

    def test_platform_host_is_untouched(self):
        response = self.client.get("/", HTTP_HOST="example.test")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "control/home.html")

    def test_unready_tenant_gets_503(self):
        Tenant.objects.create(
            company=self.company,
            slug="notready",
            db_name="t_notready",
            db_user="r_notready",
            state=TenantState.REQUESTED,
        )
        response = self.client.get("/", HTTP_HOST="notready.example.test")
        self.assertEqual(response.status_code, 503)
        self.assertTemplateUsed(response, "control/not_ready.html")

    def test_suspended_tenant_gets_402(self):
        Tenant.objects.create(
            company=self.company,
            slug="paused",
            db_name="t_paused",
            db_user="r_paused",
            state=TenantState.SUSPENDED,
        )
        response = self.client.get("/", HTTP_HOST="paused.example.test")
        self.assertEqual(response.status_code, 402)
        self.assertTemplateUsed(response, "control/suspended.html")


@override_settings(TENANCY_MODE="isolated", TENANCY_FAIL_CLOSED=True)
class FailClosedRoutingTests(TestCase):
    def test_business_query_without_tenant_raises(self):
        from control.db import TenantContextRequired
        from payroll.models import EmployeeProfile

        with self.assertRaises(TenantContextRequired):
            EmployeeProfile.objects.count()

    def test_identity_query_without_tenant_still_works(self):
        # Login, signup and admin legitimately query identity with no tenant.
        self.assertFalse(Company.objects.filter(name="__definitely_missing__").exists())


class CanaryTokenTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Canary Co")
        self.tenant = Tenant.objects.create(
            company=self.company, slug="canary-co", db_name="t_canary", db_user="r_canary"
        )
        self.other = Tenant(
            company=Company(name="Other Co"), slug="other-co", db_name="t_other", db_user="r_other"
        )
        self.other.pk = 999

    def test_token_is_stable_and_tenant_specific(self):
        from control.canary import canary_name, token_for

        self.assertEqual(token_for(self.tenant), token_for(self.tenant))
        self.assertNotEqual(token_for(self.tenant), token_for(self.other))
        self.assertTrue(canary_name(self.tenant).startswith("__canary_"))
        self.assertTrue(canary_name(self.tenant).endswith("__"))


class BaseUrlTests(TestCase):
    def setUp(self):
        company = Company.objects.create(name="URL Co")
        self.tenant = Tenant(
            company=company, slug="url-co", db_name="t_url", db_user="r_url"
        )

    @override_settings(TENANT_BASE_DOMAIN="paynest.ng", TENANCY_USE_HTTPS=True, TENANT_PUBLIC_PORT="")
    def test_default_https_port_is_omitted(self):
        self.assertEqual(self.tenant.base_url, "https://url-co.paynest.ng")

    @override_settings(TENANT_BASE_DOMAIN="paynest.ng", TENANCY_USE_HTTPS=True, TENANT_PUBLIC_PORT="443")
    def test_explicit_443_is_omitted(self):
        self.assertEqual(self.tenant.base_url, "https://url-co.paynest.ng")

    @override_settings(TENANT_BASE_DOMAIN="localhost", TENANCY_USE_HTTPS=False, TENANT_PUBLIC_PORT="8085")
    def test_non_standard_http_port_is_included(self):
        self.assertEqual(self.tenant.base_url, "http://url-co.localhost:8085")


class SignupRoleTests(TestCase):
    def test_owner_is_admin_and_membership_owner(self):
        from django.contrib.auth.models import Group
        from company.models import CompanyMembership

        tenant = services.create_signup(
            company_name="Role Co",
            owner_email="owner@role.ng",
            password="Str0ng-Pass-123!",
        )
        self.assertEqual(tenant.owner.email, "owner@role.ng")
        membership = CompanyMembership.objects.get(
            user=tenant.owner, company=tenant.company
        )
        self.assertEqual(membership.role, CompanyMembership.ROLE_OWNER)
        self.assertTrue(membership.is_default)
        admin_group = Group.objects.filter(name="Admin").first()
        if admin_group is not None:
            self.assertIn(admin_group, tenant.owner.groups.all())
