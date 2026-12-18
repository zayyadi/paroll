from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.backups.dump import BackupError, dump_due_tenants, dump_tenant
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = "Encrypted logical backup for one tenant or every ready tenant."

    def add_arguments(self, parser):
        parser.add_argument("--slug", help="Back up only this tenant.")
        parser.add_argument("--keep-days", type=int, default=None)
        parser.add_argument("--out", help="Override the backup directory.")

    def handle(self, *args, **options):
        if options["slug"]:
            try:
                tenant = Tenant.objects.get(slug=options["slug"])
            except Tenant.DoesNotExist as exc:
                raise CommandError(f"No tenant {options['slug']!r}") from exc
            if tenant.state != TenantState.READY:
                raise CommandError(
                    f"{tenant.slug} is {tenant.state}; only ready tenants are backed up"
                )
            try:
                manifest = dump_tenant(
                    tenant,
                    keep_days=options["keep_days"],
                    out_dir=options["out"],
                )
            except BackupError as exc:
                raise CommandError(str(exc)) from exc
            self.stdout.write(
                self.style.SUCCESS(
                    f"{tenant.slug}: {manifest['cipher_bytes']} bytes -> "
                    f"{manifest['cipher_path']}"
                )
            )
            return

        summary = dump_due_tenants()
        self.stdout.write(f"backed up: {summary['ok']}")
        for failure in summary["failed"]:
            self.stderr.write(
                self.style.ERROR(f"{failure['slug']}: {failure['error']}")
            )
        if summary["failed"]:
            raise CommandError(f"{len(summary['failed'])} tenant backup(s) failed")
