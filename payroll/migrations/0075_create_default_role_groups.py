from django.db import migrations

# Frozen copy of the role definitions in payroll.permissions
# (setup_groups_and_permissions) as of this migration. Do not import that
# module here: a migration must keep doing the same thing even after the live
# code changes.
CRUD = ("add", "change", "delete", "view")


def _crud(model):
    return [f"{action}_{model}" for action in CRUD]


ROLE_PERMISSIONS = {
    "Admin": {
        "users": _crud("customuser"),
        "payroll": [
            *_crud("leaverequest"),
            *_crud("leavepolicy"),
            *_crud("employeeprofile"),
            *_crud("payroll"),
            *_crud("payrollrun"),
            "approve_payrollrun",
            *_crud("iou"),
            *_crud("allowance"),
            *_crud("deduction"),
            "view_audittrail",
        ],
    },
    "HR": {
        "users": ["view_customuser", "change_customuser"],
        "payroll": [
            *_crud("leaverequest"),
            *_crud("leavepolicy"),
            *_crud("employeeprofile"),
            *_crud("iou"),
            "view_payroll",
            "change_payroll",
            "view_payrollrun",
            "change_payrollrun",
            *_crud("allowance"),
            *_crud("deduction"),
        ],
    },
    "Supervisor": {
        "payroll": [
            "change_leaverequest",
            "view_leaverequest",
            "view_leavepolicy",
            "view_employeeprofile",
        ],
    },
    # Self-service only. view/change_employeeprofile are withheld on purpose:
    # they gate HR/management screens and editing colleagues' profiles.
    "Employee": {
        "payroll": [
            "add_leaverequest",
            "view_leaverequest",
            "delete_leaverequest",
            "view_leavepolicy",
            "add_iou",
            "view_iou",
            "delete_iou",
            "view_payroll",
        ],
    },
}


def _ensure_permissions_exist(apps):
    """Permissions are normally created post_migrate, which has not run yet
    on a fresh database. The historical AppConfig stub lacks models_module,
    which create_permissions checks, so set it for the call."""
    from django.contrib.auth.management import create_permissions

    for app_config in apps.get_app_configs():
        original = getattr(app_config, "models_module", None)
        app_config.models_module = original or True
        try:
            create_permissions(app_config, verbosity=0, apps=apps)
        finally:
            app_config.models_module = original


def create_default_role_groups(apps, schema_editor):
    """Create the default role groups that are missing.

    Groups that already exist are left untouched, so permissions an
    administrator has customised are never overwritten.
    """
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")

    _ensure_permissions_exist(apps)

    super_admin, created = Group.objects.get_or_create(name="Super Admin")
    if created:
        super_admin.permissions.set(Permission.objects.all())

    for name, perms_by_app in ROLE_PERMISSIONS.items():
        group, created = Group.objects.get_or_create(name=name)
        if not created:
            continue
        for app_label, codenames in perms_by_app.items():
            group.permissions.add(
                *Permission.objects.filter(
                    content_type__app_label=app_label, codename__in=codenames
                )
            )


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("users", "0004_customuser_active_company"),
        ("payroll", "0074_grant_approve_payrollrun"),
    ]

    operations = [
        migrations.RunPython(create_default_role_groups, migrations.RunPython.noop),
    ]
