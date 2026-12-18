from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.provisioning import database
from control.provisioning.template import build_template


class Command(BaseCommand):
    help = (
        "Build (or rebuild) the pre-migrated tenant_template database that "
        "new signups are cloned from. Run this in the deploy pipeline, never "
        "per signup."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Drop and rebuild an existing template. Live tenant databases are unaffected.",
        )
        parser.add_argument(
            "--if-missing",
            action="store_true",
            help="Build only when the template does not exist (used by container bootstrap).",
        )

    def handle(self, *args, **options):
        from control.provisioning import database as db
        from control.provisioning.template import template_name

        if options["if_missing"] and db.database_exists(template_name()):
            self.stdout.write(f"{template_name()} already exists; skipping build")
            return
        try:
            message = build_template(force=options["force"], verbosity=options["verbosity"])
        except database.ProvisioningError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(message))
