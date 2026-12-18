from __future__ import annotations

from django.core.management.base import BaseCommand

from control.models import Tenant
from control.provisioning import database


class Command(BaseCommand):
    help = "Print the tenant inventory and check that every database/role is present."

    def add_arguments(self, parser):
        parser.add_argument("--prefix", default="t_")

    def handle(self, *args, **options):
        tenants = list(Tenant.objects.select_related("company", "plan").order_by("created_at"))
        if not tenants:
            self.stdout.write("No tenants registered.")
            return

        header = f"{'slug':24} {'state':13} {'db':22} {'db?':5} {'role?':6} {'size':>10}"
        self.stdout.write(header)
        self.stdout.write("-" * len(header))

        problems = 0
        for tenant in tenants:
            try:
                db_ok = database.database_exists(tenant.db_name)
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(self.style.ERROR(f"{tenant.slug}: {exc}"))
                problems += 1
                continue
            role_ok = database.role_exists(tenant.db_user)
            size = ""
            if db_ok:
                mb = database.database_size_bytes(tenant.db_name) / (1024 * 1024)
                size = f"{mb:,.1f} MB"
            if not db_ok and tenant.state not in {"requested", "validated", "deleted"}:
                problems += 1
            if not role_ok and tenant.state not in {"requested", "validated", "deleted"}:
                problems += 1
            self.stdout.write(
                f"{tenant.slug:24} {tenant.state:13} {tenant.db_name:22} "
                f"{'yes' if db_ok else 'NO':5} {'yes' if role_ok else 'NO':6} {size:>10}"
            )

        if problems:
            self.stderr.write(self.style.ERROR(f"{problems} problem(s) found."))
        else:
            self.stdout.write(self.style.SUCCESS("All tenant resources present."))
