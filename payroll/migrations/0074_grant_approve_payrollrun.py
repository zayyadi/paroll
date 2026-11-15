from django.db import migrations


def grant_approve_payrollrun(apps, schema_editor):
    """Give existing Admin and Super Admin groups the new approve permission,
    so tenants can still approve and lock pay runs after deploy. HR and
    Payroll Processor roles keep preparing and submitting only."""
    from django.contrib.auth.management import create_permissions

    # Permissions are normally created post_migrate; create them now. The
    # historical AppConfig stub lacks models_module, which create_permissions
    # checks, so set it for the call.
    app_config = apps.get_app_config("payroll")
    app_config.models_module = True
    create_permissions(app_config, verbosity=0, apps=apps)
    app_config.models_module = None
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    permission = Permission.objects.filter(
        content_type__app_label="payroll", codename="approve_payrollrun"
    ).first()
    if permission is None:
        return
    for group in Group.objects.filter(name__in=["Admin", "Super Admin"]):
        group.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("payroll", "0073_payroll_run_approval_trail"),
    ]

    operations = [
        migrations.RunPython(grant_approve_payrollrun, migrations.RunPython.noop),
    ]
