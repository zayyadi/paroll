from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.backups.restore import RestoreError, drill_tenant
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = (
        "Restore a backup into a throwaway database, verify it, and drop it. "
        "This is the safe way to prove backups work."
    )

    def add_arguments(self, parser):
        parser.add_argument("--slug", help="Drill one tenant.")
        parser.add_argument("--limit", type=int, default=0, help="Drill at most N tenants.")
        parser.add_argument("--backup", help="Manifest path (single tenant only).")

    def handle(self, *args, **options):
        if options["slug"]:
            tenants = list(Tenant.objects.filter(slug=options["slug"]))
            if not tenants:
                raise CommandError(f"No tenant {options['slug']!r}")
        else:
            queryset = Tenant.objects.filter(state=TenantState.READY).order_by("slug")
            if options["limit"]:
                queryset = queryset[: options["limit"]]
            tenants = list(queryset)

        if not tenants:
            raise CommandError("No ready tenants to drill.")

        failures = 0
        for tenant in tenants:
            try:
                result = drill_tenant(tenant, manifest_path=options["backup"])
            except RestoreError as exc:
                failures += 1
                self.stderr.write(self.style.ERROR(f"{tenant.slug}: {exc}"))
                continue
            self.stdout.write(
                self.style.SUCCESS(
                    f"{tenant.slug}: restored {result['companies']} company, "
                    f"{result['migrations']} migrations, dropped {result['target']}"
                )
            )

        if failures:
            raise CommandError(f"{failures} drill(s) failed")
