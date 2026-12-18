"""End-to-end tenancy tests against a real PostgreSQL cluster.

Skipped unless ``TENANCY_INTEGRATION=1``. Run them with::

    scripts/tenancy-smoke.sh

The test creates a dedicated database per workspace, dumps it, restores it,
drills it, audits it and deprovisions it. That is the whole promise of the
architecture, exercised rather than mocked.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from unittest import skipUnless

from django.conf import settings
from django.test import TransactionTestCase, override_settings

from control import services
from control.audit import audit_tenant
from control.backups.dump import dump_tenant
from control.backups.files import list_manifests
from control.backups.restore import drill_tenant, restore_tenant
from control.models import Tenant, TenantState
from control.provisioning import database

INTEGRATION = os.environ.get("TENANCY_INTEGRATION") == "1"

# Django validates every alias listed in ``databases``. The tenant alias only
# exists while a tenant is bound, so give the test harness a placeholder that
# configure_tenant_alias() repoints at the real database.
if INTEGRATION:
    _default = settings.DATABASES["default"]
    settings.DATABASES.setdefault(
        "tenant",
        {
            "ENGINE": _default["ENGINE"],
            "NAME": "",
            "USER": "",
            "PASSWORD": "",
            "HOST": _default.get("HOST", "127.0.0.1"),
            "PORT": _default.get("PORT", 5432),
            "CONN_MAX_AGE": 0,
            "CONN_HEALTH_CHECKS": False,
            "ATOMIC_REQUESTS": False,
            "AUTOCOMMIT": True,
            "OPTIONS": {},
            "TIME_ZONE": None,
            "TEST": {"MIRROR": "default", "NAME": None},
        },
    )


@skipUnless(
    INTEGRATION,
    "set TENANCY_INTEGRATION=1 and run against a disposable Postgres cluster",
)
class TenancyEndToEndTests(TransactionTestCase):
    databases = {"default", "tenant"} if INTEGRATION else {"default"}

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="paroll-backups-")
        self.overrides = override_settings(
            TENANT_BACKUP_DIR=self.tmpdir,
            TENANCY_PROVISION_SYNC=True,
            TENANCY_VERIFY_ROLE_ISOLATION=True,
            TENANCY_SEND_WELCOME_EMAIL=False,
        )
        self.overrides.enable()
        self.addCleanup(self.overrides.disable)
        self.addCleanup(shutil.rmtree, self.tmpdir, True)

        template = getattr(settings, "TENANT_TEMPLATE_NAME", "tenant_template")
        if not database.database_exists(template):
            self.skipTest(f"{template} is missing; run build_tenant_template first")

        # The integration cluster is disposable, so closing PUBLIC CONNECT on
        # the test database is safe and makes the isolation check meaningful.
        with database.maintenance_connection() as conn, conn.cursor() as cur:
            name = database.quote_ident(settings.DATABASES["default"]["NAME"])
            owner = database.quote_ident(settings.DATABASES["default"]["USER"])
            cur.execute(f"REVOKE CONNECT ON DATABASE {name} FROM PUBLIC")
            cur.execute(f"GRANT CONNECT ON DATABASE {name} TO {owner}")

        self.tenant = None

    def tearDown(self):
        if self.tenant and Tenant.objects.filter(pk=self.tenant.pk).exists():
            from control.provisioning.steps import deprovision_tenant

            try:
                deprovision_tenant(self.tenant.pk, actor="integration-teardown")
            except Exception:
                pass

    def test_signup_provision_backup_drill_restore_audit_deprovision(self):
        tenant = services.create_signup(
            company_name="Integration Foods",
            owner_email="owner@integration.ng",
            password="Str0ng-Pass-123!",
            full_name="Ada Integration",
            industry="manufacturing",
            employee_band="11-50",
        )
        self.tenant = tenant
        self.assertEqual(tenant.state, TenantState.REQUESTED)

        services.verify_email(tenant)
        tenant.refresh_from_db()
        self.assertEqual(
            tenant.state, TenantState.READY, msg=tenant.failure_reason
        )
        self.assertTrue(database.database_exists(tenant.db_name))
        self.assertTrue(database.role_exists(tenant.db_user))

        # 1. Backup: encrypted file + signed manifest.
        manifest = dump_tenant(tenant)
        self.assertTrue(os.path.exists(manifest["cipher_path"]))
        self.assertTrue(os.path.exists(manifest["manifest_path"]))
        self.assertEqual(len(list_manifests(tenant.slug)), 1)

        # 2. Drill: restore into a throwaway database and verify identity.
        drill = drill_tenant(tenant)
        self.assertEqual(drill["companies"], 1)
        self.assertGreater(drill["migrations"], 0)
        self.assertFalse(database.database_exists(drill["target"]))

        # 3. Audit: one company, no foreign rows, no platform tables,
        #    no route from the tenant role into the platform database.
        report = audit_tenant(tenant, check_isolation=True)
        self.assertTrue(report.ok, msg=[f.__dict__ for f in report.findings])
        self.assertEqual(report.tables > 0, True)

        # 3b. Canary: plant a derived token and prove it appears only here.
        from control import canary

        canary.plant(tenant)
        self.assertEqual(canary.scan(), [])

        # 4. Real restore over the live database.
        result = restore_tenant(tenant, confirm=True)
        self.assertEqual(result["companies"], 1)
        self.assertEqual(result["company"], "Integration Foods")

        # 5. Deprovision: database and role gone, password scrubbed.
        from control.provisioning.steps import deprovision_tenant

        deprovision_tenant(tenant.pk, actor="integration")
        tenant.refresh_from_db()
        self.assertEqual(tenant.state, TenantState.DELETED)
        self.assertFalse(database.database_exists(tenant.db_name))
        self.assertFalse(database.role_exists(tenant.db_user))
        self.assertEqual(tenant.db_password_encrypted, "")
