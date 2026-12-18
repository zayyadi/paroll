from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from control.provisioning import database


class Command(BaseCommand):
    help = (
        "Close the PUBLIC CONNECT hole on the platform database so a tenant "
        "role cannot even open a session there. Idempotent; safe to re-run."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--database",
            default=None,
            help="Platform database name (defaults to settings.DB_NAME).",
        )
        parser.add_argument(
            "--role",
            action="append",
            default=[],
            help="Application role that must keep CONNECT. Repeatable.",
        )

    def handle(self, *args, **options):
        db_name = options["database"] or getattr(settings, "DB_NAME", None)
        if not db_name:
            db_name = settings.DATABASES["default"]["NAME"]
        if not db_name:
            raise CommandError("Could not determine the platform database name.")
        database.validate_identifier(db_name)

        with database.maintenance_connection() as conn, conn.cursor() as cur:
            cur.execute(f"REVOKE CONNECT ON DATABASE {database.quote_ident(db_name)} FROM PUBLIC")
            owner = settings.DATABASES["default"].get("USER")
            if owner:
                cur.execute(
                    f"GRANT CONNECT ON DATABASE {database.quote_ident(db_name)} "
                    f"TO {database.quote_ident(owner)}"
                )
            for role in options["role"]:
                cur.execute(
                    f"GRANT CONNECT ON DATABASE {database.quote_ident(db_name)} "
                    f"TO {database.quote_ident(role)}"
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"PUBLIC CONNECT revoked on {db_name}. Owners and --role grants kept."
            )
        )
