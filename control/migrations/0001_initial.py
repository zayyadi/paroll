from __future__ import annotations

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("company", "0003_backfill_memberships"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Plan",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80)),
                ("slug", models.SlugField(max_length=80, unique=True)),
                ("tagline", models.CharField(blank=True, max_length=200)),
                (
                    "monthly_price_ngn",
                    models.DecimalField(
                        decimal_places=2,
                        default=0,
                        help_text="Flat price per month in NGN. Zero means free.",
                        max_digits=12,
                    ),
                ),
                (
                    "annual_monthly_price_ngn",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="Per-month equivalent when billed annually.",
                        max_digits=12,
                        null=True,
                    ),
                ),
                ("seats_included", models.PositiveIntegerField(default=10)),
                (
                    "max_seats",
                    models.PositiveIntegerField(
                        blank=True,
                        help_text="Hard cap; blank means the plan scales with per-seat pricing.",
                        null=True,
                    ),
                ),
                (
                    "per_extra_seat_ngn",
                    models.DecimalField(decimal_places=2, default=0, max_digits=10),
                ),
                ("trial_days", models.PositiveIntegerField(default=14)),
                ("features", models.JSONField(blank=True, default=list)),
                ("is_active", models.BooleanField(default=True)),
                ("sort_order", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["sort_order", "monthly_price_ngn", "name"]},
        ),
        migrations.CreateModel(
            name="Tenant",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("slug", models.SlugField(help_text="Subdomain label: <slug>.<TENANT_BASE_DOMAIN>.", max_length=63, unique=True)),
                (
                    "state",
                    models.CharField(
                        choices=[
                            ("requested", "Requested"),
                            ("validated", "Email validated"),
                            ("awaiting_payment", "Awaiting payment"),
                            ("provisioning", "Provisioning"),
                            ("seeding", "Seeding"),
                            ("ready", "Ready"),
                            ("failed", "Failed"),
                            ("suspended", "Suspended"),
                            ("deleting", "Deleting"),
                            ("deleted", "Deleted"),
                        ],
                        db_index=True,
                        default="requested",
                        max_length=24,
                    ),
                ),
                ("db_name", models.CharField(max_length=63, unique=True)),
                ("db_user", models.CharField(max_length=63, unique=True)),
                ("db_password_encrypted", models.TextField(blank=True)),
                ("db_host", models.CharField(blank=True, max_length=255)),
                ("db_port", models.PositiveIntegerField(default=5432)),
                ("app_version", models.CharField(blank=True, max_length=40)),
                ("schema_version", models.CharField(blank=True, max_length=40)),
                ("owner_email", models.EmailField(blank=True)),
                ("owner_name", models.CharField(blank=True, max_length=150)),
                ("industry", models.CharField(blank=True, max_length=80)),
                ("employee_band", models.CharField(blank=True, max_length=20)),
                ("failure_reason", models.TextField(blank=True)),
                ("provisioning_started_at", models.DateTimeField(blank=True, null=True)),
                ("ready_at", models.DateTimeField(blank=True, null=True)),
                ("suspended_at", models.DateTimeField(blank=True, null=True)),
                ("deleted_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "company",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="tenant",
                        to="company.company",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="owned_tenants",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "plan",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="tenants",
                        to="control.plan",
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="ProvisioningEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("step", models.CharField(max_length=60)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("started", "Started"),
                            ("ok", "OK"),
                            ("failed", "Failed"),
                            ("skipped", "Skipped"),
                        ],
                        max_length=12,
                    ),
                ),
                ("message", models.TextField(blank=True)),
                ("duration_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("actor", models.CharField(blank=True, max_length=120)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "tenant",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="events",
                        to="control.tenant",
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="Subscription",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("trialing", "Trialing"),
                            ("active", "Active"),
                            ("past_due", "Past due"),
                            ("canceled", "Canceled"),
                            ("expired", "Expired"),
                        ],
                        db_index=True,
                        default="trialing",
                        max_length=16,
                    ),
                ),
                ("seats", models.PositiveIntegerField(default=1)),
                ("trial_ends_at", models.DateTimeField(blank=True, null=True)),
                ("current_period_start", models.DateTimeField(blank=True, null=True)),
                ("current_period_end", models.DateTimeField(blank=True, null=True)),
                ("next_charge_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("paystack_customer_code", models.CharField(blank=True, max_length=80)),
                ("paystack_authorization_code", models.TextField(blank=True)),
                ("last_charge_reference", models.CharField(blank=True, max_length=120)),
                ("last_charge_at", models.DateTimeField(blank=True, null=True)),
                ("failed_charge_count", models.PositiveIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "plan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="subscriptions",
                        to="control.plan",
                    ),
                ),
                (
                    "tenant",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="subscription",
                        to="control.tenant",
                    ),
                ),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(
            model_name="tenant",
            index=models.Index(fields=["state", "created_at"], name="control_ten_state_cce350_idx"),
        ),
        migrations.AddIndex(
            model_name="provisioningevent",
            index=models.Index(fields=["tenant", "step", "status"], name="control_pro_tenant__4c033c_idx"),
        ),
    ]
