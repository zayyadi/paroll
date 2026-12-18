from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.core.cache import cache
from django.contrib.auth.tokens import default_token_generator
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.urls import reverse
from django.test import override_settings
from unittest.mock import patch

from company.models import Company
from users.email_backend import send_mail
from users.tasks import send_custom_mail_task


TEST_TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": False,
        "OPTIONS": {
            "loaders": [
                (
                    "django.template.loaders.locmem.Loader",
                    {
                        "email/test_async_email.html": "Hello {{ name }}",
                        "email/test_model_email.html": "Hello {{ company.name }}",
                    },
                )
            ]
        },
    }
]


@override_settings(TEMPLATES=TEST_TEMPLATES)
class AsyncEmailBackendTests(TestCase):
    @patch("users.email_backend.render_to_string")
    @patch("users.email_backend.send_custom_mail_task.delay")
    def test_send_mail_queues_background_task_without_rendering_inline(
        self, mocked_delay, mocked_render
    ):
        company = Company.objects.create(name="Ada Co")

        result = send_mail(
            subject="Welcome",
            template_name="email/test_model_email.html",
            context={"company": company},
            from_email="noreply@example.com",
            recipient_list=["ada@example.com"],
            attachments=[
                {
                    "filename": "welcome.pdf",
                    "content": b"%PDF",
                    "mimetype": "application/pdf",
                }
            ],
        )

        self.assertEqual(result, mocked_delay.return_value)
        mocked_delay.assert_called_once()
        payload = mocked_delay.call_args.args[0]
        self.assertIsInstance(payload, str)
        mocked_render.assert_not_called()

    @patch("users.email_backend.logger")
    @patch(
        "users.email_backend.send_custom_mail_task.delay",
        side_effect=RuntimeError("broker down"),
    )
    def test_send_mail_does_not_raise_when_queueing_fails(
        self, mocked_delay, mocked_logger
    ):
        result = send_mail(
            subject="Welcome",
            template_name="email/test_async_email.html",
            context={"name": "Ada"},
            from_email="noreply@example.com",
            recipient_list=["ada@example.com"],
        )

        self.assertIsNone(result)
        mocked_delay.assert_called_once()
        mocked_logger.exception.assert_called_once()

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        TEMPLATES=TEST_TEMPLATES,
    )
    def test_background_task_sends_rendered_email(self):
        company = Company.objects.create(name="Ada Co")

        with patch("users.email_backend.send_custom_mail_task.delay") as mocked_delay:
            send_mail(
                subject="Welcome",
                template_name="email/test_model_email.html",
                context={"company": company},
                from_email="noreply@example.com",
                recipient_list=["ada@example.com"],
                attachments=[
                    {
                        "filename": "welcome.pdf",
                        "content": b"%PDF",
                        "mimetype": "application/pdf",
                    }
                ],
            )

        payload = mocked_delay.call_args.args[0]

        result = send_custom_mail_task(payload)

        self.assertEqual(result, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].body, "Hello Ada Co")
        self.assertEqual(mail.outbox[0].attachments[0][0], "welcome.pdf")
        self.assertEqual(mail.outbox[0].attachments[0][1], b"%PDF")


