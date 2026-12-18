from __future__ import annotations

from django.contrib import admin, messages
from django.utils import timezone

from control.models import Plan, ProvisioningEvent, Subscription, Tenant, TenantState
from control.state import InvalidTransition, transition


class SubscriptionInline(admin.StackedInline):
    model = Subscription
    extra = 0
    readonly_fields = (
        "created_at",
        "updated_at",
        "last_charge_at",
        "last_charge_reference",
    )


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("slug", "company", "state", "plan", "owner_email", "created_at", "ready_at")
    list_filter = ("state", "plan")
    search_fields = ("slug", "company__name", "owner_email", "db_name")
    readonly_fields = (
        "slug",
        "company",
        "db_name",
        "db_user",
        "db_host",
        "db_port",
        "db_password_encrypted",
        "state",
        "app_version",
        "schema_version",
        "failure_reason",
        "provisioning_started_at",
        "ready_at",
        "suspended_at",
        "deleted_at",
        "created_at",
        "updated_at",
    )
    inlines = [SubscriptionInline]
    actions = ("retry_provisioning", "suspend_tenants", "force_ready", "drop_tenants")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    @admin.action(description="Retry provisioning")
    def retry_provisioning(self, request, queryset):
        from control.tasks import provision_tenant_task

        queued = 0
        for tenant in queryset:
            try:
                transition(tenant, TenantState.PROVISIONING, reason="operator retry", actor=request.user.email)
            except InvalidTransition:
                self.message_user(
                    request,
                    f"{tenant.slug} is {tenant.state}; cannot retry.",
                    level=messages.WARNING,
                )
                continue
            provision_tenant_task.delay(tenant.pk, actor=request.user.email)
            queued += 1
        self.message_user(request, f"Queued {queued} tenant(s).")

    @admin.action(description="Suspend (block access, keep data)")
    def suspend_tenants(self, request, queryset):
        for tenant in queryset:
            try:
                transition(tenant, TenantState.SUSPENDED, reason="operator suspend", actor=request.user.email)
            except InvalidTransition as exc:
                self.message_user(request, str(exc), level=messages.WARNING)

    @admin.action(description="Force ready (bypasses the state machine; logged)")
    def force_ready(self, request, queryset):
        for tenant in queryset:
            ProvisioningEvent.objects.create(
                tenant=tenant,
                step="operator:force_ready",
                status=ProvisioningEvent.Status.OK,
                message="operator bypassed the provisioning saga",
                actor=request.user.email,
            )
            Tenant.objects.filter(pk=tenant.pk).update(
                state=TenantState.READY,
                ready_at=tenant.ready_at or timezone.now(),
            )
        self.message_user(request, f"Forced {queryset.count()} tenant(s) ready.")

    @admin.action(description="Deprovision (drop database and role)")
    def drop_tenants(self, request, queryset):
        from control.tasks import deprovision_tenant_task

        for tenant in queryset:
            try:
                transition(tenant, TenantState.DELETING, reason="operator delete", actor=request.user.email)
            except InvalidTransition as exc:
                self.message_user(request, str(exc), level=messages.WARNING)
                continue
            deprovision_tenant_task.delay(tenant.pk, actor=request.user.email)
        self.message_user(request, "Queued deletion.")


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "monthly_price_ngn", "seats_included", "trial_days", "is_active")
    list_editable = ("monthly_price_ngn", "seats_included", "trial_days", "is_active")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("tenant", "plan", "status", "seats", "trial_ends_at", "next_charge_at")
    list_filter = ("status", "plan")
    search_fields = ("tenant__slug", "tenant__company__name")
    readonly_fields = ("paystack_authorization_code", "created_at", "updated_at")


@admin.register(ProvisioningEvent)
class ProvisioningEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "tenant", "step", "status", "duration_ms", "actor")
    list_filter = ("status", "step")
    search_fields = ("tenant__slug", "message")
    readonly_fields = ("tenant", "step", "status", "message", "duration_ms", "actor", "created_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
