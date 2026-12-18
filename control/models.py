"""Control-plane models.

These tables are the *platform* database (``default``): identity, tenancy,
billing and the provisioning ledger. They are never routed to a tenant
database — see ``control.routers.PlatformOnlyRouter``.
"""

from __future__ import annotations

import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from control.crypto import decrypt, encrypt


class TenantState(models.TextChoices):
    """Lifecycle of one client workspace.

    ``ready`` is the only state in which a tenant host serves requests.
    ``suspended`` keeps data and blocks access; ``deleting``/``deleted`` are
    terminal and are only reachable through an explicit operator action.
    """

    REQUESTED = "requested", "Requested"
    VALIDATED = "validated", "Email validated"
    AWAITING_PAYMENT = "awaiting_payment", "Awaiting payment"
    PROVISIONING = "provisioning", "Provisioning"
    SEEDING = "seeding", "Seeding"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"
    SUSPENDED = "suspended", "Suspended"
    DELETING = "deleting", "Deleting"
    DELETED = "deleted", "Deleted"


def new_database_identifiers() -> tuple[str, str]:
    """Return ``(database_name, role_name)`` for a new tenant.

    A random suffix rather than the company slug is deliberate: the database
    name appears in backups, ``pg_stat_activity`` and support runbooks, and a
    client renaming their company must not imply a database rename.
    """
    suffix = secrets.token_hex(6)
    return f"t_{suffix}", f"r_{suffix}"


def new_database_password() -> str:
    """A high-entropy password for the per-tenant login role."""
    return secrets.token_urlsafe(32)


class Plan(models.Model):
    """A published subscription tier.

    Flat monthly price with an included seat band (the shape Nigerian SMBs
    actually buy), plus a per-extra-seat rate for overages.
    """

    name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=80, unique=True)
    tagline = models.CharField(max_length=200, blank=True)
    monthly_price_ngn = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0,
        help_text="Flat price per month in NGN. Zero means free.",
    )
    annual_monthly_price_ngn = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Per-month equivalent when billed annually.",
    )
    seats_included = models.PositiveIntegerField(default=10)
    max_seats = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Hard cap; blank means the plan scales with per-seat pricing.",
    )
    per_extra_seat_ngn = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )
    trial_days = models.PositiveIntegerField(default=14)
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "monthly_price_ngn", "name"]

    def __str__(self) -> str:
        return self.name


class Tenant(models.Model):
    """One client workspace and its dedicated database.

    The ``company`` row is the platform-side label used by identity and
    billing; the tenant database carries its own copy of the same row (same
    primary key) so business tables can keep a local foreign key. Nothing in
    this model is ever read on a tenant host except through the control
    plane's cache.
    """

    company = models.OneToOneField(
        "company.Company",
        on_delete=models.PROTECT,
        related_name="tenant",
    )
    slug = models.SlugField(
        max_length=63,
        unique=True,
        help_text="Subdomain label: <slug>.<TENANT_BASE_DOMAIN>.",
    )
    state = models.CharField(
        max_length=24,
        choices=TenantState.choices,
        default=TenantState.REQUESTED,
        db_index=True,
    )

    # Connection details. Names are generated, never derived from user input.
    db_name = models.CharField(max_length=63, unique=True)
    db_user = models.CharField(max_length=63, unique=True)
    db_password_encrypted = models.TextField(blank=True)
    db_host = models.CharField(max_length=255, blank=True)
    db_port = models.PositiveIntegerField(default=5432)

    # Release/schema bookkeeping for fleet migrations.
    app_version = models.CharField(max_length=40, blank=True)
    schema_version = models.CharField(max_length=40, blank=True)

    plan = models.ForeignKey(
        Plan,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tenants",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_tenants",
    )
    owner_email = models.EmailField(blank=True)
    owner_name = models.CharField(max_length=150, blank=True)
    industry = models.CharField(max_length=80, blank=True)
    employee_band = models.CharField(max_length=20, blank=True)

    failure_reason = models.TextField(blank=True)
    provisioning_started_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["state", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.slug} ({self.state})"

    # -- credentials -----------------------------------------------------

    def set_database_password(self, raw_password: str) -> None:
        self.db_password_encrypted = encrypt(raw_password)

    @property
    def database_password(self) -> str:
        return decrypt(self.db_password_encrypted)

    @property
    def base_url(self) -> str:
        domain = getattr(settings, "TENANT_BASE_DOMAIN", "localhost")
        scheme = "https" if getattr(settings, "TENANCY_USE_HTTPS", True) else "http"
        port = str(getattr(settings, "TENANT_PUBLIC_PORT", "") or "").strip()
        default_port = "443" if scheme == "https" else "80"
        host = f"{self.slug}.{domain}"
        if port and port != default_port:
            host = f"{host}:{port}"
        return f"{scheme}://{host}"

    @property
    def is_live(self) -> bool:
        return self.state == TenantState.READY

    @property
    def database_dsn(self) -> dict:
        return {
            "host": self.db_host or settings.TENANT_DB_HOST,
            "port": self.db_port or settings.TENANT_DB_PORT,
            "dbname": self.db_name,
            "user": self.db_user,
            "password": self.database_password,
        }


class ProvisioningEvent(models.Model):
    """Append-only log of provisioning steps and operator actions.

    Every step writes one row before and one after, so a failure at 2 a.m. has
    a timeline rather than a single ``failure_reason`` string.
    """

    class Status(models.TextChoices):
        STARTED = "started", "Started"
        OK = "ok", "OK"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="events",
    )
    step = models.CharField(max_length=60)
    status = models.CharField(max_length=12, choices=Status.choices)
    message = models.TextField(blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    actor = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "step", "status"])]

    def __str__(self) -> str:
        return f"{self.tenant.slug}:{self.step}={self.status}"


class Subscription(models.Model):
    """Billing state for one tenant.

    Paroll owns the billing clock: Paystack charges are driven from
    ``next_charge_at`` by a Celery beat task, because Paystack does not retry
    failed subscription charges on its own.
    """

    class Status(models.TextChoices):
        TRIALING = "trialing", "Trialing"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Past due"
        CANCELED = "canceled", "Canceled"
        EXPIRED = "expired", "Expired"

    tenant = models.OneToOneField(
        Tenant,
        on_delete=models.CASCADE,
        related_name="subscription",
    )
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.TRIALING,
        db_index=True,
    )
    seats = models.PositiveIntegerField(default=1)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    next_charge_at = models.DateTimeField(null=True, blank=True, db_index=True)

    paystack_customer_code = models.CharField(max_length=80, blank=True)
    paystack_authorization_code = models.TextField(blank=True)
    last_charge_reference = models.CharField(max_length=120, blank=True)
    last_charge_at = models.DateTimeField(null=True, blank=True)
    failed_charge_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.tenant.slug}:{self.status}"

    @property
    def in_trial(self) -> bool:
        return (
            self.status == self.Status.TRIALING
            and self.trial_ends_at is not None
            and self.trial_ends_at > timezone.now()
        )

    def set_authorization_code(self, code: str) -> None:
        self.paystack_authorization_code = encrypt(code)

    @property
    def authorization_code(self) -> str:
        return decrypt(self.paystack_authorization_code)