class UsersManagersTests(TestCase):
    def test_create_user(self):
        User = get_user_model()
        user = User.objects.create_user(email="normal@user.com", password="foo")
        self.assertEqual(user.email, "normal@user.com")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        # CustomUser derives username from email.
        self.assertEqual(user.username, user.email)
        with self.assertRaises(ValueError):
            User.objects.create_user()
        with self.assertRaises(ValueError):
            User.objects.create_user(email="")
        with self.assertRaises(ValueError):
            User.objects.create_user(email="", password="foo")

    def test_create_superuser(self):
        User = get_user_model()
        admin_user = User.objects.create_superuser(
            email="super@user.com", password="foo"
        )
        self.assertEqual(admin_user.email, "super@user.com")
        self.assertTrue(admin_user.is_active)
        self.assertTrue(admin_user.is_staff)
        self.assertTrue(admin_user.is_superuser)
        # CustomUser derives username from email.
        self.assertEqual(admin_user.username, admin_user.email)
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="super@user.com", password="foo", is_superuser=False
            )


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class AccountActivationTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.user = self.User.objects.create_user(
            email="inactive@example.com",
            first_name="Inactive",
            last_name="User",
            password="StrongPass123!",
            is_active=False,
        )

    def test_activate_account_with_valid_token(self):
        uidb64 = urlsafe_base64_encode(force_bytes(self.user.pk))
        token = default_token_generator.make_token(self.user)
        cache.set(f"registration_otp_{self.user.email}", "123456", timeout=600)

        response = self.client.get(
            reverse("users:activate", kwargs={"uidb64": uidb64, "token": token})
        )
        self.user.refresh_from_db()

        self.assertRedirects(response, reverse("users:login"))
        self.assertTrue(self.user.is_active)
        self.assertIsNone(cache.get(f"registration_otp_{self.user.email}"))

    def test_activate_account_with_invalid_token(self):
        uidb64 = urlsafe_base64_encode(force_bytes(self.user.pk))

        response = self.client.get(
            reverse("users:activate", kwargs={"uidb64": uidb64, "token": "bad-token"})
        )
        self.user.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.user.is_active)

    def test_verify_registration_otp_missing_email_is_safe(self):
        response = self.client.get(
            reverse("users:verify_registration_otp", kwargs={"email": "missing@x.com"})
        )
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/verify_registration_otp.html")

    def test_resend_registration_activation_for_inactive_user(self):
        response = self.client.post(
            reverse(
                "users:resend_registration_activation",
                kwargs={"email": self.user.email},
            )
        )
        self.assertRedirects(
            response,
            reverse(
                "users:verify_registration_otp",
                kwargs={"email": self.user.email},
            ),
        )
        self.assertIsNotNone(cache.get(f"registration_otp_{self.user.email}"))

    def test_resend_registration_activation_is_rate_limited(self):
        self.client.post(
            reverse(
                "users:resend_registration_activation",
                kwargs={"email": self.user.email},
            )
        )
        response = self.client.post(
            reverse(
                "users:resend_registration_activation",
                kwargs={"email": self.user.email},
            ),
            follow=True,
        )
        self.assertContains(response, "Please wait")

    def test_verify_registration_otp_redirects_if_user_is_active(self):
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        response = self.client.get(
            reverse(
                "users:verify_registration_otp",
                kwargs={"email": self.user.email},
            )
        )
        self.assertEqual(response.status_code, 200)


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    MULTI_COMPANY_MEMBERSHIP_ENABLED=False,
)
class LoginSecurityTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.company = Company.objects.create(name="Acme Security")
        self.user = self.User.objects.create_user(
            email="secure-login@example.com",
            first_name="Secure",
            last_name="User",
            password="StrongPass123!",
            is_active=True,
            company=self.company,
            active_company=self.company,
        )

    def test_login_rejects_external_next_redirect(self):
        response = self.client.post(
            reverse("users:login") + "?next=https://evil.example/steal",
            {"username": self.user.email, "password": "StrongPass123!"},
        )
        self.assertRedirects(response, reverse("payroll:index"))

    def test_login_default_redirect_is_not_public_landing_page(self):
        response = self.client.post(
            reverse("users:login"),
            {"username": self.user.email, "password": "StrongPass123!"},
        )
        self.assertRedirects(response, reverse("payroll:index"))
        self.assertNotEqual(reverse("payroll:index"), "/")

    def test_login_page_uses_editorial_auth_shell(self):
        response = self.client.get(reverse("users:login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Editorial Command")
        self.assertContains(response, "Manrope")


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    MULTI_COMPANY_MEMBERSHIP_ENABLED=False,
)
class RootRoutingTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Root Routing Co")
        self.user = get_user_model().objects.create_user(
            email="root@example.com",
            first_name="Root",
            last_name="User",
            password="StrongPass123!",
            company=self.company,
            active_company=self.company,
            is_active=True,
        )

    def test_root_shows_public_homepage_to_anonymous_user(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "control/home.html")

    def test_root_renders_dashboard_for_authenticated_user(self):
        self.client.force_login(self.user)
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "home_normal.html")


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    OTP_MAX_ATTEMPTS=2,
    OTP_ATTEMPT_WINDOW_SECONDS=60,
    OTP_LOCKOUT_SECONDS=60,
)
class OtpHardeningTests(TestCase):
    def test_registration_otp_locks_after_retries(self):
        email = "missing@example.com"
        url = reverse("users:verify_registration_otp", kwargs={"email": email})

        self.client.post(url, {"otp": "111111"})
        self.client.post(url, {"otp": "222222"})
        response = self.client.post(url, {"otp": "333333"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Too many attempts")


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    MULTI_COMPANY_MEMBERSHIP_ENABLED=False,
)
class UserRouteHardeningTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="User Route Co")
        self.user = get_user_model().objects.create_user(
            email="user-routes@example.com",
            first_name="Route",
            last_name="Tester",
            password="StrongPass123!",
            company=self.company,
            active_company=self.company,
            is_active=True,
        )
        self.client.force_login(self.user)

    def test_send_otp_requires_post(self):
        response = self.client.get(reverse("users:send_otp"))
        self.assertEqual(response.status_code, 405)

    def test_password_view_renders_django_password_change_template(self):
        response = self.client.get(reverse("users:password"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/password_change_form.html")
        self.assertContains(response, 'href="#main-content"')
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertNotContains(response, "../base/base.html")
        self.assertNotContains(response, "Cool stuff")

    def test_social_login_uses_link_navigation_without_inline_handlers(self):
        response = self.client.get(reverse("users:socials"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/socials.html")
        self.assertContains(response, "Continue With GitHub")
        self.assertContains(response, 'href="#main-content"')
        self.assertNotContains(response, "onclick=")

    def test_password_view_redirects_with_namespace_after_success(self):
        response = self.client.post(
            reverse("users:password"),
            {
                "old_password": "StrongPass123!",
                "new_password1": "EvenStrongerPass123!",
                "new_password2": "EvenStrongerPass123!",
            },
        )
        self.assertRedirects(response, reverse("users:password"))


GOOGLE_SSO_SETTINGS = {
    "SOCIAL_AUTH_GOOGLE_OAUTH2_KEY": "test-client-id",
    "SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET": "test-client-secret",
    "GOOGLE_SSO_ENABLED": True,
    # Don't inherit a real allow-list from the developer's .env.
    "SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_DOMAINS": [],
    "SOCIAL_AUTH_REDIRECT_IS_HTTPS": False,
    "MULTI_COMPANY_MEMBERSHIP_ENABLED": False,
    "CACHES": {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
}


@override_settings(**GOOGLE_SSO_SETTINGS)
class GoogleSSOTests(TestCase):
    """Drive the real /oauth/ begin -> complete flow with Google's HTTP calls stubbed."""

    def setUp(self):
        self.company = Company.objects.create(name="Google SSO Co")
        self.user = get_user_model().objects.create_user(
            email="ada@example.com",
            first_name="Ada",
            last_name="Lovelace",
            password="StrongPass123!",
            company=self.company,
            active_company=self.company,
            is_active=True,
        )

    def _google_sign_in(self, email="ada@example.com", verified=True, sub="google-uid-1", next_url=None):
        begin = reverse("social:begin", args=["google-oauth2"])
        if next_url:
            begin += f"?next={next_url}"
        response = self.client.get(begin)
        self.assertEqual(response.status_code, 302)
        self.assertIn("accounts.google.com", response["Location"])
        state = self.client.session["google-oauth2_state"]

        profile = {
            "sub": sub,
            "email": email,
            "email_verified": verified,
            "given_name": "Someone",
            "family_name": "Else",
        }
        with patch(
            "social_core.backends.google.GoogleOAuth2.request_access_token",
            return_value={"access_token": "token", "expires_in": 3600},
        ), patch(
            "social_core.backends.google.GoogleOAuth2.user_data",
            return_value=profile,
        ):
            return self.client.get(
                reverse("social:complete", args=["google-oauth2"]),
                {"state": state, "code": "auth-code"},
            )

    def _session_user_id(self):
        return self.client.session.get("_auth_user_id")

    def test_existing_user_signs_in_and_is_linked(self):
        response = self._google_sign_in()
        self.assertRedirects(response, reverse("payroll:index"), fetch_redirect_response=False)
        self.assertEqual(self._session_user_id(), str(self.user.pk))
        self.assertTrue(self.user.social_auth.filter(provider="google-oauth2", uid="google-uid-1").exists())

    def test_email_match_is_case_insensitive(self):
        self._google_sign_in(email="ADA@Example.com")
        self.assertEqual(self._session_user_id(), str(self.user.pk))

    def test_sign_in_does_not_overwrite_profile_names(self):
        self._google_sign_in()
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Ada", "Lovelace"))

    def test_unknown_email_is_refused_and_no_user_created(self):
        before = get_user_model().objects.count()
        response = self._google_sign_in(email="stranger@example.com")
        self.assertRedirects(response, reverse("users:login"), fetch_redirect_response=False)
        self.assertIsNone(self._session_user_id())
        self.assertEqual(get_user_model().objects.count(), before)

    def test_unverified_google_email_is_refused(self):
        response = self._google_sign_in(verified=False)
        self.assertRedirects(response, reverse("users:login"), fetch_redirect_response=False)
        self.assertIsNone(self._session_user_id())
        self.assertFalse(self.user.social_auth.exists())

    def test_inactive_user_is_refused(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self._google_sign_in()
        self.assertIsNone(self._session_user_id())

    def test_user_without_active_company_is_refused(self):
        self.company.is_active = False
        self.company.save(update_fields=["is_active"])
        response = self._google_sign_in()
        self.assertRedirects(response, reverse("users:login"), fetch_redirect_response=False)
        self.assertIsNone(self._session_user_id())

    @override_settings(SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_DOMAINS=["acme.ng"])
    def test_domain_allow_list_refuses_other_domains(self):
        self._google_sign_in()
        self.assertIsNone(self._session_user_id())

    def test_safe_next_url_is_honoured(self):
        response = self._google_sign_in(next_url="/users/settings")
        self.assertRedirects(response, "/users/settings", fetch_redirect_response=False)

    def test_external_next_url_is_ignored(self):
        response = self._google_sign_in(next_url="https://evil.example/steal")
        self.assertRedirects(response, reverse("payroll:index"), fetch_redirect_response=False)

    def test_login_page_links_straight_to_google(self):
        response = self.client.get(reverse("users:login"))
        self.assertContains(response, reverse("social:begin", args=["google-oauth2"]))

    @override_settings(GOOGLE_SSO_ENABLED=False)
    def test_login_page_hides_google_when_not_configured(self):
        response = self.client.get(reverse("users:login"))
        self.assertNotContains(response, "Sign in with Google")


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class JazzminAdminConfigTests(TestCase):
    """The admin theme must point at CustomUser, not Django's default auth.User."""

    def setUp(self):
        self.company = Company.objects.create(name="Admin Theme Co")
        self.user = get_user_model().objects.create_superuser(
            email="admin-theme@example.com",
            password="StrongPass123!",
            company=self.company,
            active_company=self.company,
        )
        self.client.force_login(self.user)

    def test_admin_pages_render_without_jazzmin_warnings(self):
        with self.assertNoLogs("jazzmin", level="WARNING"):
            for url in ["/admin/", "/admin/users/customuser/"]:
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_avatar_falls_back_to_placeholder_without_photo(self):
        from django.conf import settings

        avatar = settings.JAZZMIN_SETTINGS["user_avatar"](self.user)
        self.assertTrue(avatar.endswith("user2-160x160.jpg"))
