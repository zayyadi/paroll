"""Low-level Postgres provisioning.

Every statement here runs on a raw autocommit psycopg connection to the
maintenance database. It must not go through the Django ORM: ``CREATE
DATABASE`` cannot run inside a transaction block, and ``ATOMIC_REQUESTS`` or a
stray ``transaction.atomic()`` would break it silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.conf import settings

IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class ProvisioningError(Exception):
    """A provisioning step failed in a way an operator must see."""


def validate_identifier(name: str) -> str:
    """Reject anything that is not a safe, lowercase Postgres identifier."""
    if not IDENTIFIER_RE.match(name or ""):
        raise ProvisioningError(f"Unsafe database identifier: {name!r}")
    return name


def quote_ident(name: str) -> str:
    """Quote an identifier for interpolation into DDL."""
    validate_identifier(name)
    return '"' + name.replace('"', '""') + '"'


@dataclass(frozen=True)
class AdminConfig:
    host: str
    port: int
    user: str
    password: str
    maintenance_db: str


def admin_config() -> AdminConfig:
    """Credentials for the provisioning role (CREATEDB + CREATEROLE)."""
    default_db = getattr(settings, "DATABASES", {}).get("default", {})
    return AdminConfig(
        host=getattr(settings, "TENANT_ADMIN_DB_HOST", None)
        or getattr(settings, "TENANT_DB_HOST", "127.0.0.1"),
        port=int(
            getattr(settings, "TENANT_ADMIN_DB_PORT", None)
            or getattr(settings, "TENANT_DB_PORT", 5432)
        ),
        user=getattr(settings, "TENANT_ADMIN_DB_USER", "")
        or default_db.get("USER", ""),
        password=getattr(settings, "TENANT_ADMIN_DB_PASSWORD", "")
        or default_db.get("PASSWORD", ""),
        maintenance_db=getattr(settings, "TENANT_ADMIN_DB_NAME", "postgres"),
    )


def connect(dbname: str, *, user: str | None = None, password: str | None = None):
    """Open an autocommit psycopg connection. Import psycopg lazily."""
    import psycopg

    cfg = admin_config()
    try:
        return psycopg.connect(
            host=cfg.host,
            port=cfg.port,
            dbname=dbname,
            user=user or cfg.user,
            password=password or cfg.password,
            connect_timeout=5,
            autocommit=True,
            application_name="paroll-provisioner",
        )
    except Exception as exc:  # pragma: no cover - depends on live server
        raise ProvisioningError(f"cannot connect to Postgres as provisioner: {exc}") from exc


def maintenance_connection():
    return connect(admin_config().maintenance_db)


# ---------------------------------------------------------------------------
# Introspection
# ---------------------------------------------------------------------------


def database_exists(name: str) -> bool:
    validate_identifier(name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        return cur.fetchone() is not None


def role_exists(name: str) -> bool:
    validate_identifier(name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
        return cur.fetchone() is not None


def allows_connections(db_name: str) -> bool:
    validate_identifier(db_name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT datallowconn FROM pg_database WHERE datname = %s", (db_name,))
        row = cur.fetchone()
        return bool(row and row[0])


def database_size_bytes(db_name: str) -> int:
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_database_size(%s)", (db_name,))
        return int(cur.fetchone()[0])


def list_tenant_databases(prefix: str = "t_") -> list[str]:
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT datname FROM pg_database WHERE starts_with(datname, %s) ORDER BY 1",
            (prefix,),
        )
        return [row[0] for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------


def create_role(name: str, password: str) -> None:
    """Create a login role with no privileges beyond its own database."""
    validate_identifier(name)
    from psycopg import sql

    statement = sql.SQL(
        "CREATE ROLE {role} LOGIN PASSWORD {password} "
        "NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
    ).format(role=sql.Identifier(name), password=sql.Literal(password))
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(statement)


def rotate_role_password(name: str, password: str) -> None:
    validate_identifier(name)
    from psycopg import sql

    statement = sql.SQL("ALTER ROLE {role} WITH PASSWORD {password}").format(
        role=sql.Identifier(name), password=sql.Literal(password)
    )
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(statement)


def drop_role(name: str) -> None:
    validate_identifier(name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(f"DROP ROLE IF EXISTS {quote_ident(name)}")


def terminate_connections(db_name: str) -> None:
    validate_identifier(db_name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )


def create_database(db_name: str, *, owner: str) -> None:
    """Create an empty database owned by ``owner`` (used for the template)."""
    validate_identifier(db_name)
    validate_identifier(owner)
    with maintenance_connection() as conn, conn.cursor() as cur:
        try:
            cur.execute(
                f"CREATE DATABASE {quote_ident(db_name)} OWNER {quote_ident(owner)}"
            )
        except Exception as exc:
            raise ProvisioningError(f"CREATE DATABASE {db_name} failed: {exc}") from exc


def create_database_from_template(
    db_name: str,
    *,
    owner: str,
    template: str | None = None,
) -> None:
    """Clone the pre-migrated template database.

    The clone is one to three seconds against a 100-300 MB template; running
    migrations per signup is twenty to ninety seconds and gets slower with
    every release.
    """
    validate_identifier(db_name)
    validate_identifier(owner)
    template = template or getattr(settings, "TENANT_TEMPLATE_NAME", "tenant_template")
    validate_identifier(template)

    strategy = getattr(settings, "TENANT_CLONE_STRATEGY", "") or ""
    strategy_sql = f" STRATEGY {strategy}" if strategy in {"FILE_COPY", "WAL_LOG"} else ""

    if database_exists(db_name):
        raise ProvisioningError(f"database {db_name} already exists")

    with maintenance_connection() as conn, conn.cursor() as cur:
        try:
            cur.execute(
                f"CREATE DATABASE {quote_ident(db_name)} OWNER {quote_ident(owner)} "
                f"TEMPLATE {quote_ident(template)}{strategy_sql}"
            )
        except Exception as exc:
            raise ProvisioningError(
                f"CREATE DATABASE {db_name} from {template} failed: {exc}"
            ) from exc


def drop_database(db_name: str) -> None:
    validate_identifier(db_name)
    terminate_connections(db_name)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {quote_ident(db_name)} WITH (FORCE)")


def apply_grants(db_name: str, role: str, *, owner: str) -> None:
    """Re-apply every privilege the template clone does not copy.

    ``CREATE DATABASE ... TEMPLATE`` copies the catalog but not database-level
    permissions or ``ALTER DATABASE ... SET`` values, so they are applied here.
    """
    validate_identifier(db_name)
    validate_identifier(role)
    validate_identifier(owner)

    statements = [
        f"REVOKE ALL ON DATABASE {quote_ident(db_name)} FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE {quote_ident(db_name)} TO {quote_ident(role)}",
        f"GRANT USAGE ON SCHEMA public TO {quote_ident(role)}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {quote_ident(role)}",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {quote_ident(role)}",
        f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {quote_ident(role)}",
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {quote_ident(owner)} IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {quote_ident(role)}"
        ),
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {quote_ident(owner)} IN SCHEMA public "
            f"GRANT USAGE, SELECT ON SEQUENCES TO {quote_ident(role)}"
        ),
        f"ALTER DATABASE {quote_ident(db_name)} SET timezone TO 'Africa/Lagos'",
        f"ALTER DATABASE {quote_ident(db_name)} SET statement_timeout TO '30s'",
        f"ALTER DATABASE {quote_ident(db_name)} SET idle_in_transaction_session_timeout TO '60s'",
        f"ALTER DATABASE {quote_ident(db_name)} SET lock_timeout TO '3s'",
    ]

    with connect(db_name) as conn, conn.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


def lock_template(template: str) -> None:
    """Make the template unconnectable so clones cannot be blocked by users."""
    validate_identifier(template)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE pg_database SET datallowconn = false WHERE datname = %s",
            (template,),
        )


def unlock_template(template: str) -> None:
    validate_identifier(template)
    with maintenance_connection() as conn, conn.cursor() as cur:
        cur.execute(
            f"UPDATE pg_database SET datallowconn = true WHERE datname = %s",
            (template,),
        )


def assert_role_cannot_reach(role: str, password: str, db_name: str) -> None:
    """Prove a tenant role cannot open another database.

    Raises :class:`ProvisioningError` if the connection succeeds, which would
    mean the isolation claim is false.
    """
    import psycopg

    cfg = admin_config()
    try:
        conn = psycopg.connect(
            host=cfg.host,
            port=cfg.port,
            dbname=db_name,
            user=role,
            password=password,
            connect_timeout=5,
            autocommit=True,
        )
    except psycopg.Error:
        return
    conn.close()
    raise ProvisioningError(
        f"isolation check failed: role {role} can connect to {db_name}"
    )
