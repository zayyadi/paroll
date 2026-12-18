from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.models import Tenant, TenantState
from control.provisioning.steps import provision_tenant


class Command(BaseCommand):
    help = "Provision one tenant (by slug) or every tenant waiting to be provisioned."

    def add_arguments(self, parser):
        parser.add_argument("slug", nargs="?", help="Tenant slug.")
        parser.add_argument(
            "--all-pending",
            action="store_true",
            help="Provision every validated/awaiting-payment/failed tenant.",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Include failed tenants when using --all-pending.",
        )

    def handle(self, *args, **options):
        tenants = []
        if options["slug"]:
            tenants = list(Tenant.objects.filter(slug=options["slug"]))
            if not tenants:
                raise CommandError(f"No tenant with slug {options['slug']!r}")
        elif options["all_pending"]:
            states = [TenantState.VALIDATED, TenantState.AWAITING_PAYMENT]
            if options["retry_failed"]:
                states.append(TenantState.FAILED)
            tenants = list(Tenant.objects.filter(state__in=states))
        else:
            raise CommandError("Pass a slug or --all-pending.")

        failures = 0
        for tenant in tenants:
            try:
                provision_tenant(tenant.pk, actor="manage.py")
            except Exception as exc:  # noqa: BLE001 - report every failure and continue
                failures += 1
                self.stderr.write(self.style.ERROR(f"{tenant.slug}: {exc}"))
                continue
            tenant.refresh_from_db()
            self.stdout.write(self.style.SUCCESS(f"{tenant.slug}: {tenant.state}"))

        if failures:
            raise CommandError(f"{failures} tenant(s) failed to provision")
