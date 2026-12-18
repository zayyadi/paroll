from __future__ import annotations

import time

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from control.db import TENANT_ALIAS, configure_tenant_alias, close_tenant_connection
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = (
        "Apply migrations to every ready tenant database. Canary one tenant "
        "first, then batch; stop on the first failure by default."
    )

    def add_arguments(self, parser):
        parser.add_argument("--slug", help="Migrate only this tenant.")
        parser.add_argument("--batch-size", type=int, default=25)
        parser.add_argument("--no-canary", action="store_true")
        parser.add_argument(
            "--continue-on-error",
            action="store_true",
            help="Keep going after a tenant fails (default: stop immediately).",
        )
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        queryset = Tenant.objects.filter(state=TenantState.READY).order_by("created_at")
        if options["slug"]:
            queryset = queryset.filter(slug=options["slug"])
        tenants = list(queryset)
        if not tenants:
            self.stdout.write("No ready tenants.")
            return

        app_version = getattr(settings, "APP_VERSION", "") or "dev"
        ordered = tenants
        if not options["no_canary"] and not options["slug"]:
            ordered = [tenants[0]] + tenants[1:]

        failures = 0
        migrated = 0
        for index, tenant in enumerate(ordered):
            label = f"[{index + 1}/{len(ordered)}] {tenant.slug}"
            if options["dry_run"]:
                self.stdout.write(f"{label}: would migrate")
                continue
            started = time.monotonic()
            try:
                configure_tenant_alias(tenant)
                call_command(
                    "migrate",
                    database=TENANT_ALIAS,
                    interactive=False,
                    verbosity=0,
                )
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self.stderr.write(self.style.ERROR(f"{label}: {exc}"))
                if not options["continue_on_error"]:
                    self.stderr.write("Stopping at first failure; fix and re-run.")
                    break
                continue
            finally:
                close_tenant_connection()

            tenant.app_version = app_version
            tenant.schema_version = app_version
            tenant.save(update_fields=["app_version", "schema_version", "updated_at"])
            migrated += 1
            elapsed = time.monotonic() - started
            self.stdout.write(f"{label}: ok in {elapsed:.1f}s")

            if (
                index + 1 == 1
                and len(ordered) > 1
                and not options["no_canary"]
                and not options["continue_on_error"]
            ):
                self.stdout.write("Canary tenant migrated; continuing with the fleet.")
            if (index + 1) % options["batch_size"] == 0:
                self.stdout.write(f"-- checkpoint: {migrated} migrated, {failures} failed")

        self.stdout.write(
            self.style.SUCCESS(
                f"Fleet migration finished at {timezone.now():%Y-%m-%d %H:%M}: "
                f"{migrated} migrated, {failures} failed"
            )
        )
