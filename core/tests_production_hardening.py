import sys
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

import core.settings as project_settings


class ProductionHardeningSettingsTests(SimpleTestCase):
    @skipUnless(
        not settings.DEBUG and "test" not in sys.argv,
        "Production-hardening defaults are validated outside the test runner "
        "(requires DEBUG=False and a non-test invocation).",
    )
    def test_default_settings_are_safe_when_debug_is_false(self):
        self.assertFalse(project_settings.DEBUG)
        self.assertTrue(project_settings.SECURE_SSL_REDIRECT)
        self.assertGreaterEqual(project_settings.SECURE_HSTS_SECONDS, 31536000)
        self.assertEqual(project_settings.X_FRAME_OPTIONS, "DENY")
        self.assertTrue(project_settings.ACCOUNTING_SUPERUSER_ONLY_UNTIL_TENANT_SCOPED)

    def test_celery_queues_are_declared_separately_from_task_routes(self):
        self.assertIn("notifications_normal", project_settings.CELERY_TASK_QUEUES)
        self.assertIn("notifications_low", project_settings.CELERY_TASK_QUEUES)
        self.assertEqual(
            project_settings.CELERY_TASK_ROUTES[
                "payroll.send_payslips_for_payroll_run"
            ]["queue"],
            "notifications_normal",
        )


class HealthProbeRedirectTests(SimpleTestCase):
    """Container healthchecks hit gunicorn/daphne over plain HTTP on localhost."""

    def test_probes_answer_plain_http_when_ssl_redirect_is_on(self):
        import core.settings_saas as saas_settings

        with self.settings(
            SECURE_SSL_REDIRECT=True,
            SECURE_REDIRECT_EXEMPT=saas_settings.SECURE_REDIRECT_EXEMPT,
            ALLOWED_HOSTS=["127.0.0.1"],
        ):
            response = self.client.get("/health/", HTTP_HOST="127.0.0.1:8000")
            self.assertEqual(response.status_code, 200)
            # Everything else is still forced onto HTTPS.
            response = self.client.get("/users/login", HTTP_HOST="127.0.0.1:8000")
            self.assertEqual(response.status_code, 301)
