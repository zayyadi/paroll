from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.backups.restore import RestoreError, restore_tenant
from control.models import Tenant


class Command(BaseCommand):
    help = (
        "Restore a tenant from an encrypted backup. Overwrites the live "
        "database and therefore requires --confirm."
    )

    def add_arguments(self, parser):
        parser.add_argument("--slug", required=True)
        parser.add_argument("--backup", help="Manifest path; defaults to the latest.")
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Required: acknowledges that the live tenant database will be replaced.",
        )

    def handle(self, *args, **options):
        try:
            tenant = Tenant.objects.get(slug=options["slug"])
        except Tenant.DoesNotExist as exc:
            raise CommandError(f"No tenant {options['slug']!r}") from exc
        try:
            result = restore_tenant(
                tenant,
                manifest_path=options["backup"],
                confirm=options["confirm"],
            )
        except RestoreError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"{tenant.slug} restored: {result}"))
