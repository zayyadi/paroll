# Payroll SaaS Platform (Django)

Multi-tenant payroll and employee management SaaS built with Django, Celery, Channels, PostgreSQL, and Redis.

## SaaS Model

- Tenancy model: shared database, shared schema, row-level tenant isolation by `company`.
- Workspace identity: `Company` + `CompanyMembership` (`owner`, `admin`, `member`).
- Active tenant resolution: user `active_company`, request-level `tenant_company`, and tenant context processor.
- Tenant guard: `company.middleware.ActiveCompanyMiddleware` blocks authenticated non-superusers with no active company when SaaS enforcement is enabled.

## Self-serve onboarding (one database per client)

New workspaces can be created at `/start/` and receive their own Postgres
database and login role, cloned from a pre-migrated `tenant_template`.
Requests on `<slug>.<TENANT_BASE_DOMAIN>` bind that tenant through
`control.middleware.TenantHostMiddleware`; an `execute_wrapper` raises if a
query runs unbound or against the wrong database.

The control plane (`control/`) owns `Tenant`, `Plan`, `Subscription` and an
append-only `ProvisioningEvent` log. The legacy shared-schema behaviour is
kept behind `TENANCY_MODE=shared`; set `TENANCY_MODE=isolated` to route tenant
hosts to their databases.

```bash
# Build/refresh the template (run after migrations, every deploy)
python manage.py build_tenant_template --force

# Close the PUBLIC CONNECT hole on the platform database (once, then re-run
# after any restore that recreates the database)
python manage.py harden_platform_db

# Provision a workspace by slug, or every pending one
python manage.py provision_tenant acme
python manage.py provision_tenant --all-pending

# Upgrade every ready tenant (canary first, stops on failure)
python manage.py migrate_fleet

# Inventory: missing databases/roles and sizes
python manage.py tenant_health

# Generate the pg_hba block that pins each role to its database
python manage.py render_pg_hba

# Close PUBLIC CONNECT on the platform database
python manage.py harden_platform_db

# Encrypted per-tenant backups, verification and safe restore drills
python manage.py backup_tenants
python manage.py backup_audit --max-age-hours 24
python manage.py restore_drill --slug acme
python manage.py restore_tenant --slug acme --confirm

# Isolation audit: one company, no foreign rows, no platform tables, no role reach
python manage.py audit_tenants --isolation
```

See `docs/adr/0001-database-per-tenant.md` for the decision and
`docs/tenancy/README.md` for the full manual, including
[quickstart](docs/tenancy/quickstart.md),
[backups](docs/tenancy/backups.md), [security](docs/tenancy/security.md) and
[testing](docs/tenancy/testing.md). PgBouncer and the provisioning worker are
in `docker-compose.tenancy.yml`.

Run the whole tenancy suite (starts a disposable PostgreSQL cluster):

```bash
scripts/tenancy-smoke.sh
```


## Core Modules

- `payroll/`: employee lifecycle, HR workflows, hiring, payroll runs, leave, IOU, payslips, reports.
- `accounting/`: journals, periods, fiscal year workflows, audit, disciplinary workflows, reporting.
- `inventory/`: items, warehouses, suppliers, purchase orders, stock movements, and approval workflows.
- `company/`: tenant/company model, membership, tenant utilities and SaaS management command.
- `users/`: auth, registration, OTP, company switch flow.
- `api/`: DRF endpoints scoped to active tenant.
- `integrations/`: external integration configuration and sync services.
- `marketing/`: public marketing pages.

See [docs/repo_organization.md](docs/repo_organization.md) for a fuller project map and cleanup rules.

## Run with containers (Podman or Docker)

The full stack — PostgreSQL 16, Redis, web, Celery worker and beat — runs from
`docker-compose.dev.yml`. One script bootstraps migrations, the tenant template
and the platform hardening before the web process starts.

```bash
scripts/container-up.sh up       # build, start, wait for /health/
scripts/container-up.sh logs web
scripts/container-up.sh ps
scripts/container-up.sh down
scripts/container-up.sh reset    # also deletes the database volume
```

