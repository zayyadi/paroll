from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from control.audit import audit_tenants
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = (
        "Check every tenant database for cross-tenant rows, platform tables, "
        "a wrong company, and (with --isolation) role reach. Exits non-zero "
        "on any critical finding."
    )

    def add_arguments(self, parser):
        parser.add_argument("--slug", action="append", default=[])
        parser.add_argument(
            "--all",
            action="store_true",
            help="Include tenants that are not ready.",
        )
        parser.add_argument("--isolation", action="store_true")
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        slugs = options["slug"] or None
        if not options["all"] and not slugs:
            # Only ready databases are expected to be auditable.
            slugs = list(
                Tenant.objects.filter(state=TenantState.READY).values_list(
                    "slug", flat=True
                )
            )
            if not slugs:
                self.stdout.write("No ready tenants.")
                return

        reports = audit_tenants(slugs=slugs, check_isolation=options["isolation"])
        if options["json"]:
            self.stdout.write(json.dumps([report.as_dict() for report in reports], indent=2))
        else:
            for report in reports:
                status = self.style.SUCCESS("ok") if report.ok else self.style.ERROR("FAIL")
                self.stdout.write(
                    f"{report.slug:24} {status:6} "
                    f"{report.tables:4} tables {report.rows:8} rows "
                    f"{report.size_bytes / (1024 * 1024):8.1f} MB "
                    f"{report.migrations:4} migrations"
                )
                for finding in report.findings:
                    colour = self.style.ERROR if finding.severity == "critical" else self.style.WARNING
                    self.stdout.write(colour(f"    {finding.severity}: {finding.code}: {finding.detail}"))

        critical = [report for report in reports if not report.ok]
        if critical:
            raise CommandError(
                f"{len(critical)} tenant(s) have critical isolation findings"
            )
