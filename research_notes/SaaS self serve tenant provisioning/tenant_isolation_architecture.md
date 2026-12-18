# Tenant Isolation Architecture: Database-per-Tenant Django SaaS on One VPS

Scope: Paroll (Django 5.1, PG16, Redis 7, Celery, Channels/Daphne, single VPS + docker-compose, shared-schema today, 100–500 tenant DBs eventually). Notes are written for the implementer, not for a slide deck.

---

## 1. Silo vs schema vs shared schema in 2026: what the actual operators do

### Takeaway
Nobody with 100k+ tenants runs one Postgres database per *customer*. The real pattern is **two-level isolation**: a small global "control" database holding identity/billing/provisioning, plus tenant data separated either by region/instance (Sentry), by pod (Shopify), by shard key (Notion), or by per-account database inside a shared cluster (37signals-class apps). For 100–500 tenants on one VPS, per-tenant *database* (not per-tenant *cluster*) is the correct granularity: you get silo blast-radius and per-tenant restore while paying one postmaster's memory.

### Cited Findings

**Sentry (closest architectural match to what Paroll needs)**
- Sentry's SaaS is built from the same source as self-hosted, split into **silo modes**: `Control Silo` (globally shared data), `Region Silo` (all org data for a region), and `Monolith` (both visible; "should a siloed resource be used in the wrong silo context an error is raised"). Configured by `SENTRY_SILO_MODE` env var + `SENTRY_LOCAL_CELL` — [Sentry architecture overview](https://develop.sentry.dev/application-architecture/overview/)
- Design goals explicitly include "Create a solution that allowed for many isolated regions… Regions can contain as few as one tenant or hundreds of thousands" and "support ~1000 regions" as a stress test; also "SaaS Customers will continue to login and signup at `sentry.io`. They will not need to log into each organization individually" — [Sentry architecture overview](https://develop.sentry.dev/application-architecture/overview/)
- Sentry has a Django DB router with two documented configurations: "Monolith – all tables reside in the same database" and "Siloed – tables for control and region are separated" — [sentry/src/sentry/db/router.py](https://github.com/getsentry/sentry/blob/master/src/sentry/db/router.py)
- Sentry needed a dedicated project to split one Postgres primary along silo boundaries with minimal downtime — [Splitting production databases with minimal downtime](https://blog.sentry.io/splitting-production-databases-with-minimal-downtime)

**37signals / Basecamp / HEY / Fizzy (the cautionary tale, and the best primary source on conversion cost)**
- Basecamp and HEY are **commingled** single databases: "we have large machines running the database. That database is replicated across multiple machines for redundancy and it takes a lot of operational money and effort to keep that running" — [Rails Multi-Tenancy, 37signals dev blog](https://dev.37signals.com/rails-multi-tenancy/)
- Fizzy (2025) was built with **one SQLite database file per customer**; the multi-tenancy work took "about six months"; it was **reverted to MySQL two days before launch** because replication/failover for per-tenant files wasn't finished — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/), [Behind the Fizzy Infrastructure](https://dev.37signals.com/fizzy-infrastructure/)
- Their list of things that must be tenant-aware beyond the ORM: **fragment cache** ("account A, record one and account B, record one by default will both try to write to the same cache record"), **Active Storage blob keys** (need `tenant/` prefix so you can export or delete a customer's files), **Action Cable** ("that connection also has to be tenanted… make sure Action Cable is wired up correctly"), and **`Solid Queue` job state**, which they tenanted by *region* while customer data was tenanted by *account* — two tenant dimensions in one app — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- The Fizzy reversion produced concrete cross-tenant bugs when moving back to a shared DB: code that implicitly assumed "the connected database only contains one customer" (`SELECT * FROM users WHERE name = …` with no `account_id`) — "there were a bunch of places where we were relying on this implicit assumption" — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- Fizzy's identity layer could **not** live in tenant DBs: "the information about you and how you log in can't be just in each of your tenants. It's a layer above that… across all of those." A per-person profile picture (vs per-account) became painful for the same reason — [Behind the Fizzy Infrastructure](https://dev.37signals.com/fizzy-infrastructure/)

**Shopify (pod model = pooled inside a pod, siloed across pods)**
- "A pod consists of a set of shops that live on a fully isolated set of datastores"; each pod runs Shopify independently with its own database shard — [A Pods Architecture To Allow Shopify To Scale](https://shopify.engineering/a-pods-architecture-to-allow-shopify-to-scale)
- Inside a pod, isolation is by query predicate, not by connection: "you can only query data belonging to that shop, because every query is appended with the shop ID" — [Shopify's Pods Architecture (talk notes)](https://sirupsen.com/goto-copenhagen.md)
- Moving shops between shards is a first-class, tooled operation at terabyte scale and zero downtime — [Shard Balancing: Moving Shops Confidently with Zero-Downtime](https://shopify.engineering/mysql-database-shard-balancing-terabyte-scale)

**Notion (pure pool/shard, and they paid for it)**
- 480 logical shards distributed over **32 physical Postgres instances**, sharded by `workspace_id`, starting 2021 — [Herding elephants: lessons learned from sharding Postgres at Notion](https://notion.com/blog/sharding-postgres-at-notion)
- Re-sharded to **96 machines** (3×) with zero downtime after capacity planning — [The Great Re-shard](https://notion.com/blog/the-great-re-shard)

**AWS SaaS Lens (the vocabulary to use in the decision doc)**
- Three canonical models: **silo** (dedicated resources per tenant), **pool** (shared resources, tenant-scoped rows), **bridge** (mix per tier/layer; e.g. shared app tier, siloed storage) — [Silo, Pool, and Bridge Models](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/silo-pool-and-bridge-models.html), [The bridge model](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/bridge-model.html)

**Neon (vendor of database-per-tenant — including its stated limits)**
- Sells "database per tenant" with API-driven provisioning, "true instance-level isolation", per-tenant restore — [Database per Tenant](https://neon.com/use-cases/database-per-tenant)
- Their own FAQ concedes branch limits make branch-per-tenant a poor fit at scale: "Branch limits (10 per project on the Free and Launch plans, 25 on the Scale plan) also make branches a poor fit for large…" tenant counts; project limits are ~1,000 on Scale — [Neon FAQ](https://neon.com/faqs/postgres-services-saas-tenant-database-provisioning)

### Inferences

- **Model choice for Paroll: bridge model.** Global `paroll_platform` DB (identity, billing, provisioning, statutory rate versions, platform audit) + one `t_<slug>` database per company inside the *same* Postgres 16 cluster. This is AWS "silo at the data layer, pool at the compute layer" — exactly what a single VPS can do, and what Sentry does with control/region silos at a coarser granularity.
- **Blast radius, concretely**: with db-per-tenant, a bad `UPDATE employees` hits one company; a bad migration can be rolled back by restoring one `pg_dump`; offboarding is `DROP DATABASE` (fastest possible NDPA "erasure on request" evidence). With schema-per-tenant, one `ALTER TABLE` across 500 schemas in one transaction can lock the whole cluster; a bad `pg_dumpall` restore is all-or-nothing.
- **Cost**: 500 *databases* on one PG cluster ≈ 500 sets of catalogs (~a few MB each idle) and one postmaster; 500 *schemas* in one database ≈ one catalog with 500× the relations, and autovacuum has to churn through all of them; 500 *clusters* is not possible on one VPS. Per-tenant database is the only silo that fits the hardware.
- **Whatever isolation model you choose, the identity/billing layer must be global** (Sentry: users in Control Silo; 37signals: "a layer above" the tenants). Design that split first — it drives every other decision.
- Do **not** copy Fizzy's outcome blindly: they abandoned per-tenant DBs because of *multi-region replication and failover*, not because per-tenant databases were wrong for a single-region single-VPS product. Paroll has no replication requirement, so their failure mode doesn't transfer. But their conversion cost (~6 months, long tail of bugs) is a realistic estimate for Paroll's 3-month-ish project.

### Gaps
- No public benchmark found for "500 Postgres databases in one cluster" memory/autovacuum behavior; the numbers below are extrapolated from per-connection costs and catalog sizes, not measured.
- GitHub's sharding is widely described as MySQL clusters partitioned by a key ("spokes"/Vitess-era work) but I did not verify a primary source this session, so I omit specific claims about GitHub.
- 37signals' Basecamp tenancy detail (whether accounts share one schema) is only described as "commingled"; no schema-level documentation found.

---

## 2. Serving N databases from one Django process: routing, provisioning, and the failure modes

### Takeaway
Hand-roll it. One static alias for `platform`, plus one dynamically-registered alias per tenant created **on first touch** (not at boot), with a router that **raises when tenant context is missing** instead of silently falling back to `default`. `CONN_MAX_AGE=0` on tenant aliases; let PgBouncer in **transaction** mode own the real connections. Provision new tenants by `CREATE DATABASE … TEMPLATE template_tenant` so a new tenant is born already migrated.

### Cited Findings
- Django's multi-DB contract: `DATABASES` maps aliases → settings dicts; a database not in `DATABASES` raises `ConnectionDoesNotExist`; `migrate` operates on **one** database at a time via `--database`; routers implement `db_for_read`, `db_for_write`, `allow_relation`, `allow_migrate` — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- **Cross-database foreign keys are unsupported**: "Django doesn't currently provide any support for foreign key or many-to-many relationships spanning multiple databases… This is because of referential integrity" — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- Contrib app coupling constraints: `auth` (`User`, `Group`, `Permission`) must live in the same database as `contenttypes`, and `admin` depends on `auth` — so **admin can only run against one database** — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- Django 5.1 added native psycopg pooling via `OPTIONS["pool"]` (requires `psycopg[pool]`), but it **cannot be combined with persistent connections**: "Pooling doesn't support persistent connections" — [Django 5.1 release notes](https://docs.djangoproject.com/en/5.1/releases/5.1/), [SO: Pooling doesn't support persistent connections](https://stackoverflow.com/questions/78879329/django-improperlyconfigured-pooling-doesnt-support-persistent-connections)
- Django's pool is **one pool per database alias per process** — with 500 aliases × `min_size: 2` you get 1,000 idle server connections from one gunicorn worker set. This is the single biggest trap of "just add every tenant to `DATABASES`" — [Django deployment: use Django's built-in PostgreSQL connection pool](https://django-deployment.com/optimize/django-postgres-connection-pooling-psycopg)
- PgBouncer treats an unknown database name as a pool when a `*` fallback entry exists: "`*` acts as a fallback database… taking advantage of the default for `dbname` being the client-side database name"; auto-created entries are reaped after `autodb_idle_timeout` (default 3600 s) — [PgBouncer configuration](https://www.pgbouncer.org/config.html)
- `pool_mode = transaction` means `server_reset_query` is **not** run: "clients must not use any session-based features, since each transaction ends up in a different connection and thus gets a different session state" — [PgBouncer configuration](https://www.pgbouncer.org/config.html)
- That is precisely why `django-tenants` (schema-per-tenant, relies on `SET search_path`) breaks under transaction pooling: "PG Bouncer pool_mode with a setting of SESSION works fine, but it doesn't allow me to scale… TRANSACTION does not work as the tenant schema seems to get lost when running saves across multiple models" (open since Dec 2024, still unfixed as of Jul 2026) — [django-tenants issue #1112](https://github.com/django-tenants/django-tenants/issues/1112)
- `django-pgschemas` (the maintained fork lineage of `django-tenant-schemas`) states the schema model itself doesn't scale: "for a large number of tenants (thousands) the schema approach might not be feasible" — [django-pgschemas docs](https://django-pgschemas.readthedocs.io/en/stable/overview/)

### Inferences

**Routing design (recommended)**

```python
# settings/base.py
DATABASES = {
    "default": {},                      # intentionally empty: forces explicit routing
    "platform": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "paroll_platform",
        "HOST": "pgbouncer", "PORT": 6432,
        "CONN_MAX_AGE": 0,              # Django 5.1 "pool" is per-alias; do not use it here
        "ATOMIC_REQUESTS": True,
        "OPTIONS": {"connect_timeout": 5},
    },
}
TENANT_DB_TEMPLATE = {                  # copied per tenant, never in DATABASES at boot
    "ENGINE": "django.db.backends.postgresql",
    "HOST": "pgbouncer", "PORT": 6432,
    "CONN_MAX_AGE": 0,                  # critical: 500 aliases × persistent = 500×threads conns
    "ATOMIC_REQUESTS": True,
    "OPTIONS": {"connect_timeout": 5,
                "options": "-c statement_timeout=30000 -c idle_in_transaction_session_timeout=15000"},
}
DATABASE_ROUTERS = ["core.db.TenantRouter"]
```

```python
# core/db.py
import threading
from django.db import connections
from core.context import current_tenant   # contextvars.ContextVar

_lock = threading.Lock()

def _alias(slug: str) -> str:
    return f"t_{slug}"

def register_tenant(slug: str, db_name: str) -> str:
    alias = _alias(slug)
    if alias not in connections.databases:
        with _lock:                                    # dict mutation is not thread-safe
            if alias not in connections.databases:
                cfg = dict(settings.TENANT_DB_TEMPLATE, NAME=db_name)
                connections.databases[alias] = cfg     # picked up by connections[alias]
    return alias

class TenantRouter:
    tenant_apps = {"company", "payroll", "accounting", "inventory", "compliance", "documents"}

    def db_for_read(self, model, **hints):
        if model._meta.app_label in self.tenant_apps:
            t = current_tenant.get()
            if t is None:                              # FAIL LOUDLY, never return "default"
                raise RuntimeError(f"tenant context missing for {model._meta.label}")
            return t.alias
        return "platform"

    db_for_write = db_for_read

    def allow_relation(self, obj1, obj2, **hints):
        return obj1._state.db == obj2._state.db

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if db == "platform":
            return app_label in {"auth", "contenttypes", "sessions", "platform", "billing", "admin"}
        return app_label in self.tenant_apps
```

Design notes on the snippet above (all mine, not from a source):
- `"default": {}` + a catch-all router means a missed route raises `ConnectionDoesNotExist` instead of writing tenant rows into the platform DB. This is Django's own recommended trick for "no default database" — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/).
- Register aliases lazily. 500 alias dicts are ~100 KB of RAM; 500 *pools* or 500 *persistent connections* are not.
- The `RuntimeError` is the Django equivalent of 37signals' "safety checks… it raises an error… to prevent you from crossing the streams" — that guard is what prevents the class of bug Fizzy had to hunt down for months.

**Provisioning a tenant (template clone, not migrate)**

```python
# platform/provisioning.py
import psycopg
from django.conf import settings
from django.db import transaction

TEMPLATE = "template_tenant"     # a real DB, migrated on every deploy, no connections allowed to it

def create_tenant_database(db_name: str) -> None:
    # CREATE DATABASE cannot run inside a transaction block -> raw connection, autocommit
    with psycopg.connect(settings.PG_MAINTENANCE_DSN, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(hashtext(%s))", (f"prov:{db_name}",))
            if not cur.fetchone()[0]:
                raise RuntimeError("provisioning already in progress")
            cur.execute(f'CREATE DATABASE "{db_name}" TEMPLATE {TEMPLATE} STRATEGY FILE_COPY')
```

- `CREATE DATABASE … TEMPLATE x` is a physical copy; PostgreSQL 15+ exposes `STRATEGY = WAL_LOG | FILE_COPY` (`WAL_LOG` is the default; `FILE_COPY` is documented as faster for large templates). A 40–80 MB Paroll template therefore provisions in well under a second — versus running ~200 migrations per new tenant.
- `CREATE DATABASE` **cannot** execute inside a transaction — this is the #1 provisioning bug in Django codebases because `ATOMIC_REQUESTS=True` and `transaction.atomic()` silently break it. Use a raw psycopg connection to the `postgres`/`template1` maintenance DB, never `connections["platform"]`.
- Template DBs must be quiesced (`DATABASE … ALLOW_CONNECTIONS false` while migrating, or `pg_terminate_backend` + `ALTER DATABASE … IS_TEMPLATE true`), otherwise the clone fails with "source database is being accessed by other users".
- Provisioning state machine (idempotent, Celery `acks_late=True`, `max_retries=5`, task id = `provision:{tenant_id}:{attempt}`): `requested → paid → db_created → migrated → seeded → admin_created → active`, and `failed` keeps the DB for retry rather than half-deleting. Webhook from Paystack/Flutterwave is the trigger; verify signature before enqueueing, and make the task idempotent by re-reading tenant state at each step.
- Every step must be re-runnable: `CREATE DATABASE` guarded by `SELECT 1 FROM pg_database WHERE datname=%s`, bucket creation guarded by "already exists", admin user creation guarded by `get_or_create` on global `Identity`.

**What breaks with hundreds of aliases (ranked by likelihood)**
1. **Persistent connections** — `CONN_MAX_AGE>0` on tenant aliases multiplies by (gunicorn workers × threads). With 4 workers × 4 threads = 16 conns *per tenant touched on that worker*.
2. **Django's per-alias pool** — `OPTIONS["pool"]` creates one `psycopg_pool.ConnectionPool` per alias per process; the pool holds `min_size` connections open. Do not enable it on the tenant template.
3. **`ATOMIC_REQUESTS` + long-lived streaming** — the request transaction stays open while streaming a CSV, pinning a PgBouncer server connection and blocking `DROP DATABASE`/`ALTER DATABASE`. `idle_in_transaction_session_timeout` is mandatory.
4. **No cross-DB transaction.** Billing (platform DB) + tenant provisioning (tenant DB) cannot be atomic — Django has no 2PC. Use a transactional outbox in the platform DB + idempotent worker (this is the same reason Sentry needs cross-region RPC).
5. **Migrations**: `manage.py migrate` only ever touches one DB. You need a `migrate_tenants` command that loops, and it will be slow (see §7).

### Gaps
- Behaviour of `connections` handler under ASGI/concurrent async views with dynamically added aliases was not verified; Django's connection handling is thread/coroutine-local and dynamic `DATABASES` mutation is undocumented. Treat "add alias at runtime" as supported-by-practice, not supported-by-contract, and test under Daphne.
- No source found quantifying `CREATE DATABASE … TEMPLATE` latency for a 587-table schema; the 21 s figure in §7 is for `CREATE SCHEMA` cloning, not `CREATE DATABASE`.

---

## 3. Connection-count math and sizing for 100–500 databases

### Takeaway
Budget **250–300 `max_connections`** on the VPS Postgres and put PgBouncer (transaction mode) in front with a `*` fallback database entry, `max_db_connections = 4`, `server_idle_timeout = 60`, `default_pool_size = 3`. The number that matters is *concurrently active tenants*, not tenants on disk. Without `max_db_connections` the default is **unlimited per database**, and 500 DBs × `default_pool_size` 20 = 10,000 server connections waiting to happen.

### Cited Findings
- `max_connections` is a **shared-memory and circuit-breaker** setting, restart-only, default 100, range to 262,143. On PG 18.6 with default `shared_buffers`, total shared memory is **150 MB at 100**, **197 MB at 1,000**, **389 MB at 5,000**; a `superuser_reserved_connections` of 3 and (PG16+) `reserved_connections` reduce usable slots — [All Your GUCs in a Row: max_connections (PGX, 2026)](https://postgr.es/p/9ug)
- Idle backends are cheap now: "An idle backend is cheap. A freshly connected one on my 18.6 test instance had about a megabyte of private memory" — the historical cost was snapshot-taking, fixed in **PostgreSQL 14**; "If your objection to a high max_connections is 'idle connections are expensive,' update the objection" — [same](https://postgr.es/p/9ug)
- **Active** connections are the real limit: "A machine with sixteen cores executes sixteen things at once. The seventeenth active backend is not additional throughput; it is a context switch… the reduction is not gentle"; `work_mem` is per-operation, so 400 backends × 3 hash joins can OOM the box — [same](https://postgr.es/p/9ug)
- Recommended production posture: PgBouncer in transaction mode, then "set `max_connections` to what the poolers will actually open, plus the replication connections, plus a couple of dozen for humans and monitoring. For most production systems that lands between **100 and 300**"; cap apps with `ALTER ROLE … CONNECTION LIMIT`; set `idle_in_transaction_session_timeout` — [same](https://postgr.es/p/9ug)
- Managed-default formulas for calibration: RDS/Aurora `LEAST(memory/9531392, 5000)` ≈ **9.1 MiB per slot** (16 GiB → ~1,700 conns); Cloud SQL caps at 1,000 for 16 GB — [same](https://postgr.es/p/9ug)
- PgBouncer sizing knobs and defaults: `pool_mode=session` (default), `max_client_conn=100`, `default_pool_size=20` **per user/database pair**, `max_db_connections=0` (**unlimited**) per database, `server_idle_timeout=600`, `server_lifetime=3600`, `autodb_idle_timeout=3600`, `query_wait_timeout=120` — [PgBouncer configuration](https://www.pgbouncer.org/config.html)
- PgBouncer's own FD arithmetic: `max_client_conn + (max pool_size * total databases * total users)` — i.e. the *theoretical* ceiling scales with the number of databases, which is exactly today's risk — [PgBouncer configuration](https://www.pgbouncer.org/config.html)
- `max_db_connections` per database can also be set per-entry in `[databases]`, and `pool_size` per database overrides `default_pool_size` — [PgBouncer configuration](https://www.pgbouncer.org/config.html)

### Inferences

Sizing for an 8 vCPU / 32 GB VPS (numbers are my arithmetic, calibrated to the sources above):

| Consumer | Client conns to PgBouncer | Notes |
|---|---|---|
| gunicorn (web) 4 workers × 4 threads | 16 | 1 conn per thread at a time |
| daphne (ASGI) 1 process | 4–8 | sync DB work runs in a threadpool |
| celery-worker concurrency 4 | 4 | plus 1 for beat |
| celery-beat | 1 | |
| management/migrations/psql | 5–10 | |
| **Total clients** | **~35** | |

```
max_connections            = 300      # 3× the (8-core) useful concurrency; 150 MB shared mem
superuser_reserved_connections = 3
reserved_connections       = 10       # PG16+, lets you keep a break-glass role
```

`pgbouncer.ini` (transaction mode is safe here *because* a tenant DB is selected at connect time, not by `SET search_path`):

```ini
[databases]
paroll_platform = host=db port=5432 dbname=paroll_platform
*               = host=db port=5432            ; every t_<slug> resolves automatically

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt
pool_mode = transaction
max_client_conn = 200
default_pool_size = 3          ; per (db,user) pair — small on purpose
min_pool_size = 0
reserve_pool_size = 1
max_db_connections = 4         ; <-- the guard that makes 500 DBs survivable
max_db_client_connections = 20
server_idle_timeout = 60       ; reap cold tenant pools fast
server_lifetime = 1800
autodb_idle_timeout = 300
query_wait_timeout = 15
server_reset_query_always = 0  ; transaction mode: no session state to reset
ignore_startup_parameters = extra_float_digits,options
```

Key arithmetic to write in the decision doc:
- **Worst case without `max_db_connections`**: 500 × 20 = 10,000 server connections → `FATAL: sorry, too many clients already` at ~300, plus postmaster memory blowup.
- **With the config above**: ceiling is `min(500 × 4, 300 − reserved)` = 290 server connections. Steady state ≈ `active_tenants × 1–2`, because `server_idle_timeout=60` closes pools for tenants who aren't browsing.
- **The real capacity question is "how many tenants are actively using the app in the same minute"**, not "how many databases exist". 500 tenants in a Nigerian payroll product with a daily-use pattern (mostly payroll runs at month-end) will have single-digit concurrent tenants at 9pm and maybe 50–80 on the 25th–28th. 300 connections is ample; the month-end spike is the sizing case, not the tenant count.
- **`ALTER ROLE paroll_app CONNECTION LIMIT 250`** so a runaway Celery deploy (e.g. `--concurrency=64`) cannot consume the whole budget, plus a separate `paroll_migrator` role with `CONNECTION LIMIT 10`.
- **`max_worker_processes`** must cover autovacuum for 500 DBs: autovacuum workers are cluster-wide (default `autovacuum_max_workers=3`) and will fall behind with 500×N tables. Raise to 6–8 and set per-table `autovacuum_vacuum_scale_factor=0.05` on the hot tables (employees, payslips, journal lines).
- **Do not** use `pgbouncer` `pool_mode=session` "to be safe": at 500 DBs it's the worst of both worlds (one server conn held per client, no scaling, and cold-tenant churn).
- Do **not** use PgBouncer's `[databases]` with one explicit line per tenant — it requires `RELOAD` on every signup and turns provisioning into a config-management problem. The `*` fallback + `autodb_idle_timeout` is the mechanism designed for this.

### Gaps
- No source for PgBouncer behaviour at 500+ distinct auto-created databases (statistics churn, `SHOW POOLS` size, memory per pool). `autodb_idle_timeout` reaping "forgets their statistics", which will visibly break naive Grafana dashboards — flagged as a monitoring caveat, not verified.
- No measured p99 latency for transaction pooling with many distinct databases on one PgBouncer; PgBouncer is single-threaded per process (`so_reuseport` needed to use >1 core) — [PgBouncer configuration](https://www.pgbouncer.org/config.html). At Paroll's scale one process is fine, but the ceiling is one core.

---

## 4. Tenant resolution: subdomain, path, or login-based

### Takeaway
Use **subdomain per tenant** (`acme.paroll.ng`) with a **single wildcard cert via DNS-01**, not per-tenant certs. Enforce one canonical host per tenant for auth (`SESSION_COOKIE_DOMAIN` unset; each tenant host gets its own cookie), keep `app.paroll.ng` as the global "choose your company" host, and never enable on-demand TLS without an `ask` endpoint. For 100–500 tenants the Let's Encrypt limits are the binding constraint, and the wildcard sidesteps them entirely.

### Cited Findings
- Let's Encrypt: **50 certificates per registered domain per 7 days** (global across all accounts); **5 per exact set of identifiers per 7 days**; **300 new orders per account per 3 hours**; **10 new accounts per IP per 3 hours**. Renewals coordinated by ARI are exempt from all rate limits; non-ARI renewals with identical identifier sets are exempt from the per-domain and per-account order limits — [Let's Encrypt Rate Limits (updated Aug 2026)](https://letsencrypt.org/docs/rate-limits/)
- Wildcards **require the DNS-01 challenge**: "Let's Encrypt requires the DNS challenge to obtain wildcard certificates" — [Caddy: Automatic HTTPS](https://caddyserver.com/docs/automatic-https)
- Caddy on-demand TLS holds the TLS handshake while it obtains the cert ("the delay is usually only a few seconds, and only that initial handshake is slow"); it **must** be restricted with an `ask` endpoint "to which Caddy will send an HTTP request to ask if it has permission to obtain and manage a certificate for the domain… query the accounts table of your database" — [Caddy: Automatic HTTPS](https://caddyserver.com/docs/automatic-https)
- Caddy's own internal limiter is **10 ACME attempts per account per 10 seconds**; on failure it retries with exponential backoff up to 1 day, for up to 30 days, falling back to ZeroSSL and to LE staging — [Caddy: Automatic HTTPS](https://caddyserver.com/docs/automatic-https)
- Since Caddy 2.10, automating `*.example.com` makes Caddy serve individual subdomains from the wildcard cert; it "will not get certificates for individual subdomains unless explicitly configured (e.g. with `force_automate`)" — [Caddy: Automatic HTTPS](https://caddyserver.com/docs/automatic-https)
- Caddy advises wildcards exactly for this case: "We recommend using wildcards only when you have so many subdomains that you would encounter CA rate limits trying to obtain certificates for them all" — [Caddy v1 docs: Automatic HTTPS](https://caddy.its-em.ma/v1/docs/automatic-https)
- Community reports of the practical wall: on-demand TLS for tens of thousands of subdomains hits "rate limits from Let's Encrypt and ZeroSSL" and needs DNS-01; one practitioner estimates a 10,000-tenant SaaS "will exceed these without DNS-01" — [Caddy community: Provisioning wildcard, on_demand_tls records](https://caddy.community/t/provisioning-wildcard-on-demand-tls-records/23846), [Caddy on-demand TLS for multi-tenant hostnames](https://stackharbor.com/en/knowledge-base/caddy-on-demand-tls)
- 37signals explicitly names this as the operational cost of domain-per-tenant: "Having a separate domain for every customer means you have to worry about regenerating SSL keys, and how is your web server going to do that? And can you dynamically, can you automatically regenerate those SSL keys every 90 days?" — and notes path-based tenancy (Basecamp/Fizzy use the account id in the path) is operationally easier — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)

### Inferences

**Recommendation: subdomain primary, path acceptable, login-based only as the fallback for custom domains.**

Why subdomain over path for Paroll: cookie/CSRF isolation per tenant comes for free, `Origin` checking for Channels is meaningful, customers perceive `acme.paroll.ng` as their system (matters for a payroll vendor selling to Nigerian SMEs), and one wildcard cert covers all of it. Why not path: `paroll.ng/acme/...` forces every URL, static asset path, and cookie scope to be namespace-aware, and one XSS on any tenant is an XSS on the shared origin.

**Caddy config (single wildcard, DNS-01, no per-tenant certs):**

```caddyfile
{
    email ops@paroll.ng
    # DNS provider module required for DNS-01 wildcard, e.g. caddy-dns/cloudflare
    acme_dns cloudflare {env.CF_API_TOKEN}
}

*.paroll.ng, paroll.ng {
    tls {
        dns cloudflare {env.CF_API_TOKEN}
    }
    reverse_proxy web:8000 daphne:8001 {
        # WebSocket upgrade handled by Caddy automatically
    }
    encode zstd gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options nosniff
    }
}
```

If custom customer domains are ever sold (`payroll.acme.com`), add on-demand TLS **with an ask endpoint** — never without:

```caddyfile
{
    on_demand_tls {
        ask http://web:8000/internal/tls/ask
        interval 2m
        burst 5
    }
}
```
```python
# platform/views_tls.py — Caddy calls this before issuing
def tls_ask(request):
    domain = request.GET.get("domain", "").lower()
    ok = Tenant.objects.filter(custom_domain=domain, status="active").exists()
    return HttpResponse(status=200 if ok else 403)
```
`interval 2m / burst 5` is the per-Caddy-instance throttle; it complements (does not replace) LE's 50/domain/week. On-demand with `ask` also protects against the subdomain-enumeration feedback loop reported in [caddyserver#6188](https://github.com/caddyserver/caddy/issues/6188).

**DNS**: `*.paroll.ng A <vps-ip>` plus `paroll.ng A <vps-ip>`. Wildcard DNS + wildcard cert = zero per-tenant DNS work at signup, which removes the single biggest source of "provisioning took 20 minutes" complaints. Reserve specific labels (`www`, `app`, `api`, `admin`, `status`, `mail`) so a tenant cannot claim a slug that shadows platform hosts — enforce a reserved-slug list at signup validation.

**Django settings consequences:**

```python
ALLOWED_HOSTS = [".paroll.ng"]              # leading dot = wildcard for subdomains
CSRF_TRUSTED_ORIGINS = ["https://*.paroll.ng"]   # Django 4.0+ supports wildcard subdomains
SESSION_COOKIE_DOMAIN = None                # per-host cookie: acme.paroll.ng cannot read beta's
CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False                # JS needs to read it for HTMX/fetch
USE_X_FORWARDED_HOST = True                 # behind Caddy
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
```

- **Do not** set `SESSION_COOKIE_DOMAIN=".paroll.ng"`. It looks convenient (one login spans all tenants) but it means every tenant subdomain's server-side code can read every other tenant's session cookie, and it breaks entirely once a customer is on a custom domain. Instead: authenticate on the tenant host itself, and for the "switch company" flow use a **short-lived signed token** (`django.core.signing`, 60 s TTL) passed in the redirect URL, exchanged for a fresh session on the destination host.
- **`ALLOWED_HOSTS = [".paroll.ng"]`** is required because you cannot enumerate 500 hosts; it's the documented wildcard form. Combined with `USE_X_FORWARDED_HOST=True` this trusts Caddy's `Host` header — so Caddy must be the only ingress and must not forward arbitrary `Host` (bind the container port to `127.0.0.1`).
- **Channels origin validation**: `AllowedHostsOriginValidator` uses `ALLOWED_HOSTS`, which now accepts any `*.paroll.ng`. Add a stricter middleware that resolves the subdomain against the tenant registry and rejects unknown hosts before accept:

```python
# core/ws.py
class TenantOriginValidator(OriginValidator):
    async def __call__(self, scope, receive, send):
        headers = dict(scope["headers"])
        origin = headers.get(b"origin", b"").decode()
        host = origin.split("://")[-1].split(":")[0]
        if not await tenant_exists(host):        # cached lookup, 60s TTL
            await send({"type": "websocket.close", "code": 4404}); return
        return await super().__call__(scope, receive, send)
```
- **CORS**: with one origin per tenant, DRF's mobile/API clients are the only cross-origin consumers. Use `CORS_ALLOWED_ORIGIN_REGEXES = [r"^https://[a-z0-9-]+\.paroll\.ng$"]`, not `CORS_ALLOW_ALL_ORIGINS`, and keep credentials off (`CORS_ALLOW_CREDENTIALS=False`) for the public API; token auth avoids the cookie problem entirely.
- **Login-based resolution** (what Paroll does today via `user.active_company`) should survive only as `app.paroll.ng` → "pick a company" → 302 to the tenant subdomain. Keeping it as the *only* mechanism means the `Host` header carries no tenant information, which makes per-tenant caching, per-tenant rate limits, and per-tenant WebSocket routing impossible — everything becomes a post-auth lookup.

### Gaps
- Cloudflare proxy behaviour for wildcard subdomains on the free plan (Universal SSL covers `*.domain` only at one level; total TLS / advanced certs are paid) was not verified this session — if Paroll fronts with Cloudflare, confirm wildcard coverage before relying on Caddy's wildcard.
- No source found on TLS handshake latency for on-demand cert issuance with an `ask` endpoint at 500 tenants; Caddy's documented "a few seconds" is the only figure.
- Nigerian DNS/registrar support for programmatic DNS-01 (needed for wildcard) not researched.

---

## 5. Per-tenant Redis isolation

### Takeaway
One Redis instance, **key prefixes, not logical DB numbers**, and one prefix per concern (`t:{slug}:cache:`, `t:{slug}:celery:`, `t:{slug}:ch:`). Logical DBs (0–15) do not scale past 16, are unavailable in Redis Cluster, and `FLUSHDB` on a shared DB nukes every tenant. The three things that actually leak in practice are **cache keys**, **Channels group names**, and **Celery result keys** — each needs an explicit tenant component, and Channels needs a per-tenant `prefix` at layer construction.

### Cited Findings
- Celery's Redis transport supports a **global key prefix** for both broker and result backend: `broker_transport_options = {"global_keyprefix": "..."}` and the result backend's `global_keyprefix` — "The global key prefix will be prepended to all keys used for the result backend, which can be useful when a redis database is shared by different users" — [Celery: Using Redis](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)
- Celery's visibility-timeout requirement on Redis (`broker_transport_options = {"visibility_timeout": …}`) means long payroll jobs can be **redelivered** — with a shared broker this is a duplicate-execution risk independent of key prefixes — [Redis with Celery](https://redis.io/docs/latest/integrate/celery/)
- 37signals' per-tenant list explicitly includes caching (`fragment cache` keyed only by record id leaks across tenants) and background-job state (Solid Queue), confirming that "the ORM is tenanted" is not sufficient — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- Channels/Action Cable must be tenanted: "that connection also has to be tenanted because you don't want to push data for one customer to a different customer" — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)

### Inferences

**Why prefixes over logical DB numbers**
- Redis ships with `databases 16`; you need 500. Raising it is possible but `SELECT` is a connection-global command that breaks pipelining assumptions, is **not supported in Redis Cluster** (cluster mode only has DB 0), and blocks any future move to a managed cluster. Prefixes work identically on single-node, Sentinel, Cluster, and Upstash.
- Prefixes make per-tenant "delete everything" possible with `SCAN MATCH t:slug:* COUNT 500 | UNLINK` — which is what NDPA erasure needs. Logical DBs give you `FLUSHDB`, which is *faster* but only if you never exceed 16 tenants per DB (i.e. you'd be flushing 30 tenants at once).
- Keep logical DBs for *concern* separation, not tenant separation: DB 0 = Celery broker+results, DB 1 = Channels, DB 2 = cache/locks/ratelimits. Four connections, clean `INFO` per concern.

```python
# settings/redis.py
TENANT = "{slug}"                                # injected per request/task

CACHES = {
    "default": {                                  # platform-level cache
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": "redis://redis:6379/2",
        "KEY_PREFIX": "platform",
        "TIMEOUT": 300,
    },
    "tenant": {                                   # switched per request
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": "redis://redis:6379/2",
        "KEY_PREFIX": "t",                        # prefix rewritten to t:acme by middleware via cache._cache.key_prefix
    },
}

CELERY_BROKER_URL = "redis://redis:6379/0"
CELERY_RESULT_BACKEND = "redis://redis:6379/0"
CELERY_BROKER_TRANSPORT_OPTIONS = {"global_keyprefix": "paroll:", "visibility_timeout": 3600}
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {"global_keyprefix": "paroll:"}
```

**What actually breaks when tenants share Redis — and the fix for each**

| Concern | Failure mode with shared Redis | Fix |
|---|---|---|
| Django cache | `cache.set("payroll_summary:1", …)` collides across tenants; `cache.clear()` deletes all tenants | Per-tenant `KEY_PREFIX`; never call `clear()`, use **version bumping**: `cache.incr(f"t:{slug}:cache_version")` and include the version in keys → invalidate a tenant in O(1) without `SCAN` |
| Fragment cache / template caching | Same as 37signals' `record id` collision | `{% cache 300 "%s:%s" tenant.slug obj.pk %}` — tenant slug must be the first key component |
| Celery broker | Tasks from all tenants in one queue → a 40-minute payroll run blocks a 2-second email for another tenant; no per-tenant concurrency | One queue **per plan tier**, not per tenant (`celery -Q payroll,default,email`); put `tenant_slug` in the task kwargs and re-enter tenant context at task start. Per-tenant queues at 500 tenants means 500 queues and a scheduler problem |
| Celery results | `task_id` keys collide only if you generate UUIDs (you should); but `backend.get_task_meta` on a guessed id leaks another tenant's args | `global_keyprefix` + never expose raw task ids to tenants; wrap in a `Job` row in the tenant DB and expose that id |
| Channels layer | `group_send("payroll_updates")` broadcasts to every tenant's sockets | `RedisChannelLayer(prefix=f"t:{slug}")` **and** group names `f"{slug}.payroll.{run_id}"`. Two layers (one per tenant) means two connections per tenant per worker — avoid; use one layer with prefixed group names |
| Rate limiting (`django-ratelimit`, `django-ratelimit`-style) | `ratelimit(key="ip")` counters shared across tenants on the same IP (NAT in a Lagos office = all tenants throttled together) | Key must be `f"{slug}:{ip}"`; separate, lower limit for anonymous marketing endpoints |
| Distributed locks (`cache.lock`) | `lock("payroll_run")` serialises all tenants into one lock | `lock(f"t:{slug}:payroll_run:{run_id}")` |
| Session store (if cache-backed) | Cross-tenant session collision if key is the session id only | Prefer DB sessions in the **platform** DB; if cache sessions, prefix by tenant |
| Idempotency keys / webhooks | Paystack retries a webhook, two tenants' handlers share a key | Key on `(tenant_slug, event_id)` |

- **Celery worker tenancy**: workers are shared (pool model). Each task must rehydrate tenant context: `@app.task(bind=True)` with `tenant_slug = self.request.kwargs.pop("tenant_slug")`, then `with tenant_context(slug): …`. Never rely on a module-level global — Celery prefork reuses processes across tasks, which is exactly how a tenant leak happens in production but not in tests.
- **Month-end fairness**: payroll runs are the long tasks. Use `task_acks_late=True` + `worker_prefetch_multiplier=1` (so a worker doesn't hoard 4 payroll jobs) + per-task `soft_time_limit`, and a separate `-Q payroll -c 2` worker so a 300-employee payroll doesn't starve logins.
- **Redis memory**: `maxmemory-policy noeviction` on the broker DB is mandatory (evicting Celery queue keys loses jobs); use `volatile-lru` only for the cache DB — which requires separate instances or `maxmemory` per DB, and Redis has **no per-DB maxmemory**. This is the one argument for two Redis instances (broker: `noeviction`; cache: `allkeys-lru`). On one VPS, run two small Redis containers rather than one shared — memory is cheap, a dropped queue is not.

### Gaps
- No source verified for `channels_redis`' `prefix` parameter semantics this session (API exists in `channels_redis.core.RedisChannelLayer(hosts=..., prefix=...)`); verify against the installed version before relying on it.
- Redis `databases` default of 16 and cluster-mode DB-0-only limitation are widely documented but I did not fetch redis.conf/Cluster docs this session — treat as known, verify before quoting in the design doc.
- No data on Redis 7 key-count limits or `SCAN` cost at 500 prefixes × ~10k keys; the version-bump invalidation strategy avoids `SCAN` entirely for that reason.

---

## 6. Media and document isolation

### Takeaway
**Bucket per tenant on MinIO** (created at provisioning, deleted at offboarding), with tenant slug in the object key as a second belt. Never rely on a shared bucket plus path prefixes alone: deletion, quota, lifecycle rules, and per-tenant encryption keys all attach to the bucket, not the prefix. In Django, the storage instance must be **constructed per tenant** — the `default_storage` lazy singleton will otherwise cache the first tenant's `location` for the life of the process.

### Cited Findings
- 37signals' concrete finding on blob isolation: "You want to maybe include your tenant ID when you are uploading blobs… If you have a customer who deletes their account, you want to be able to easily delete all of those attachments or maybe they want an export. There's no good way in Rails by default to say, oh, these are all the files that belong to customer A because they're all dumped into one big directory or one big S3 bucket with no differentiation" — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- Their implementation put tenant first in the object key: "all of the blob keys get the tenant slash added to the front… I've now got a directory that has all of the fubar tenant's images" — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- Neon's database-per-tenant pitch ties isolation to **deletion and restore as first-class operations** ("per-customer rollbacks in seconds", restore one tenant without touching the fleet) — the same argument applies to buckets — [Neon: Database per Tenant](https://neon.com/use-cases/database-per-tenant)

### Inferences

**Bucket-per-tenant vs prefix — the decision table**

| Property | Bucket per tenant | Prefix per tenant |
|---|---|---|
| Delete everything on offboarding | `mc rb --force` / `DeleteBucket` — one call, verifiable | `mc rm --recursive --force bucket/t/slug/` — O(objects), slow, can silently miss objects |
| Per-tenant quota / lifecycle | Native (bucket policy, lifecycle) | Not possible; one lifecycle for all |
| Per-tenant encryption key | Possible (SSE-KMS with per-bucket key) | Per-prefix key needs app-side envelope encryption |
| Signed URL scope | Credentials scoped to one bucket | Credentials can read all tenants → one bug = full breach |
| Operational cost | 500 buckets on MinIO: fine. On AWS S3: **bucket quota is a hard account limit** (historically 100, raised on request) — check before choosing | Zero extra buckets |
| Backup / export for NDPA subject access | `mc mirror` one bucket | `--include "t/slug/*"` |

**Recommendation for Paroll on MinIO (single VPS): bucket per tenant**, named `paroll-<slug>`, plus object keys that *also* start with `<slug>/`. The duplication costs nothing and means a misconfigured bucket policy can't cause cross-tenant reads (defence in depth), and a future migration to S3 can flatten to prefixes if the bucket quota bites.

```python
# core/storage.py
from django.conf import settings
from storages.backends.s3 import S3Storage          # django-storages >= 1.14
from storages.utils import setting

class TenantStorage(S3Storage):
    """Construct ONE per tenant; do not let default_storage cache it."""
    def __init__(self, slug: str):
        super().__init__()
        self.bucket_name = f"paroll-{slug}"
        self.location = f"{slug}/"                  # second belt

def storage_for(slug: str) -> TenantStorage:
    return TenantStorage(slug)                       # cheap: no network call until use
```
```python
# settings — note: STORAGES cannot be per-request; resolve the storage object yourself
STORAGES = {
    "default": {"BACKEND": "storages.backends.s3.S3Storage",
                "OPTIONS": {"bucket_name": "unused", "location": "unused"}},  # never used directly
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

# tenant-side usage — always construct, never default_storage
def save_payslip_pdf(slug: str, payslip, pdf_bytes):
    s = storage_for(slug)
    name = s.save(f"{slug}/payslips/{payslip.pk}.pdf", ContentFile(pdf_bytes))
```
- The `default_storage` singleton is the trap: `FileField(storage=default_storage)` binds at class definition, so every tenant writes to whatever `location` existed at import. Either pass `upload_to` a callable that includes the slug (`upload_to=lambda i, f: f"{i.company.slug}/{f}"`) — which is the minimum viable fix and works with a single bucket — or use a router storage that re-reads `current_tenant` on every `_save`/`url`.
- **Signed URLs**: with bucket-per-tenant, generate presigned URLs with credentials that only have `s3:GetObject` on `arn:aws:s3:::paroll-<slug>/*`. Set `AWS_QUERYSTRING_EXPIRE = 300` and never expose raw MinIO URLs; documents are payslips and tax filings (PII under NDPA), so 5-minute expiry, no `Content-Disposition: inline` for PDFs.
- **Data residency**: on one VPS in one region, residency is a *deployment* property, not a per-tenant one — every tenant is in the same jurisdiction. Per-tenant buckets buy you nothing for residency here; they buy you deletion and blast radius. If a future requirement forces EU residency, the per-tenant bucket name is the natural routing key (`paroll-eu-<slug>` in a second MinIO), which is Sentry's region-silo idea applied at the storage layer.
- **Backups**: `mc mirror --overwrite paroll-<slug> /backups/<date>/<slug>` per tenant, or `mc mirror --watch` for continuous. Bucket-per-tenant makes the per-tenant export (NDPA subject access / portability) a single `mc mirror` into a zip.
- **Virus scanning**: payroll apps receive Excel/CSV imports. With bucket-per-tenant, run ClamAV on upload into a quarantine *prefix* inside the tenant's bucket (`<slug>/quarantine/`), move to `<slug>/media/` on clean — keeps the isolation story intact.

### Gaps
- AWS S3's current per-account bucket quota (100 vs raised) was not verified this session; MinIO has no documented bucket-count limit but per-bucket memory overhead was not measured.
- NDPA 2023 / NDPR requirements on storage location, retention, and breach notification were not researched here — verify before writing the compliance section of the design doc.
- No source for django-storages' behaviour when `bucket_name` is mutated after instantiation; the "construct per tenant" recommendation is a defensive reading of the singleton pattern, not a documented guarantee.

---

## 7. Data model: what stays global, what moves, and the identity/membership split

### Takeaway
Global DB holds **who you are** (identity, credentials, sessions, memberships), **what you bought** (plans, subscriptions, invoices to Paroll, Paystack refs), **how tenants are provisioned** (state machine, db name, bucket, region), and **platform-wide reference data** (statutory rates, feature flags). Tenant DB holds **what the company does** (employees, payroll, journals, inventory, documents, tenant-local settings). Cross-DB references are **plain integer ids with no FK** — Django cannot enforce them, so every read must go through a resolver that tolerates a missing row (deleted employee, downgraded plan).

### Cited Findings
- Django: "Django doesn't currently provide any support for foreign key or many-to-many relationships spanning multiple databases… If the primary key is stored on a separate database, it's not possible to easily evaluate the validity of a primary key" — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- `auth` (`User`/`Group`/`Permission`) must be co-located with `contenttypes`, and `admin` depends on `auth` → exactly one database can host `django.contrib.admin` — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- `allow_relation()` is the only hook for cross-DB relation validation; "if no router has an opinion… only relations within the same database are allowed" — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- Sentry puts users in the **Control Silo** and keeps login central (one login at `sentry.io` for all orgs) — the production proof that identity must sit above tenant storage — [Sentry architecture overview](https://develop.sentry.dev/application-architecture/overview/)
- 37signals hit this exact wall in Fizzy: "the information about you and how you log in can't be just in each of your tenants. It's a layer above that… across all of those. And so as we were working on some of that side of it, we started to run into these situations where things that seemed like they should be easy were hard" — [Behind the Fizzy Infrastructure](https://dev.37signals.com/fizzy-infrastructure/)
- Same source, the per-person-vs-per-account profile picture: "we wanted to make it so that your profile picture wasn't per account but was per person… initially we had built this into the tenanted database… in this architecture, we're like, well, we don't even know which database is holding the information" — [Behind the Fizzy Infrastructure](https://dev.37signals.com/fizzy-infrastructure/)

### Inferences

**Table placement (Paroll-specific)**

| `paroll_platform` (global) | `t_<slug>` (per tenant) |
|---|---|
| `Identity` (email, phone, password hash/argon2, MFA, last_login) | `Company` (name, RC number, TIN, address, logo, fiscal year) |
| `Session` (django.contrib.sessions) | `Employee`, `EmploymentContract`, `BankAccount` |
| `Membership` (identity_id, tenant_slug, role, status, invited_by) | `PayrollRun`, `Payslip`, `PayItem`, `Loan`, `Deduction` |
| `Tenant` (slug, db_name, bucket, region, status, provisioned_at) | `JournalEntry`, `JournalLine`, `Account`, `TrialBalance` |
| `Plan`, `Subscription`, `SubscriptionInvoice` (Paroll → tenant) | `CustomerInvoice` (tenant → its customers), `Vendor`, `Bill` |
| `Payment` (Paystack/Flutterwave ref, amount, status) | `InventoryItem`, `StockMove`, `Warehouse` |
| `PlatformAuditLog` (staff actions, impersonation grants) | `AttendanceRecord`, `LeaveRequest` |
| `StatutoryRateVersion` (PAYE bands, pension, NHF, NSITF, ITF, VAT) | `TenantSetting` (pension provider, state of residence, rounding) |
| `FeatureFlag`, `PlanLimit` | `TenantAuditLog` (who changed which salary) |
| `ContentType`, `Permission`, `auth.Group` (platform admin only) | `Employee.user_id` (plain `BigIntegerField`, **no FK**) |

```python
# platform/models.py
class Identity(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True)          # citext / lower() index
    phone = models.CharField(max_length=20, blank=True)
    # password, mfa_secret, is_active ...

class Membership(models.Model):
    identity = models.ForeignKey(Identity, on_delete=models.CASCADE, related_name="memberships")
    tenant_slug = models.SlugField()                # NOT a FK to Tenant? make it one, same DB
    tenant_user_id = models.BigIntegerField()       # the id used inside t_<slug>
    role = models.CharField(max_length=32)          # owner/admin/hr/accountant/employee
    status = models.CharField(max_length=16, default="active")
    class Meta:
        constraints = [models.UniqueConstraint(fields=["identity", "tenant_slug"], name="uniq_membership")]

# tenant-side
class Employee(models.Model):
    user_id = models.BigIntegerField(null=True, db_index=True)   # Identity.id, no FK possible
    full_name = models.CharField(max_length=200)
    ...
```

**The identity-vs-membership split, concretely**
- `Identity` = a human. One row per person, globally unique email. Credentials, MFA, password reset live here.
- `Membership` = that human's relationship to one company. One person can be CFO at `acme` and an employee at `beta` → two memberships, two tenant DBs, **one password**.
- `Employee.user_id` in the tenant DB is a *soft* reference. Consequence: you cannot `select_related` across it, and you must handle "identity deleted but employee row remains" (set null, keep payroll history) and "employee row deleted but membership remains" (deactivate the membership via an outbox event).

**Login and "switch company" flow (implementable today, no cookie-domain tricks)**
1. `app.paroll.ng/login` → authenticate against `platform.Identity` → create session on `app.paroll.ng` → render the list of `Membership` rows.
2. Click a company → `POST /switch/{slug}` → mint `signing.dumps({"slug": slug, "uid": identity.pk}, salt="switch")` with a 60-second `max_age` → `302 https://{slug}.paroll.ng/_session?t=<token>`.
3. Tenant host `_session` view validates the token, checks the membership is active for that host, calls `login()` **on the tenant host**, sets that host's own session cookie, then redirects to the dashboard. One-time token, single use (store a nonce in Redis with 60 s TTL to prevent replay).
4. Deep link with the wrong host (`acme.paroll.ng/payroll` while logged in only to `beta`) → 302 to `app.paroll.ng/login?next=…`.
5. Impersonation (support staff) is a `PlatformAuditLog` row + a 15-minute flag on the session, never a shared password, and the tenant's own audit log records "accessed by Paroll support: <ticket>".

This is deliberately *not* `SESSION_COOKIE_DOMAIN=".paroll.ng"`: that would let any tenant subdomain's server read any other's session, and it breaks the moment a customer uses a custom domain.

**Consequence you must accept: two sources of truth for "user"**
- Deleting an `Identity` does not delete `Employee` rows, and can't cascade. Write a `deprovision_identity` task that walks memberships and tombstones the tenant-side rows, driven by the platform DB (outbox), and log it. Same for plan downgrades: `PlanLimit` changes in the platform DB must be *pushed* to tenant DBs (or read live through a cached resolver) — never duplicated as editable per-tenant data.

### Gaps
- No source found on `AbstractBaseUser` + dynamic multi-DB with Django admin; the recommendation to run admin only on `platform` follows from the documented `auth`/`admin`/`contenttypes` coupling, but the actual admin UX for tenant data is an open design question (custom staff UI vs `using()`-parameterised `ModelAdmin`, documented in Django's multi-db page).
- Whether Paroll's existing `user.active_company` can be preserved as a "last used company" hint (cookie) rather than a DB column was not evaluated against the current codebase.
- NDPA 2023 lawful-basis / retention rules for payroll records (7-year retention typical for tax) not researched; affects whether `DROP DATABASE` at offboarding is even legal before retention expires — likely you must archive-then-drop.

---

## 8. Migrating 1 shared schema → N tenant databases

### Takeaway
**Freeze-and-copy, one company at a time, with a 5-minute window per tenant** — not dual-write. Dual-write across databases without 2PC is a correctness minefield, and 37signals' experience shows the *code* retro-fit (finding every implicit "only one customer lives here" assumption) is the long pole, not the data copy. Copy with `COPY (SELECT … WHERE company_id=$1) TO STDOUT` per table in FK-topological order, load with constraints deferred, then validate with counts + checksums + money totals before flipping the tenant's host.

### Cited Findings
- Notion's migration is the canonical description of the alternative (dual-write): they sharded by `workspace_id` into 480 logical shards over 32 databases and used a **double-write** migration to move live traffic — [Herding elephants: lessons learned from sharding Postgres at Notion](https://notion.com/blog/sharding-postgres-at-notion)
- Notion's re-shard (32 → 96 machines) was done with zero downtime, i.e. dual-write is a repeatable, tooled process *at their scale and staffing* — [The Great Re-shard](https://notion.com/blog/the-great-re-shard)
- 37signals' conversion (shared → per-tenant) produced a "long tail" of bugs: "there were a bunch of places where we were relying on this implicit assumption that we're connected to a database where all the data belongs to the same customer… we had to go in and find that… one big pull request, but there were a lot of very small changes", ~6 months total — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- The reverse direction (per-tenant → shared) is what Fizzy actually shipped, and the fix list was the mirror image: every query needed an explicit `account_id` — same source.
- Sentry split a single production Postgres primary along silo boundaries and documented it as a project requiring "minimal downtime" tooling — evidence that even *one* cut with a mature team is a project, and that doing it per-tenant is the tractable version — [Splitting production databases with minimal downtime](https://blog.sentry.io/splitting-production-databases-with-minimal-downtime)
- Per-tenant data extraction in a schema-shared world is a filtered `COPY`: PostgreSQL supports `COPY (query) TO STDOUT` (server-side, no temp file) — [PostgreSQL COPY docs](https://www.postgresql.org/docs/16/sql-copy.html) *(not re-fetched this session; verify syntax)*
- Constraint-free bulk load: `SET session_replication_role = replica` disables FK triggers for the session (superuser only); the safer alternative is `ALTER TABLE … ADD CONSTRAINT … NOT VALID` then `VALIDATE CONSTRAINT` — [PostgreSQL ALTER TABLE](https://www.postgresql.org/docs/16/sql-altertable.html) *(not re-fetched this session)*

### Inferences

**Prerequisites before touching data**
1. **Every tenant-scoped model already has `company_id`** (Paroll does — that's the whole point of `ActiveCompanyMiddleware`). Verify with a script: for each model in the tenant app set, assert `company_id` exists in `_meta.fields` (or is reachable via a documented parent). Any model without it is a shared/global model — decide its home explicitly.
2. **A `Tenant` row per existing company**, with `slug`, `db_name = f"t_{slug}"`, `status="pending_migration"`. Slug generation must be collision-safe and reserved-word-safe (`www`, `app`, `api`, `admin`, `status`, `mail`, `support`, `billing`).
3. **A template DB** (`template_tenant`) kept migrated by CI on every deploy. This is the single highest-leverage piece of infrastructure: every new tenant and every test environment clones it.
4. **A migration harness** that runs the same code path for "new signup" and "existing company" — otherwise you will have two provisioning implementations that drift.

**The copy pipeline (per tenant, idempotent, resumable)**

```bash
# 1) create an empty tenant DB from the migrated template
psql -d postgres -c 'CREATE DATABASE "t_acme" TEMPLATE template_tenant STRATEGY FILE_COPY'

# 2) dump one company's rows, table by table, parents first
pg_dump --data-only --no-owner --no-privileges \
        --table='public.employees' --table='public.payroll_runs' ... \
        --exclude-table='public.auth_*' --exclude-table='public.django_*' \
        paroll_shared | psql -d t_acme
# but pg_dump cannot filter rows -> use per-table COPY with a WHERE clause:

psql -d paroll_shared -c "\copy (SELECT * FROM employees WHERE company_id = 42 ORDER BY id) TO '/tmp/acme/employees.dat' WITH (FORMAT csv)"
psql -d t_acme       -c "\copy employees FROM '/tmp/acme/employees.dat' WITH (FORMAT csv)"
```

Order matters and must be derived, not hand-written: `python manage.py tenant_fk_order` walking `_meta.related_objects`/`foreign_keys` to emit a topological list. Cycles (self-FK `manager_id`, `parent_account_id`) are handled by loading with the FK column `NULL`, then a second `UPDATE … FROM` pass.

**Validation gates (all must pass before the tenant's host is switched)**
```sql
-- 1. row counts, per table, summed across tenants == source count
SELECT 'employees', count(*) FROM employees WHERE company_id = 42;
SELECT 'employees', count(*) FROM dblink('dbname=t_acme', 'SELECT count(*) FROM employees') AS t(n bigint);

-- 2. content checksum per table (order-independent, null-safe)
SELECT md5(string_agg(t::text, '' ORDER BY id)) FROM employees t WHERE company_id = 42;

-- 3. FK orphans (the only real integrity check you have, since FKs were deferred)
SELECT count(*) FROM payslips p
 LEFT JOIN payroll_runs r ON r.id = p.payroll_run_id
 WHERE r.id IS NULL;

-- 4. money invariant: every tenant must balance independently
SELECT company_id, sum(debit) - sum(credit) AS imbalance
  FROM journal_lines GROUP BY company_id HAVING sum(debit) <> sum(credit);
```
- Sequences must be re-set after a raw `COPY`: `SELECT setval(pg_get_serial_sequence('employees','id'), COALESCE(max(id),1)) FROM employees;` — forgetting this is the classic post-migration `duplicate key value violates unique constraint` at the tenant's first write.
- `ContentType`/`Permission` ids **will differ** between the shared DB and a fresh `template_tenant` (Django creates them at migrate time). Any table storing `content_type_id` (e.g. `auth_permission`, generic FKs, `django_admin_log`) must be **rebuilt, not copied** — Django's own docs warn that "their primary keys may not match across databases. This may result in data corruption or data loss" — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/).

**Why not dual-write (for Paroll specifically)**
- Dual-write needs a write path that can fail *half-way* (platform write OK, tenant write failed) with no 2PC and no distributed transaction in Django. Notion could afford it because every row has a shard key and a rebalancer; Paroll would be dual-writing into 400 *different databases*, each a separate connection, from the same request — which multiplies latency and failure modes by the number of tenants, not by 2.
- Dual-write also requires the *read* path to be cut over per tenant anyway, so it doesn't remove the freeze — it only shortens it. For a payroll app with a monthly peak, a 5-minute freeze at 2am is cheaper than a month of consistency bugs.
- **Do dual-write only if** a tenant refuses any downtime; then scope it to that tenant: shadow-write to `t_<slug>` with an outbox, compare nightly, cut over at the next payroll boundary.

**Cutover sequence (per tenant, ~5 min)**
1. Set tenant `status=freezing`; middleware returns 503 for that host only.
2. `pg_dump`/`COPY` the filtered data (2–4 min for a mid-size company).
3. Fix sequences, rebuild content types, run validation gates.
4. Flip `Tenant.db_name`, `status=active`; DNS/`Host` routing needs no change (same `acme.paroll.ng`).
5. Smoke test: login via global identity → membership resolves → open a payslip → run a payroll preview.
6. **Do not delete source rows.** Mark `company_id=42` as `migrated_at` and keep them read-only for 30 days.

**Rollback plan**
- Per-tenant rollback = flip `Tenant.db_name` back to the shared DB and `status=active`; the shared rows are still there (they were never deleted). This is the entire reason to freeze-and-copy rather than migrate-in-place.
- Global rollback = keep the shared DB as the system of record until *all* tenants pass 30 days; the platform DB's `Membership` table is the switch, not the code.
- Order of migration: **newest/smallest tenants first** (they have the least data and the most tolerance), then internal/test companies, then the largest customer. Never migrate the largest tenant first.

**Effort estimate (grounded)**
- 37signals: ~6 months for a team converting a Rails app to per-tenant DBs, most of it the code retro-fit and the long tail — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/). Paroll's shared schema already has `company_id` everywhere, which removes the hardest part of their reverse migration. Realistic: **6–10 engineer-weeks** for routing + provisioning + migration harness + storage/redis/celery tenancy, plus 2–3 weeks of hardening and a month of dual-running.

### Gaps
- No public source for "how long does a filtered `COPY` of a 50 GB company take on one VPS"; the 2–4 min figure is an estimate.
- Whether `session_replication_role=replica` is safe with Paroll's triggers (if any) was not checked against the codebase.
- Paystack/Flutterwave webhook idempotency semantics (retry schedule, event id stability) were not researched; the outbox design assumes a stable `event.id`.

---

## 9. Per-tenant config, caching, and versioned statutory data

### Takeaway
Statutory rates (PAYE bands, pension 8%/10%, NHF, NSITF, ITF, VAT) are **law, not tenant config** — version them globally with `effective_from`, never let a tenant edit them, and cache by `(rate_table, effective_date)` not by tenant. Plan limits and feature flags are also global (keyed by plan), read live from the platform DB through a 60-second cache. Only genuinely company-specific choices (pension PFA, state of residence, rounding rule, approval thresholds) live in the tenant DB.

### Cited Findings
- 37signals' cache-collision finding applies directly to any per-tenant cache: cache keys based on record id alone serve tenant A's fragment to tenant B — [Rails Multi-Tenancy](https://dev.37signals.com/rails-multi-tenancy/)
- Sentry's split of "globally shared data and services" (control) vs "organization data" (region) is the production pattern for exactly this: reference/shared data lives once, centrally — [Sentry architecture overview](https://develop.sentry.dev/application-architecture/overview/)
- Django's `allow_migrate(db, app_label, model_name)` is the mechanism to keep reference-data apps on exactly one database while tenant apps migrate everywhere — [Django 5.1: Multiple databases](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)

### Inferences

```python
# platform/models.py — global, append-only, never edited in place
class StatutoryRateVersion(models.Model):
    table = models.CharField(max_length=64)          # "paye_bands", "pension", "nhf", "vat", "nsitf"
    jurisdiction = models.CharField(max_length=8, default="NG")
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    payload = models.JSONField()                     # bands, rates, caps
    checksum = models.CharField(max_length=64)       # sha256 of payload, printed in payslip audit
    source_url = models.URLField(blank=True)         # FIRS / PenCom circular
    class Meta:
        constraints = [UniqueConstraint(fields=["table", "jurisdiction", "effective_from"],
                                        name="uniq_rate_version")]
```
- **Resolution rule**: a payroll run uses the version whose `[effective_from, effective_to)` contains the **run's pay date**, not `today`. Re-running a March payroll in July must use March's rates — so the payslip stores `rate_version_ids` (jsonb) alongside the numbers. This is the single most common payroll-audit failure.
- **Cache key**: `f"rates:{table}:{jurisdiction}:{pay_date}"` with a 1-hour TTL and a version counter for invalidation. Because the key contains no tenant, 500 tenants share one cached hit — the correct direction of sharing (reference data is identical for everyone).
- **Pushing to tenant DBs vs reading live**: prefer reading live from `platform` via a small resolver with an in-process LRU (Django cache) — one DB round trip per payroll run, not per payslip. Do *not* copy rate tables into 500 tenant DBs: a correction (e.g. a Finance Act amendment) would then require 500 migrations.
- **Tenant settings** (tenant DB): `pension_pfa`, `state_of_residence` (PAYE is state-administered in Nigeria, so this materially changes the computation), `paye_remittance_state`, `rounding_rule`, `approval_threshold_ngn`, `fiscal_year_start`. These are legitimately per-tenant; they get `updated_at` + `updated_by_id` and a row in the tenant audit log.
- **Plan limits** (global, keyed by plan): `max_employees`, `max_payroll_runs_per_month`, `max_documents_gb`, `features = {“multi_currency”, “inventory”, “api_access”}`. Enforce at the service layer with a cached `plan_for(tenant)` (60 s), and surface a hard 402 rather than silently truncating. Because plans live in the platform DB and counts live in the tenant DB, enforcement is a cross-DB read: cache `count` per tenant with a short TTL, and reconcile on the billing webhook.
- **Feature flags**: `Tenant.feature_overrides` (jsonb, platform DB) resolved as `flag = override if present else plan_default`. Never store flags in the tenant DB — you'd have to fan out on every rollout, which is exactly the mistake that makes per-tenant DBs feel expensive.
- **What must never be per-tenant**: VAT rate, PAYE bands, pension contribution rates, minimum wage, leave entitlement minimums. If a tenant asks to change them, the answer is "that's a compliance bug, not a setting".

### Gaps
- Actual Nigerian statutory parameters for 2025/2026 (PAYE consolidated relief allowance changes under the 2024/2025 Finance Acts, pension base, NHF) were not researched here — the *architecture* above is independent of the values, but the schema must tolerate the tax-band restructuring that recent Finance Acts have introduced (variable number of bands, not a fixed 6).
- No source found on `django-celery-beat` per-tenant schedules; if tenants get user-defined recurring jobs (e.g. "run payroll on the 25th"), each `PeriodicTask` must carry `tenant_slug` and a beat scheduler that fans out — flagged as an unsolved design point.

---

## 10. Cross-cutting implementation checklist (what "done" looks like)

### Takeaway
Ten things must be true before the first paying tenant is provisioned. Anything less and you have a demo, not a multi-tenant product.

### Inferences (design checklist — each item maps to a section above)
1. **Router fails loudly.** `default` is `{}`; tenant models raise without context. Write a test that calls `Employee.objects.all()` outside a tenant context and asserts it raises.
2. **Two databases, one compose file.** `db` (PG16) + `pgbouncer` + `minio` + `redis-broker` + `redis-cache` + `web`/`daphne`/`celery-worker`/`celery-beat`. `db` port bound to `127.0.0.1` only; apps talk to PgBouncer.
3. **`max_db_connections = 4`, `server_idle_timeout = 60`.** Without these, 500 tenants will exhaust 300 connections on the first busy morning.
4. **`CONN_MAX_AGE = 0` on tenant aliases; no `OPTIONS["pool"]` on them.** One pool per alias per process is a footgun at 500 aliases.
5. **Template DB, migrated by CI.** `template_tenant` is rebuilt on every deploy; provisioning is `CREATE DATABASE … TEMPLATE … STRATEGY FILE_COPY`.
6. **Provisioning is a state machine with an advisory lock**, driven by a verified payment webhook, idempotent at every step, and refuses to mark a tenant `active` until a smoke test (login + one DB read + one object write) has passed.
7. **Wildcard cert + wildcard DNS**, `ALLOWED_HOSTS=[".paroll.ng"]`, `CSRF_TRUSTED_ORIGINS=["https://*.paroll.ng"]`, per-host session cookies, one-time signed switch token.
8. **Redis: prefixes, not DB numbers.** Cache version-bump invalidation, tenant-prefixed Channels groups, `global_keyprefix` for Celery, tenant in every rate-limit and lock key.
9. **Bucket per tenant, storage constructed per tenant**, slug in the object key as second belt, 5-minute presigned URLs.
10. **Per-tenant restore and per-tenant export are tested**, not theoretical: `pg_dump -Fc t_acme | pg_restore` into a scratch DB, and `mc mirror paroll-acme` into a zip, both on a cron with alerts on failure.

### Gaps
- End-to-end provisioning time on the target VPS (payment webhook → tenant `active`) was not measured; the estimate (10–20 s, dominated by webhook latency and the smoke test, not by `CREATE DATABASE`) is unverified.
- Whether Paroll's 500-tenant target will need `pgBackRest` (WAL archiving, PITR for all DBs in one chain) vs nightly per-tenant `pg_dump` was not evaluated against backup storage available on the VPS; per-tenant `pg_dump` at 500 tenants is 500 sequential dumps and will not finish in a night without parallelism.
