from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from control.canary import scan


class Command(BaseCommand):
    help = (
        "Look for every canary row across every tenant database. A token in "
        "the wrong database means a restore or query crossed a boundary."
    )

    def handle(self, *args, **options):
        findings = scan()
        failures = [item for item in findings if not item["ok"]]
        for item in failures:
            self.stderr.write(
                self.style.ERROR(
                    f"{item['tenant']}: {item['code']}: {item['detail']}"
                )
            )
        if failures:
            raise CommandError(f"{len(failures)} canary finding(s)")
        self.stdout.write(self.style.SUCCESS("No cross-tenant canaries found."))
