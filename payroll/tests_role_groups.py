import importlib

from django.apps import apps as global_apps
from django.contrib.auth.models import Group, Permission
from django.test import TestCase

from payroll.permissions import setup_groups_and_permissions

migration = importlib.import_module("payroll.migrations.0075_create_default_role_groups")

ROLES = ["Super Admin", "Admin", "HR", "Supervisor", "Employee"]


def _perm_keys(group):
    return set(
        group.permissions.values_list("content_type__app_label", "codename")
    )


class DefaultRoleGroupsMigrationTests(TestCase):
    """The test database is built by running migrations, so 0075 has run."""

    def test_fresh_database_has_default_role_groups(self):
        self.assertEqual(
            set(Group.objects.filter(name__in=ROLES).values_list("name", flat=True)),
            set(ROLES),
        )

    def test_admin_can_approve_pay_runs(self):
        self.assertIn(("payroll", "approve_payrollrun"), _perm_keys(Group.objects.get(name="Admin")))

    def test_migration_matches_setup_groups_and_permissions(self):
        from_migration = {
            name: _perm_keys(Group.objects.get(name=name)) for name in ROLES if name != "Super Admin"
        }
        setup_groups_and_permissions()
        from_setup = {
            name: _perm_keys(Group.objects.get(name=name)) for name in ROLES if name != "Super Admin"
        }
        self.assertEqual(from_migration, from_setup)

    def test_existing_groups_are_not_overwritten(self):
        admin = Group.objects.get(name="Admin")
        custom = Permission.objects.get(content_type__app_label="payroll", codename="view_payroll")
        admin.permissions.set([custom])

        migration.create_default_role_groups(global_apps, None)

        self.assertEqual(list(admin.permissions.all()), [custom])
