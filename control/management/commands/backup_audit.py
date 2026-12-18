from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand

from control.backups import files
from control.backups.manifest import ManifestError, verify_cipher_file
from control.models import Tenant, TenantState


class Command(BaseCommand):
    help = "Verify backup manifests, hashes and freshness for every ready tenant."

    def add_arguments(self, parser):
        parser.add_argument("--max-age-hours", type=int, default=48)
        parser.add_argument("--slug")

    def handle(self, *args, **options):
        tenants = Tenant.objects.filter(state=TenantState.READY).order_by("slug")
        if options["slug"]:
            tenants = tenants.filter(slug=options["slug"])

        problems = 0
        for tenant in tenants:
            manifests = files.list_manifests(tenant.slug)
            if not manifests:
                problems += 1
                self.stderr.write(
                    self.style.ERROR(f"{tenant.slug}: no backups in {files.backup_root()}")
                )
                continue
            latest = manifests[0]
            try:
                payload, _ = verify_cipher_file(
                    str(latest), expected_tenant=tenant.slug
                )
            except ManifestError as exc:
                problems += 1
                self.stderr.write(self.style.ERROR(f"{tenant.slug}: {exc}"))
                continue
            age = files.backup_age_hours(latest)
            status = self.style.SUCCESS("ok")
            if age > options["max_age_hours"]:
                status = self.style.ERROR("stale")
                problems += 1
            self.stdout.write(
                f"{tenant.slug:24} {status:8} {age:6.1f}h  "
                f"{payload['cipher_bytes'] / 1024:9.1f} KB  {latest.name}"
            )

        if problems:
            self.stderr.write(self.style.ERROR(f"{problems} backup problem(s)"))
