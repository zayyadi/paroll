"""Isolation audit for tenant databases.

The provisioning saga proves a tenant database is born correct. This module
proves it *stays* correct: one company, no foreign company ids, no platform
tables, and (optionally) a role that cannot reach the platform database.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.conf import settings

from control.models import Tenant
from control.provisioning import database


@dataclass
class Finding:
    severity: str  # critical | warning
    code: str
    detail: str


@dataclass
class TenantAudit:
    slug: str
    database: str
    findings: list[Finding] = field(default_factory=list)
    tables: int = 0
    rows: int = 0
    size_bytes: int = 0
    migrations: int = 0

    @property
    def ok(self) -> bool:
        return not any(item.severity == "critical" for item in self.findings)

    @property
    def critical(self) -> list[Finding]:
        return [item for item in self.findings if item.severity == "critical"]

    def as_dict(self) -> dict:
        return {
            "slug": self.slug,
            "database": self.database,
            "ok": self.ok,
            "tables": self.tables,
            "rows": self.rows,
            "size_bytes": self.size_bytes,
            "migrations": self.migrations,
            "findings": [item.__dict__ for item in self.findings],
        }


def audit_tenant(tenant: Tenant, *, check_isolation: bool = False) -> TenantAudit:
    import psycopg
    from psycopg import sql

    cfg = database.admin_config()
    audit = TenantAudit(slug=tenant.slug, database=tenant.db_name)

    with psycopg.connect(
        host=tenant.db_host or cfg.host,
        port=tenant.db_port or cfg.port,
        dbname=tenant.db_name,
        user=tenant.db_user,
        password=tenant.database_password,
        connect_timeout=10,
        autocommit=True,
    ) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        if cur.fetchone()[0] != tenant.db_name:
            audit.findings.append(
                Finding("critical", "wrong_database", "connected to the wrong database")
            )

        cur.execute("SELECT count(*), min(name) FROM company_company")
        count, name = cur.fetchone()
        if count != 1:
            audit.findings.append(
                Finding("critical", "company_count", f"{count} companies (expected 1)")
            )
        elif name != tenant.company.name:
            audit.findings.append(
                Finding(
                    "critical",
                    "company_name",
                    f"company is {name!r}, platform says {tenant.company.name!r}",
                )
            )

        cur.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name LIKE 'control\\_%'"
        )
        platform_tables = [row[0] for row in cur.fetchall()]
        if platform_tables:
            audit.findings.append(
                Finding(
                    "critical",
                    "platform_tables",
                    f"platform tables present: {', '.join(platform_tables[:5])}",
                )
            )

        cur.execute("SELECT count(*) FROM django_migrations")
        audit.migrations = cur.fetchone()[0]
        if not audit.migrations:
            audit.findings.append(
                Finding("critical", "no_migrations", "django_migrations is empty")
            )

        cur.execute(
            "SELECT table_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'company_id' "
            "ORDER BY table_name"
        )
        tables = [row[0] for row in cur.fetchall()]
        audit.tables = len(tables)

        for table in tables:
            identifier = sql.Identifier(table)
            cur.execute(
                sql.SQL(
                    "SELECT count(*), count(*) FILTER (WHERE company_id IS NULL), "
                    "count(*) FILTER (WHERE company_id <> %s) FROM {}"
                ).format(identifier),
                (tenant.company_id,),
            )
            total, nulls, foreign = cur.fetchone()
            audit.rows += total
            if foreign:
                audit.findings.append(
                    Finding(
                        "critical",
                        "foreign_rows",
                        f"{table}: {foreign} row(s) for another company",
                    )
                )
            if nulls:
                audit.findings.append(
                    Finding(
                        "warning",
                        "null_company",
                        f"{table}: {nulls} row(s) with no company_id",
                    )
                )

    audit.size_bytes = database.database_size_bytes(tenant.db_name)

    if check_isolation:
        try:
            database.assert_role_cannot_reach(
                tenant.db_user,
                tenant.database_password,
                settings.DATABASES["default"]["NAME"],
            )
        except database.ProvisioningError as exc:
            audit.findings.append(Finding("critical", "role_reach", str(exc)))

    return audit


def audit_tenants(*, slugs: list[str] | None = None, check_isolation: bool = False):
    queryset = Tenant.objects.select_related("company").order_by("slug")
    if slugs:
        queryset = queryset.filter(slug__in=slugs)
    return [
        audit_tenant(tenant, check_isolation=check_isolation)
        for tenant in queryset
    ]
