from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.canary import plant
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = "Plant the per-tenant isolation canary in every ready database."

    def add_arguments(self, parser):
        parser.add_argument("--slug", action="append", default=[])

    def handle(self, *args, **options):
        tenants = Tenant.objects.filter(state=TenantState.READY).order_by("slug")
        if options["slug"]:
            tenants = tenants.filter(slug__in=options["slug"])
        count = 0
        for tenant in tenants:
            name = plant(tenant)
            count += 1
            self.stdout.write(f"{tenant.slug}: {name}")
        if not count:
            raise CommandError("No ready tenants to plant.")
        self.stdout.write(self.style.SUCCESS(f"Planted {count} canary row(s)."))