- Homepage: <http://127.0.0.1:8085/>
- Signup: <http://127.0.0.1:8085/start/>
- Tenant host: `http://<slug>.localhost:8085/users/login`

The development database password defaults to `paroll_dev_password` and can be
overridden with `CONTAINER_DB_PASSWORD`; set `CONTAINER_BACKUP_KEY` to a real
64-hex key before relying on backups. Email is printed to the web container's
logs (`EMAIL_BACKEND=console`). `scripts/container-up.sh up` is idempotent:
re-running it recreates changed services without touching the Postgres volume.

`podman-compose` is used automatically when Docker Compose is not installed.
Run `scripts/container-up.sh exec web python manage.py <command>` to use any
management command inside the running stack.

The bootstrap builds `tenant_template` only when it is missing. After adding
migrations, rebuild it explicitly:

```bash
scripts/container-up.sh exec web python manage.py build_tenant_template --force
```

## Quick Start (Local)

1. Create and activate venv.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Configure env:
   ```bash
   cp .env.example .env
   ```
4. Run migrations:
   ```bash
   python manage.py migrate
   ```
5. Create superuser:
   ```bash
   python manage.py createsuperuser
   ```
6. Start app:
   ```bash
   python manage.py runserver
   ```

## WebSocket Server (ASGI)

WebSocket endpoints are served by Daphne (ASGI). If the main app runs on `:8000`,
start Daphne on `:8001` so `/ws/*` can connect.

```bash
./scripts/dev-asgi.sh
```

Or run directly:

```bash
venv/bin/python -m daphne -b 0.0.0.0 -p 8001 core.asgi:application
```

## Background Jobs

Start the local Celery worker for payslip emails and notifications:

```bash
venv/bin/celery -A core worker -l INFO -Q notifications_critical,notifications_high,notifications_normal,notifications_low --concurrency=4
```

Check worker health:

```bash
venv/bin/celery -A core report
venv/bin/celery -A core inspect ping
```

Payslip email jobs can be monitored and resent from Django admin under
**Payslip email jobs**. See [docs/payslip_email_jobs.md](docs/payslip_email_jobs.md)
for the full operations runbook, including Redis queue checks and the synchronous
fallback command.

## Tenant Onboarding

Create a new tenant workspace and owner user:

```bash
python manage.py create_tenant "Acme Inc" owner@acme.com --owner-password "ChangeMe123!"
```

If the user already exists:

```bash
python manage.py create_tenant "Acme Inc" owner@acme.com --existing-user
```

## SaaS Settings

Use the SaaS settings overlay in deployment:

```bash
DJANGO_SETTINGS_MODULE=core.settings_saas
```

Important env vars:

- `MULTI_COMPANY_MEMBERSHIP_ENABLED`
- `SAAS_ENFORCE_ACTIVE_COMPANY`
- `ALLOWED_HOSTS`
- `CSRF_TRUSTED_ORIGINS`
- `SECURE_SSL_REDIRECT`
- `SESSION_COOKIE_SECURE`
- `CSRF_COOKIE_SECURE`

See `.env.example` for defaults.

## Podman Compose

`docker-compose.yml` includes:

- `web` (gunicorn)
- `db` (PostgreSQL)
- `redis`
- `celery-worker`
- `celery-beat`
- `daphne` (ASGI)

Run:

```bash
podman-compose up --build
```

## CI/CD and Deployment

Professional CI/CD is documented in:

- [docs/ci_cd_pipeline.md](docs/ci_cd_pipeline.md)
- [docs/deployment_runbook.md](docs/deployment_runbook.md)

The pipeline uses GitHub Actions for pull request checks, Docker image builds,
GitHub Container Registry publishing, and protected VPS deployments.

## Tenant Isolation Notes

- Payroll/API read paths are scoped to the active company.
- Leave policies and public holidays are tenant-scoped (`company` FK).
- Company-switch endpoint updates `active_company` for multi-company users.

## Tests

Run:

```bash
python manage.py test company
```

Add broader regression tests before production release:

```bash
python manage.py test
```
