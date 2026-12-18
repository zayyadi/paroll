# Running 100+ isolated tenant databases and services on a single VPS with Docker — the operations manual

Scope assumption (from project context, not researched): one VPS, docker-compose, Postgres 16 (single cluster, N logical databases), Redis 7, Django 5.1, Celery, Caddy or nginx in front. Target: ≥500 tenants without leaving the box. All numbers below are for one box in the **16 vCPU / 32 GB / 320-640 GB NVMe** class unless stated.

---

## Q1. Capacity math: how many databases, how many connections, what shared_buffers/work_mem/max_connections actually cost

### Takeaway
Database count is nearly free (a logical DB costs ~8 MB of catalog + its data); **connections are the binding constraint**. 500 databases in one Postgres 16 cluster is routine; 500 *simultaneously open* backends is not. The design must be "500 DBs, ~40-120 server-side connections at peak", achieved with PgBouncer in transaction mode plus lazy per-tenant pools.

### Cited Findings
- `CREATE DATABASE` copies `template1`, "consuming roughly 8 MB" per logical database; every logical DB carries its own system catalog, multiplying storage and catalog maintenance overhead. Also: "connection pooling becomes a problem immediately, as PgBouncer pools are calculated per-database and will quickly exceed your `max_connections` limit. Connection limits are the primary issue with database-per-tenant multi-tenancy." And: database-per-tenant "likely won't scale beyond a few hundred tenants" *if* pooling is not solved — [PlanetScale: Approaches to tenancy in Postgres](https://planetscale.com/blog/approaches-to-tenancy-in-postgres)
- Every database in a cluster shares one postmaster, one `shared_buffers`, one WAL stream, one `max_connections` budget, and one major version; `ALTER DATABASE/ROLE ... SET` only layers overrides on top of cluster-wide settings; `pg_upgrade` moves every database together, so no per-tenant major version inside one cluster — [PostgreSQL Cluster — SME Cookbook](https://postgresql.codeguides.io/installation-cluster-basics/the-postgresql-cluster/)
- Per-database isolation does not isolate resources: "a runaway batch job in one service can still fill the WAL, evict hot pages from the buffer cache or use up the connection slots its neighbours need" — [OneEnv: Database per Service on PostgreSQL](https://blog.oneenv.io/articles/database-per-service-on-postgresql-schemas-roles-and-limits)
- `max_connections` is cluster-wide and every database/role competes for the same backend slots — same source as above, plus [PostgreSQL 16 Resource Consumption](https://www.postgresql.org/docs/16/runtime-config-resource.html)
- `shared_buffers` default is 128 MB and is the main shared-memory knob; typical guidance is 25% of RAM — [PostgreSQL 16 Resource Consumption](https://www.postgresql.org/docs/16/runtime-config-resource.html)
- `work_mem` is **per sort/hash operation, not per connection** — a single query with 3 hash joins and a sort can use 4× `work_mem`; it is therefore wrong to size it as `work_mem × max_connections` and expect that to be the ceiling — [pganalyze: The surprising logic of the Postgres work_mem setting](https://pganalyze.com/blog/5mins-postgres-work-mem-tuning)
- Idle backends are not free: "Each idle connection uses approximately 2 MB to 3 MB of shared memory" — [Google Cloud SQL: memory usage best practices](https://docs.cloud.google.com/sql/docs/postgres/manage-memory-usage-best-practices); community measurement puts a loaded backend at "roughly 10 MB" — [Postgres Facebook group discussion](https://www.facebook.com/groups/postgres/posts/3892984474116101/). Both agree the direction: tens of MB per active backend under load.
- A misconfiguration example with real numbers: `work_mem=16MB` × `max_connections=1000` = 40 GB of potential sort memory, and the tool's own advice was "PostgreSQL is not going to scale with 1000 concurrent connections" — [Memory Matters in PostgreSQL](https://demirhuseyinn-94.medium.com/memory-matters-in-postgresql-configuring-max-connections-and-work-mem-effectively-19045fa5d548)
- PgBouncer's transaction mode gives "10 times or more active client-connection to server-connection ratio" for typical workloads — [Heroku: PgBouncer configuration and best practices](https://devcenter.heroku.com/articles/best-practices-pgbouncer-configuration)
- PgBouncer pools are per `(database, user)` pair; `max_db_connections` caps server connections **per database regardless of user** — [PgBouncer config reference](https://www.pgbouncer.org/config.html)
- PgBouncer supports a wildcard database entry (`* = host=...`), so you do **not** need one config line per tenant DB — [PgBouncer config reference](https://www.pgbouncer.org/config.html)
- Transaction-mode caveats: session state must be set with `SET LOCAL`; temp tables must be created/used/dropped in one transaction; `options` startup parameter cannot be passed through — [Heroku PgBouncer best practices](https://devcenter.heroku.com/articles/best-practices-pgbouncer-configuration)
- Prepared statements in transaction mode: supported since PgBouncer 1.21 via `max_prepared_statements`, but only for **protocol-level** prepares (libpq `PQprepare`, i.e. psycopg3's auto-prepare) and client-side `DEALLOCATE` is broken before PG 17 — [Crunchy Data](https://www.crunchydata.com/blog/prepared-statements-in-transaction-mode-for-pgbouncer); [pganalyze](https://pganalyze.com/blog/5mins-postgres-pgbouncer-prepared-statements-transaction-mode)
- Django 5.1 ships native psycopg3 connection pooling (`OPTIONS["pool"]`), positioned as the replacement for `CONN_MAX_AGE` — [Django 5.1 database notes](https://docs.djangoproject.com/en/5.1/ref/databases/); [blueshoe: PgBouncer vs Django 5.1](https://www.blueshoe.io/blog/database-connection-pooling-with-django/)
- With PgBouncer in front, the Django-native choice is `CONN_MAX_AGE=0` ("let PgBouncer manage pooling") — [Django forum thread, Oct 2025](https://forum.djangoproject.com/t/configure-pgbouncer-with-django/43161). Django's persistent connections hold one connection **per database alias per worker process**, which with DB-per-tenant means every alias a worker has ever touched stays pinned.

### Inferences (arithmetic for the target box)
- **Sizing budget, 32 GB / 16 vCPU:** `shared_buffers=8GB`, `effective_cache_size=24GB`, `work_mem=16MB`, `maintenance_work_mem=1GB`, `max_connections=300`, `max_wal_size=8GB`, `checkpoint_timeout=15min`. Rationale: 8 GB shared buffers leaves ~20 GB for backends + page cache; 300 connections × ~10 MB RSS ≈ 3 GB, which fits, but 300 *active* backends on 16 vCPU would context-switch badly — real ceiling is ~2-4× vCPU active = 32-64.
- **Database count:** 500 DBs × 8 MB template overhead = **4 GB baseline** before any tenant data. Catalog/autovacuum overhead is real but small; `pg_database_size()` stays honest. 500 is fine; 2000 on one cluster starts to hurt in `pg_dump` fleet runtime, autovacuum scheduling, and backup blast radius, not in steady-state throughput.
- **Connection math that makes it work:** naive design: 500 tenants × pool of 20 = 10 000 server connections → dead. Actual design: PgBouncer `default_pool_size=4`, `max_db_connections=4`, `server_idle_timeout=60`. Pools are **lazy** — a server connection exists only while a tenant is actively querying. With 500 tenants and 5-10% concurrency at peak (25-50 active DBs) you need **100-200** server connections at peak, well under `max_connections=300`. This is the single most important number in the whole document.
- **Why 500 connections is not fine even though 500 DBs is:** each backend is a forked process (RSS), each takes a slot in the cluster-wide `max_connections` budget, each needs its own kernel stack/TCP buffer, and the scheduler thrashes once active backends exceed a few × cores. 500 idle-ish backends ≈ 2.5-5 GB RAM doing nothing plus a hard cap you can never raise past ~500 without hurting everything. Connections are a *scarce shared resource*; databases are nearly free metadata.
- **Per-tenant connection budget by plan:** free trial = 2, standard = 4, enterprise/bulk-import = 8-12 (or a dedicated cluster, see Q1 alternative). Enforce in PgBouncer per-database config only for the big tenants; global `max_db_connections=4` covers the rest.
- **Django specifics:** never let `CONN_MAX_AGE>0` on tenant aliases. With gunicorn 3 workers × threads and dynamic aliases, `CONN_MAX_AGE=600` means every tenant touched stays pinned per worker forever → 3 × 500 connections. Use `CONN_MAX_AGE=0`, `CONN_HEALTH_CHECKS=True`, and PgBouncer for reuse. Do not also enable Django 5.1 `OPTIONS["pool"]` — two poolers stacked gives you 500 mini-pools with unseen connection counts.
- **psycopg3 gotcha:** psycopg3 auto-prepares after 5 executions by default (`prepare_threshold=5`). Through transaction-mode PgBouncer this either errors or silently bloats server-side statements. Set `"OPTIONS": {"prepare_threshold": None}` in the tenant alias, *or* run PgBouncer ≥1.21 with `max_prepared_statements=100` and keep `prepare_threshold=5`. Pick one; mixing is the failure mode.
- **Django alias mechanics:** `connections.databases[alias] = {...}` then `connections.ensure_defaults(alias)` works, and `connections[alias]` will open lazily; the alias must be removed (or the connection closed) at request end or thread-local state leaks across requests in the gunicorn worker. `ATOMIC_REQUESTS=False` and autocommit on, otherwise you hold a transaction (and thus a server connection) for the whole request and defeat transaction pooling.

### Config snippets

Postgres (compose `command:` — flags override `postgresql.conf`, survives image upgrades):
```yaml
  db:
    image: postgres:16-alpine
    shm_size: 2gb                    # default 64MB /dev/shm breaks parallel workers
    command: >
      postgres
      -c shared_buffers=8GB -c effective_cache_size=24GB
      -c work_mem=16MB -c maintenance_work_mem=1GB
      -c max_connections=300 -c superuser_reserved_connections=5
      -c wal_level=replica -c max_wal_size=8GB -c checkpoint_timeout=15min
      -c random_page_cost=1.1 -c effective_io_concurrency=200
      -c shared_preload_libraries=pg_stat_statements
      -c track_io_timing=on
      -c statement_timeout=30s -c idle_in_transaction_session_timeout=60s
      -c log_min_duration_statement=1000
      -c log_line_prefix='%m [%p] %q%u@%d '
      -c log_checkpoints=on -c log_autovacuum_min_duration=0
```

PgBouncer service + wildcard database (one line covers all 500 tenants):
```ini
; /etc/pgbouncer/pgbouncer.ini
[databases]
* = host=db port=5432

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = scram-sha-256
auth_user = pgbouncer_auth
auth_query = SELECT usename, passwd FROM pg_shadow WHERE usename=$1
pool_mode = transaction
max_client_conn = 3000
default_pool_size = 4
min_pool_size = 0
reserve_pool_size = 2
max_db_connections = 4
server_idle_timeout = 60
server_lifetime = 3600
query_wait_timeout = 30
client_idle_timeout = 300
idle_transaction_timeout = 60
max_prepared_statements = 100
ignore_startup_parameters = extra_float_digits,options
```
```sql
-- bootstrap (superuser, once)
CREATE ROLE pgbouncer_auth LOGIN PASSWORD '...';
GRANT SELECT ON pg_shadow TO pgbouncer_auth;   -- or use a SECURITY DEFINER fn
```
Operational verbs you will use constantly: `SHOW POOLS;`, `SHOW DATABASES;`, `SHOW CLIENTS;`, `PAUSE <db>;` / `RESUME <db>;` (drain one tenant for a risky migration), `KILL <db>;` (kick everyone off one tenant), `RECONNECT;` — [PgBouncer usage](https://www.pgbouncer.org/usage.html).

Per-tenant Django alias (middleware, tenant already resolved from subdomain):
```python
from django.db import connections

def bind_tenant(tenant):
    alias = f"t{tenant.pk}"
    if alias not in connections.databases:
        connections.databases[alias] = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": tenant.db_name, "USER": tenant.db_user, "PASSWORD": tenant.db_password,
            "HOST": "pgbouncer", "PORT": 6432,
            "CONN_MAX_AGE": 0, "CONN_HEALTH_CHECKS": True,
            "ATOMIC_REQUESTS": False, "AUTOCOMMIT": True,
            "OPTIONS": {"prepare_threshold": None, "connect_timeout": 5},
            "TIME_ZONE": None,
        }
        connections.ensure_defaults(alias)
        connections[alias].close()      # force the settings to register, open lazily
    tenant_alias.set(alias)
```
`statement_timeout` belongs in `ALTER ROLE`, not in libpq `options` (PgBouncer rejects `options` unless you whitelist it in `ignore_startup_parameters`).

### Alternative: one Postgres cluster with many DBs vs one container per tenant
- **Shared cluster (recommended default):** 500 tenants, one `postgres` container, ~8 GB shared buffers serving everyone's hot pages, one backup pipeline, one upgrade. Failure domain = everyone. Per-tenant restore via `pg_dump`. PITR is cluster-wide (Q4).
- **Container-per-tenant (viable only for a handful):** each `postgres` container has its own postmaster, WAL, `max_connections`, version, and PITR timeline. Cost: idle postmaster ≈ 40-60 MB RSS + `shared_buffers` you cannot share. Even at `shared_buffers=128MB` that is ~200 MB each → **~100 tenants max on 32 GB with nothing left for the app**. Also 100 postmasters = 100 autovacuum launchers, 100 backup stanzas, 100 `pg_upgrade` runs.
- **Recommended hybrid:** shared cluster for the long tail (all self-serve tenants), a **dedicated cluster container on a different port** (`5433`, own volume) for the 3-10 enterprise/regulated tenants who pay for it or who are noisy. Same VPS, same docker-compose, two stanzas in pgBackRest. This gives you a per-tenant PITR story you can sell, without 500 postmasters. [EDB's classic analysis](https://www.enterprisedb.com/blog/when-use-multiple-clusters-databases-or-schemas) makes the same trade: more data containers → better sharing of `shared_buffers` and log shipping, worse blast radius.
- Postgres itself is *not* designed for per-tenant clusters at this density; the CloudNativePG maintainers are blunt: "if one database goes down, all of them will go down... we strongly recommend one database per cluster" — correct advice at 10s of tenants, economically impossible at 500 on one VPS — [cloudnative-pg discussion #2357](https://github.com/cloudnative-pg/cloudnative-pg/discussions/2357).

### Gaps
- No primary source found quantifying Postgres throughput degradation vs. concurrent-backend count on 16 vCPU; the "2-4× vCPU active backends" rule is practitioner folklore, not a benchmark I could cite. Benchmark it yourself with `pgbench -c 8/32/64/128 -j 8 -T 60`.
- No source for the exact RSS of an idle PG16 backend; the 2-10 MB range comes from cloud vendor docs and community posts, not a controlled measurement.

---

## Q2. Noisy-neighbour control: CPU, memory, IO, query timeouts, rate limits, Celery fairness, storage quotas

### Takeaway
Postgres gives you **no per-database CPU or IO limits** — only per-role/per-database *setting* overrides (`statement_timeout`, `work_mem`, `temp_file_limit`) and after-the-fact cancellation. So the real defence is three layers: hard cgroup limits per *service* (not per tenant), per-tenant query budgets enforced by Postgres settings on the tenant role, and request/task-level fairness in Django/Celery.

### Cited Findings
- Docker: "By default, a container has no resource constraints and can use as much of a given resource as the host's kernel scheduler allows" — CPU via `--cpus` (CFS quota), memory via `--memory`, block IO via `--blkio-weight`/`blkio_config`, plus `pids_limit` — [Docker resource constraints](https://docs.docker.com/engine/containers/resource_constraints/); compose keys `mem_limit`, `cpus`, `pids_limit`, `blkio_config` are documented in the [Compose services reference](https://docs.docker.com/reference/compose-file/services/) and [container spec](https://docs.docker.com/reference/compose-file/container-spec/)
- Compose `deploy.resources.limits` is honoured by `docker compose up` in v2 (non-swarm) — [Docker docs / compose issue #5803 discussion](https://github.com/docker/compose/issues/5803)
- `work_mem`, `temp_file_limit`, `statement_timeout`, `idle_in_transaction_session_timeout` are all GUCs settable per role/database via `ALTER ROLE ... SET` / `ALTER DATABASE ... SET` — [PG16 Resource Consumption](https://www.postgresql.org/docs/16/runtime-config-resource.html); [ALTER ROLE](https://www.postgresql.org/docs/16/sql-alterrole.html); [ALTER DATABASE](https://www.postgresql.org/docs/16/sql-alterdatabase.html)
- Caddy has an official `rate_limit` handler with per-key zones ("`{http.request.host}` will create one rate limiter for each different client IP" — i.e. key can be any placeholder, including the Host header = the tenant subdomain) — [Caddy rate_limit module](https://caddyserver.com/docs/modules/http.handlers.rate_limit); the widely used implementation is [mholt/caddy-ratelimit](https://github.com/mholt/caddy-ratelimit) with fixed/sliding window and distributed (Redis) mode
- Celery: "If you have many tasks with a long duration you want the multiplier value to be one: meaning it'll only reserve one task per worker process at a time" — [Celery Optimizing guide](https://docs.celeryq.dev/en/stable/userguide/optimizing.html). Default `worker_prefetch_multiplier=4` means a worker reserves 4×concurrency tasks and a burst from one tenant starves everyone else.
- Celery does not guarantee fairness across multiple queues consumed by one worker — long-standing open issue — [celery#2192](https://github.com/celery/celery/issues/2192); practitioner write-up on routing + prefetch as the fix — [Vinta: Celery prefetch and routing](https://vintasoftware.com/blog/dealing-resource-consuming-tasks-celery)
- The general critique that Celery's defaults make tail latency unpredictable under multi-tenant load — [Hatchet: The problems with Celery](https://hatchet.run/blog/problems-with-celery)

### Per-tenant guardrails (concrete settings)

Provisioning sets an entire risk profile per tenant in one transaction:
```sql
CREATE ROLE t_7f3a LOGIN PASSWORD '...' IN ROLE tenant_app;
ALTER ROLE t_7f3a SET statement_timeout = '15s';            -- web requests
ALTER ROLE t_7f3a SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE t_7f3a SET work_mem = '8MB';
ALTER ROLE t_7f3a SET temp_file_limit = '2GB';              -- stops one giant sort filling the disk
ALTER ROLE t_7f3a SET lock_timeout = '3s';
ALTER ROLE t_7f3a SET default_transaction_read_only = off;
ALTER DATABASE t_7f3a_db SET statement_timeout = '15s';
REVOKE ALL ON DATABASE t_7f3a_db FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE t_7f3a_db TO t_7f3a;
```
For the reporting/export role (payroll reports, year-end, Excel exports) use a *separate* role with `statement_timeout='300s'` and `work_mem='128MB'`, and route those queries through it. That keeps a 4-minute PAYE reconciliation report from either timing out or being allowed on the interactive path.

Runaway-query killer (cron every minute) — Postgres' only per-tenant enforcement mechanism:
```sql
-- cancel anything over the tenant's budget that is still running
SELECT pg_cancel_backend(pid)
FROM pg_stat_activity
WHERE state = 'active'
  AND now() - query_start > interval '60 seconds'
  AND usename LIKE 't\_%'
  AND application_name <> 'migrate';
-- and in-transaction idlers
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE state LIKE 'idle in transaction%'
  AND now() - state_change > interval '5 minutes';
```

Docker limits (service-level; per-tenant cgroups are not practical because 500 tenants share 6 containers):
```yaml
  celery-worker-bulk:            # big reports / imports / PDF generation
    mem_limit: 6g
    cpus: 4.0
    pids_limit: 512
    blkio_config:
      weight: 300                # relative to postgres=1000
      device_read_bps: [{path: /dev/nvme0n1, rate: "200mb"}]
      device_write_bps: [{path: /dev/nvme0n1, rate: "100mb"}]
    command: celery -A core worker -Q bulk -c 2 --prefetch-multiplier=1 --max-tasks-per-child=20
    stop_grace_period: 120s
    logging: { driver: json-file, options: { max-size: "20m", max-file: "3" } }

  db:
    mem_limit: 20g               # above shared_buffers+connections, so OOM kills the app not PG
    cpus: 8.0
    shm_size: 2gb
```
Give Postgres the most `blkio weight` (1000), Celery the least. `--max-tasks-per-child` on workers is the cheapest memory-leak defence in a 500-tenant fleet: one tenant's 200 MB PDF job cannot accumulate.

Caddy per-tenant + per-IP limits:
```
*.paroll.ng {
    @api path /api/*
    rate_limit @api {
        zone tenant_api {
            key {http.request.host}     # one bucket per tenant subdomain
            events 600
            window 1m
        }
        zone client_api {
            key {remote_host}           # one bucket per client IP
            events 120
            window 1m
        }
    }
    reverse_proxy web:8000
}
```
Keying on `{http.request.host}` means one abusive tenant cannot consume another tenant's budget — but it also means a tenant with 200 employees behind one office NAT is limited *per IP* if you use `client_api` on authenticated endpoints. Only rate-limit login/OTP/signup/password-reset by IP; rate-limit authenticated API by tenant.

Django-side per-tenant throttles (DRF, already in stack) for object creation and exports; plus a per-tenant "expensive endpoint" semaphore in Redis (`SETNX t:<id>:export 1 EX 300`) so a tenant can run one big export at a time.

Celery fairness, concretely:
- Queues: `critical`, `default`, `bulk` — **priority by work type, not by tenant**, because 500 queues × 500 workers is impossible. Route by task class, and rate-limit big tenants *into* the bulk queue.
- `worker_prefetch_multiplier=1` + `task_acks_late=True` + `worker_max_tasks_per_child=50`. Ack-late means a killed worker re-delivers instead of losing payroll emails.
- Beat fan-out is the sneakiest noisy-neighbour: 500 tenants all scheduled at `00:00` for "daily payroll reminders" is a thundering herd. Give each tenant a stable random minute: `minute = crc32(slug) % 60` when creating the `PeriodicTask`.
- For your top ~5 tenants (or anyone with >200 employees and imports), give them a **dedicated queue + dedicated worker container** (`-Q t_<slug>`) and a routing rule. Cost: ~150-300 MB RAM and one container each; worth it for the tenants who generate the incidents.
- Redis: logical DB indexes cap at 16 by default (`CONFIG GET databases`), so per-tenant Redis DBs are impossible past 16. Use **key prefix** `t:<uuid>:*` in one DB, and set `maxmemory-policy noeviction` for the broker keyspace (never silently drop a queued payroll task); alert at 80% `used_memory`. For the big tenants, a second Redis container gives real isolation.

Media/storage quotas: shared volume, per-tenant prefix `/srv/paroll/media/<uuid>/`. Enforce nightly:
```bash
du -sb /srv/paroll/media/* | awk '{print $1, $2}' > /var/lib/paroll/media_usage.txt
# then UPDATE tenant SET storage_bytes=... ; alert if > plan_quota*0.9
```
Hard enforcement on the upload path (check `storage_bytes` before accepting a file) is enough for 500 tenants; if you want kernel-level quotas, put media on an **XFS** volume and use project quotas per tenant directory (`xfs_quota -x -c 'project -s -p /srv/media/<uuid> 1001'`, `bhard`), which is the only cheap per-directory hard quota on Linux.

### Inferences
- The realistic noisy-neighbour incidents in this architecture, ranked: (1) a Celery worker eating all RAM → OOM killer kills Postgres; (2) a missing index on a tenant's 3-year payroll history → one `SELECT` saturates NVMe and every other tenant's p99 spikes; (3) disk full from `pg_dump`/media/logs; (4) connection exhaustion from a stuck tenant loop. Notice that 1, 3, 4 are *service*-level failures, not tenant-level — which is why per-tenant cgroups are the wrong tool here and per-service limits + query budgets are the right one.
- `temp_file_limit` is the single highest-leverage per-tenant guard: without it, one `ORDER BY` over 5 years of payslips writes tens of GB to `/var/lib/postgresql/data` and takes the whole cluster down.
- Expect ~5% of tenants to generate 80% of load. Identify them from `pg_stat_statements` grouped by `dbid` and put them on the dedicated-cluster path (Q1) before they cause an incident, not after.

### Gaps
- No source found for per-database CPU/IO throttling in stock Postgres 16 (there is none; `pg_stat_statements` + cancellation is the ceiling). Cgroup v2 `io.max` on a *file* basis per database is not practical in one postmaster. Confirmed absence, not a research gap per se, but worth stating explicitly to the implementer.
- No benchmark found for PgBouncer `max_db_connections=4` behaviour with 500 distinct databases under load; must be load-tested (`pgbench` with 500 database names, 50 concurrent clients).

---

## Q3. Fleet migrations, version drift, and testing releases against real tenant data

### Takeaway
Treat migrations as a **two-phase, per-tenant, canary-first batch job with strict timeouts**, not as `migrate` in a container entrypoint. Track `(app_version, schema_version)` per tenant in a control-plane table, make every schema change expand/contract across two releases, and provision new tenants from a **pre-migrated `template_tenant` database** so signup is O(1) instead of a 3-minute migration run.

### Cited Findings
- A database-per-tenant design gives "Independent migrations. Each service runs its own migrations with its own role, against objects no one else references" — the mechanical enabler for per-tenant rollout — [OneEnv](https://blog.oneenv.io/articles/database-per-service-on-postgresql-schemas-roles-and-limits)
- Migrations and upgrades "become complex" when many tenants share an instance; this is the accepted cost of the silo model — [Neon multitenancy guide](https://github.com/neondatabase/website/blob/main/content/docs/guides/multitenancy.md)
- A major-version upgrade moves *all* databases at once (`pg_upgrade`), so all tenants share one upgrade window whether ready or not — [SME Cookbook](https://postgresql.codeguides.io/installation-cluster-basics/the-postgresql-cluster/)
- Django's multi-database support: one alias per database, `manage.py migrate --database=alias`, routers for read/write direction — [Django multi-database docs](https://docs.djangoproject.com/en/5.1/topics/db/multi-db/)
- `ALTER DATABASE ... ALLOW_CONNECTIONS false` (superuser) blocks *new* connections without dropping existing ones — useful to freeze a tenant during a migration — [ALTER DATABASE](https://www.postgresql.org/docs/16/sql-alterdatabase.html)
- `pg_advisory_lock` / `pg_try_advisory_lock` are session-level locks usable as a fleet-wide migration mutex — [PG16 explicit locking](https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS)
- Postgres DDL is transactional, but `CREATE INDEX CONCURRENTLY` and `ALTER TYPE ... ADD VALUE` (pre-12) cannot run inside a transaction block; Django requires `atomic = False` on such migrations — [Django migration operations](https://docs.djangoproject.com/en/5.1/ref/migration-operations/)

### The fleet migration command
```python
# company/management/commands/migrate_fleet.py
import time, random
from django.core.management import call_command
from django.db import connections
from company.models import Tenant

def migrate_one(t: Tenant, release: str):
    alias = t.alias
    conn = connections[alias]
    with conn.cursor() as c:
        c.execute("SET lock_timeout = '3s'")       # fail fast, don't queue behind a report
        c.execute("SET statement_timeout = '0'")   # DDL may legitimately be slow
        c.execute("SELECT pg_try_advisory_lock(hashtext('migrate:'||%s))", [alias])
        if not c.fetchone()[0]:
            raise RuntimeError("already migrating")
    call_command("migrate", database=alias, interactive=False, verbosity=1)
    t.schema_version = release
    t.migrated_at = timezone.now()
    t.save(update_fields=["schema_version", "migrated_at"])

class Command(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--release", required=True)
        p.add_argument("--canary", default=None)     # one internal tenant slug
        p.add_argument("--batch", type=int, default=10)
        p.add_argument("--sleep", type=float, default=2.0)
        p.add_argument("--only", default=None)       # resume a failed run
        p.add_argument("--dry-run", action="store_true")

    def handle(self, *a, **o):
        qs = Tenant.objects.filter(status="active", schema_version__lt=o["release"])
        if o["canary"]:
            first = qs.filter(slug=o["canary"])
            for t in first: migrate_one(t, o["release"]); ...
        for i, t in enumerate(qs.order_by("last_migrated_at", "pk").iterator()):
            migrate_one(t, o["release"])
            if i % o["batch"] == 0:
                time.sleep(o["sleep"])                # let autovacuum / checkpoints breathe
```
Run it as a **separate one-shot container** (`docker compose run --rm web python manage.py migrate_fleet --release 2026.12.1`), never in `entrypoint.sh`. Log per-tenant success/failure into `tenant_migration_log(tenant_id, release, started, finished, ok, error)`.

Rollout order that actually works:
1. **Drill DB** = a restored copy of a real tenant (Q3 last part). Migrate it. Run the smoke suite.
2. **Canary** = your own demo tenant + the most patient customer. Wait 24 h.
3. **Batches of 10-25** with 2 s gaps. Stop the whole run on the first failure (do not "continue on error" — you lose the property that all tenants are on either N or N+1).
4. **Tail** = tenants with manual SQL fixes / huge data; handle individually and record why.

Rules that prevent 3 a.m. incidents:
- **Never** add a `NOT NULL` column without a default in the same release as the code that writes it (PG11+ makes adding a column with a constant default metadata-only, so this is cheap — but backfilling 3 years of payslips is not).
- **Never** rename or drop a column in release N. Add new → dual-write → backfill → switch reads → drop in N+2. Expand/contract, three releases.
- **`CREATE INDEX CONCURRENTLY`** for any table over ~50k rows (`atomic = False`, `AddIndexConcurrently` from `django.contrib.postgres.operations`); an `ACCESS EXCLUSIVE` index build on `payroll_payslip` blocks that tenant's payroll run and, because `lock_timeout=3s` on the web role, turns into a fast 500 rather than a hang.
- **Backfill in batches inside the tenant's own DB**, not in a Django migration, if the table is big:
```sql
UPDATE payroll_payslip SET tax_basis = 'gross'
WHERE id IN (SELECT id FROM payroll_payslip WHERE tax_basis IS NULL LIMIT 5000);
-- repeat until 0 rows; sleep 100ms between batches; run from Celery, not the migration
```
- **Block login during a breaking upgrade**: `tenant.status='upgrading'` → middleware returns a 503 maintenance page for that subdomain only, plus `ALTER DATABASE ... ALLOW_CONNECTIONS false` for belt-and-braces, plus `pgbouncer KILL <db>`. Unblock on success. Window: seconds, not minutes, because migrations are per-DB and small.
- **Rollback**: for a code release, redeploy the previous image tag (old code must still work against the migrated schema — that is what expand/contract buys). For a *data* mistake, per-tenant restore (Q4) is the only real rollback; a schema migration has no down-migration you can trust at 500 DBs.

### Version drift model
Control-plane columns: `app_version` (image tag that last served this tenant successfully), `schema_version` (release id written by `migrate_fleet`), `flags` (JSONB per plan). Enforce in middleware:
```python
REQUIRED = settings.RELEASE_ID
if tenant.schema_version != REQUIRED:
    if tenant.app_version == REQUIRED:      # code new, DB old -> normal mid-rollout
        return maintenance_response("Upgrading your workspace, ~2 minutes")
    # DB newer than code -> the dangerous case (rolled-back deploy)
    logger.critical("schema_ahead", tenant=tenant.slug, db=tenant.schema_version, code=REQUIRED)
    return maintenance_response("We're finishing an update")
```
That second branch is the one people forget: you deploy image N+1, migrate 200 tenants, then roll back the image. Those 200 DBs now have columns the old code does not know about. With expand/contract the old code still works; without it you have a fleet split-brain. Nightly drift job: `SELECT MAX(applied) FROM django_migrations` per DB vs. the release manifest, alert on mismatch.

Feature flags per plan live in the control plane (not in tenant DBs), read once per request into `request.tenant_flags`; this lets you ship a feature to 5 tenants without a schema change, which is the cheapest way to avoid a risky global migration.

### Testing a release against a real tenant DB (anonymised)
```bash
# 1. Take a fresh logical dump of the chosen tenant (not a PITR copy - faster, portable)
docker compose exec -T db pg_dump -U postgres -Fc -Z6 t_7f3a_db > /tmp/drill.dump

# 2. Restore into a rehearsal DB on the same cluster
docker compose exec -T db createdb -U postgres tenant_rehearsal
docker compose exec -T db pg_restore -U postgres -d tenant_rehearsal --no-owner --no-privileges -j 4 < /tmp/drill.dump

# 3. Anonymise (Nigeria-specific fields first: BVN, NIN, bank account, phone, email, names)
docker compose exec -T db psql -U postgres -d tenant_rehearsal <<'SQL'
UPDATE users_user SET
  email = 'user'||id||'@example.test',
  phone = '+23480'||lpad((id%100000000)::text, 8, '0'),
  first_name = 'Test', last_name = 'User'||id;
UPDATE payroll_employee SET
  bvn = lpad((10000000000 + id)::text, 11, '0'),
  nin = lpad((20000000000 + id)::text, 11, '0'),
  bank_account_number = lpad((3000000000 + id)::text, 10, '0'),
  bank_name = 'Anonymised Bank',
  basic_salary = round(basic_salary / 1000) * 1000;   -- keep distribution, not exact pay
UPDATE payroll_payslip SET gross_pay = round(gross_pay/1000)*1000, net_pay = round(net_pay/1000)*1000;
SQL

# 4. Migrate the rehearsal DB with the release candidate, then run the smoke suite against it
docker compose run --rm web python manage.py migrate --database=rehearsal
docker compose run --rm web python manage.py test smoke --database=rehearsal
```
Keep one anonymised dump per release in object storage (`s3://paroll-drill/2026-12/`) so future releases can be tested without touching production. Row counts and index sizes are preserved, which is what matters for query-plan and migration-timing validation. Note this is still personal data under NDPA 2023 until the UPDATE commits — restrict bucket access and set a lifecycle expiry (30 days).

Provisioning new tenants from a template (the single biggest signup-latency win):
```bash
# after every successful fleet release:
docker compose exec db psql -U postgres -c "UPDATE pg_database SET datallowconn=false WHERE datname='template_tenant';"
docker compose exec db psql -U postgres -c "DROP DATABASE IF EXISTS template_tenant;"
docker compose exec db createdb -U postgres -T template0 template_tenant
docker compose run --rm web python manage.py migrate --database=template_alias   # once, ~30-90 s
# signup then costs ~300ms:
#   CREATE DATABASE t_new TEMPLATE template_tenant OWNER t_new_user
```
Caveat: `CREATE DATABASE ... TEMPLATE x` fails if anyone is connected to `x`; `datallowconn=false` prevents that permanently. Also re-run your `ALTER DATABASE ... SET` statements on each new DB (template copies database-level settings? — no: `pg_db_role_setting` is cluster-global and keyed by database OID, so **re-apply** `ALTER DATABASE t_new SET ...` after creation).

### Gaps
- No primary source on safe batch sizes for `migrate` across hundreds of Postgres DBs; the `--batch 10 --sleep 2` default is my inference from checkpoint/WAL-burst behaviour, not a published benchmark.
- `django-tenants`/`django-pgschemas` are schema-based, not DB-based; I found no mature "Django DB-per-tenant" package equivalent to them ([django-pgschemas overview](https://django-pgschemas.readthedocs.io/en/stable/overview/), [Agiliq: isolated database chapter](https://books.agiliq.com/projects/django-multi-tenant/en/latest/isolated-database.html)), so the router + control-plane code above is hand-rolled. Budget a week for it.

---

## Q4. Backups, RTO/RPO, per-tenant restore, and the PITR-per-cluster problem

### Takeaway
Two pipelines, not one: **pgBackRest to S3-compatible object storage** for cluster-level DR and PITR (RPO ≈ 60 s, RTO 30-60 min), and **nightly `pg_dump -Fc` per database** for single-tenant restore and corruption isolation (RPO 24 h, RTO 5-15 min). PITR *cannot* be per-database in Postgres — that is a property of the WAL stream — so the per-DB dump is the workaround, and a dedicated cluster is the only true per-tenant PITR.

### Cited Findings
- "It is not possible to setup PITR for individual databases in a cluster" — PITR replays one cluster-wide WAL stream — [StackOverflow: PITR for individual database](https://stackoverflow.com/questions/55588275/postgresql-point-in-time-recovery-for-individual-database-and-not-whole-cluster); same structural point from [SME Cookbook](https://postgresql.codeguides.io/installation-cluster-basics/the-postgresql-cluster/) ("WAL is generated as a single, cluster-wide stream, which is exactly why replication and point-in-time recovery are configured once per cluster rather than once per database")
- Backup granularity follows the same split: "`pg_basebackup` captures the entire cluster as a physical unit, while `pg_dump` can target a single database" — [SME Cookbook](https://postgresql.codeguides.io/installation-cluster-basics/the-postgresql-cluster/)
- The cluster-per-tenant camp's main argument is exactly this: "decouple workloads' PITR needs: recovery per workload, you don't need to replay all your largest workloads for one tiny database that needs to go back in time" — [cloudnative-pg #2357](https://github.com/cloudnative-pg/cloudnative-pg/discussions/2357)
- pgBackRest supports S3-compatible repositories (B2, MinIO, Wasabi) with `repo1-type=s3`, `repo1-s3-endpoint`, `repo1-retention-full`, plus `repo1-bundle=y` (fewer S3 API calls for small files) and `repo1-block=y` (block-level incremental for object storage) — [pgBackRest configuration](https://pgbackrest.org/configuration.html); worked example — [Percona write-up](https://medium.com/@stephenilori458/postgresql-cluster-backup-with-pgbackrest-ab60bfc27878)
- Standard scheduling pattern: "full backups are scheduled for 6:30 AM every Sunday with differential backups scheduled for 6:30 AM Monday through Saturday", plus explicit retention config — [pgBackRest user guide](https://pgbackrest.org/user-guide.html)
- Backblaze B2 is $6.95/TB/month, first 10 GB free, free egress up to 3× stored data, then $0.01/GB; B2 Overdrive from $15/TB/mo with unlimited free egress — [Backblaze pricing](https://www.backblaze.com/cloud-storage/pricing)
- Hetzner Storage Box BX11: 1 TB for €3.20/month excl. VAT, unlimited traffic — [Hetzner Storage Box](https://www.hetzner.com/storage/storage-box/) — the cheapest EU off-site target, but it is SFTP/rsync/WebDAV, **not S3**, so use it for `pg_dump` files (rsync), not as a pgBackRest S3 repo.

### Target numbers for this deployment
| Metric | Target | Mechanism |
|---|---|---|
| RPO, cluster disaster | ≤ 60 s | `archive_timeout=60`, WAL to B2 via pgBackRest |
| RPO, single tenant | ≤ 24 h | nightly `pg_dump` |
| RTO, whole box lost | ≤ 2 h | new VPS + `pgbackrest restore` + `pg_ctl promote` + DNS |
| RTO, single tenant corrupted | ≤ 15 min | restore that one dump into a scratch DB, swap names |
| RTO, single tenant PITR | ≤ 90 min | restore cluster to scratch port 5433 at timestamp, `pg_dump` one DB out |
| Backup retention | 7 daily, 4 weekly, 12 monthly | GFS on dumps; `repo1-retention-full=4` + archive retention on pgBackRest |

Config:
```ini
# /etc/pgbackrest/pgbackrest.conf
[global]
repo1-type=s3
repo1-s3-bucket=paroll-pgbackrest
repo1-s3-endpoint=s3.eu-central-003.backblazeb2.com
repo1-s3-region=eu-central-003
repo1-s3-key=...
repo1-s3-key-secret=...
repo1-path=/paroll
repo1-cipher-type=aes-256-cbc
repo1-cipher-pass=<from /etc/pgbackrest/secret, 0600, root>
repo1-retention-full=4
repo1-retention-archive-type=full
repo1-retention-archive=2
repo1-bundle=y
repo1-block=y
compress-type=zst
process-max=4

[paroll]
pg1-path=/var/lib/postgresql/data
pg1-port=5432
```
```conf
# postgresql.conf additions
wal_level = replica
archive_mode = on
archive_command = 'pgbackrest --stanza=paroll archive-push %p'
archive_timeout = 60
max_wal_senders = 5
```
Timers (systemd, preferred over cron because of `Persistent=true` after downtime):
```ini
# /etc/systemd/system/pgbackrest-diff.service
[Unit]
Description=pgBackRest differential backup
[Service]
Type=oneshot
User=postgres
ExecStart=/usr/bin/pgbackrest --stanza=paroll --type=diff backup
```
```ini
# /etc/systemd/system/pgbackrest-diff.timer
[Timer]
OnCalendar=Mon..Sat 01:15
Persistent=true
RandomizedDelaySec=300
[Install]
WantedBy=timers.target
```
(Same pair for `--type=full` on `Sun 01:15`, and a `pgbackrest --stanza=paroll check` weekly — a backup you have never `check`ed is a rumour.)

Per-DB dumps, streamed (never land a dump on the same disk you are trying to protect):
```bash
#!/usr/bin/env bash
# /usr/local/bin/dump-tenants.sh  (runs 01:00 daily, nice -n 10, ionice -c2 -n7)
set -euo pipefail
DAY=$(date +%F); DOW=$(date +%u)
docker compose exec -T db psql -U postgres -Atc \
  "SELECT datname FROM pg_database WHERE datname LIKE 't\_%' AND datallowconn" |
while read -r db; do
  docker compose exec -T db pg_dump -U postgres -Fc -Z6 --no-owner --no-privileges "$db" \
  | age -r "$(cat /etc/paroll/backup.pub)" \
  | rclone rcat "b2:paroll-tenant-dumps/daily/${DAY}/${db}.dump.age"
  echo "$db ok"
done
# weekly copy kept as the GFS 'weekly', monthly on the 1st; prune with rclone delete --min-age
```
Expected scale for a payroll DB: a 200-employee tenant is roughly 2 400 payslips/year plus ~10-30 lines each and a few years of journal entries → **50-250 MB on disk, an 8-40 MB compressed dump, 2-8 s to dump on NVMe** (measure once: `pg_dump -Fc | wc -c`). At 500 tenants that is **~5-15 GB/night, 30-45 min sequential, ~15 min with 4 in parallel**. Storage cost at B2: 30 daily × 10 GB = 300 GB + 12 monthly ≈ 400 GB ≈ **$2.80/month**. Backups are not your cost problem; *restore drills* are your time problem.

Per-tenant restore (does not touch anyone else):
```bash
# 1. pull and decrypt
rclone cat b2:paroll-tenant-dumps/daily/2026-12-15/t_7f3a_db.dump.age \
  | age -d -i /etc/paroll/backup.key > /tmp/t.dump
# 2. restore into a scratch DB on the same cluster
docker compose exec -T db createdb -U postgres t_7f3a_restore
docker compose exec -T db pg_restore -U postgres -d t_7f3a_restore --no-owner -j 4 < /tmp/t.dump
# 3. verify, then swap atomically
docker compose exec db psql -U postgres -c "SELECT count(*) FROM dblink('dbname=t_7f3a_restore','SELECT count(*) FROM payroll_payslip') AS t(n bigint);"
docker compose exec db psql -U postgres <<'SQL'
BEGIN;
ALTER DATABASE t_7f3a_db RENAME TO t_7f3a_bad_20261215;
ALTER DATABASE t_7f3a_restore RENAME TO t_7f3a_db;
COMMIT;
SQL
# 4. keep the bad copy 7 days (evidence + partial re-extraction), then DROP DATABASE
```
Renaming databases keeps the tenant's role/DB-name mapping intact — which is why the DB name must be a stable, non-guessable identifier (`t_<uuid8>`), not derived from the company name.

Per-tenant PITR, the only honest workaround (one cluster, WAL is cluster-wide):
```bash
# restore the whole cluster to a scratch PGDATA at 5433, to a timestamp, WITHOUT touching prod
pgbackrest --stanza=paroll --pg1-path=/srv/pgrestore --port=5433 \
  --type=time --target="2026-12-15 14:32:00+01" --target-action=promote \
  --delta restore
# start it, extract the one DB, load it into prod, kill the scratch cluster
pg_dump -p 5433 -Fc -Z6 t_7f3a_db | pg_restore -p 5432 -d t_7f3a_restore --no-owner -j 4
```
Cost: **2× disk** for the scratch copy and 30-90 min for a 50-100 GB cluster, during which the box is doing double IO. That is exactly why the nightly per-DB dump exists: 95% of "tenant X deleted/lost data" tickets are solved by the dump in 10 minutes. Also note the systemic risk: a cluster-wide PITR to 14:32 *rolls back every other tenant's* good writes after 14:32 — you must never do it to production without exporting the affected tenant first.

Data you must back up besides Postgres: media/document volume (`rclone sync` nightly, it is the bulk of the bytes), Redis (AOF `appendonly yes`, but treat as ephemeral — queued emails can be regenerated; never store payroll state only in Redis), the control-plane DB (include it in the fleet dumps — it is the map of who owns what), `.env`/secrets (encrypted, off-box, versioned), and Caddy's `data/` (TLS certs — regenerable, skip).

Restore drills: quarterly, pick a random tenant by `ORDER BY random() LIMIT 1`, restore into `_drill`, compare `SELECT count(*), md5(string_agg(id::text,',' ORDER BY id))` for 5 core tables against a stored manifest, and record wall-clock RTO in a log. A backup that has never been restored is a hypothesis.

### Inferences
- Because all 500 tenants share one WAL stream, the archive volume is dominated by the busiest tenants; expect 5-20 GB/day of WAL for a payroll workload (mostly checkpoint-driven, not row-driven). With `archive_timeout=60` you also get a minimum of 1 WAL segment (16 MB) per minute per *idle* cluster — 1 440 segments/day = 23 GB/day **even with zero traffic**. Set `archive_timeout=300` if WAL storage cost matters more than a 5-minute RPO; at B2 prices the difference is ~$4/month, so keep 60 s.
- Encryption before upload is non-negotiable under NDPA 2023: dumps contain BVN, NIN, bank accounts and salaries. Use `age` (single binary, no key server) or pgBackRest's built-in AES-256; never rely on bucket ACLs alone.
- The realistic failure you will actually hit is not "VPS melted" but "tenant deleted a payroll run" — so optimise the per-tenant dump path (speed, one-command restore, tested weekly) far more than the DR path.

### Gaps
- No published benchmark of `pg_dump`/`pg_restore` throughput for 100-200 MB Django/payroll schemas; my 2-8 s / 10-30 s figures are extrapolations from typical NVMe sequential write (500 MB/s-2 GB/s) and `pg_dump`'s single-threaded table scan. Measure on the real DB before quoting an RTO to a customer.
- I found no source for B2's behaviour under 500 × 10 MB nightly PUTs beyond standard S3 API pricing; transaction costs (Class B/C) are small but not zero at ~15 000 objects/month.
- Nigerian retention law: payroll/tax records likely must be kept 6-7 years (FIRS/CAMA), which conflicts with "delete tenant data on request". I did not verify the exact statutory period — **must be checked with counsel before writing the deletion policy** (Q8).

---

## Q5. Monitoring and observability, per tenant, without cross-tenant leakage

### Takeaway
Four exporters + one dashboard set: `node_exporter` (box), `postgres_exporter` (cluster + per-`datname`), `cadvisor`/`docker` metrics (per container), `celery-exporter` (queues), plus `django-prometheus` for per-view HTTP metrics. 500 `datname` label values is well within Prometheus cardinality limits; 500 × 20 metrics is not — pick ~8 per-tenant metrics and aggregate the rest.

### Cited Findings
- `django-prometheus` exposes request counts/latency by view and status, plus DB/connection and cache metrics; it needs `prometheus_client` and a `/metrics` URL — [korfuri/django-prometheus](https://github.com/korfuri/django-prometheus)
- `postgres_exporter` ships a large default query set including `pg_stat_database` (per-`datname` transactions, tuples, blocks, deadlocks, temp bytes) and supports `--auto-discover-databases` and custom queries — [prometheus-community/postgres_exporter](https://github.com/prometheus-community/postgres_exporter)
- `pg_stat_database` is per-database and cluster-wide in one view, which is exactly the per-tenant metric source for a DB-per-tenant fleet — [PG16 Monitoring stats](https://www.postgresql.org/docs/16/monitoring-stats.html#MONITORING-PG-STAT-DATABASE-VIEW)
- `log_line_prefix` supports `%d` (database name), so per-tenant slow-query attribution requires only `log_line_prefix='%m [%p] %q%u@%d '` plus `log_min_duration_statement` — [PG16 logging](https://www.postgresql.org/docs/16/runtime-config-logging.html)
- Celery queue depth/latency is exportable via `danihodovic/celery-exporter` (reads broker, emits `celery_queue_length`, task runtime histograms) — [celery-exporter](https://github.com/danihodovic/celery-exporter)
- Loki indexes **labels** only; high-cardinality labels (user ids, request ids) are the standard way to kill it — [Grafana Loki label best practices](https://grafana.com/docs/loki/latest/get-started/labels/bp-labels/)

### What to instrument (the 8 per-tenant series worth having)
| Metric | Source | Alert |
|---|---|---|
| `pg_database_size_bytes{datname}` | postgres_exporter | > 8 GB on standard plan, or +30%/day |
| `pg_stat_database_xact_commit/rollback{datname}` | postgres_exporter | rollback ratio > 5% |
| `pg_stat_database_deadlocks_total{datname}` | postgres_exporter | any increase |
| `pg_stat_database_temp_bytes_total{datname}` | postgres_exporter | > 1 GB/h (missing index) |
| `pg_stat_activity_count{datname,state}` | postgres_exporter | active > 10 sustained (noisy tenant) |
| `celery_queue_length{queue}` | celery-exporter | `default` > 500 for 10 min |
| `django_http_requests_total_by_view_transport_method{view,status}` | django-prometheus | 5xx rate > 1% over 5 min |
| `paroll_tenant_storage_bytes{tenant}` (custom gauge, push from the `du` job) | textfile collector | > 90% of plan quota |

Aggregate the rest (`pg_stat_statements` top-20 by `total_exec_time` per `dbid` resolved to a tenant name) into a single weekly report rather than an alert.

PromQL that catches real incidents:
```promql
# disk will be full within 8h (node_exporter + linear extrapolation)
predict_linear(node_filesystem_avail_bytes{mountpoint="/"}[6h], 8*3600) < 0
# connections nearing the cluster cap
sum(pg_stat_activity_count) / on() group_left pg_settings_max_connections > 0.75
# backup freshness (push from the dump script)
time() - paroll_backup_last_success_timestamp_seconds > 93600
# one tenant hogging the cluster
topk(5, rate(pg_stat_database_xact_commit{datname=~"t_.*"}[5m]))
```

Log pipeline without leakage:
```yaml
  loki:   { image: grafana/loki:3, command: -config.file=/etc/loki/local-config.yaml }
  promtail:
    volumes: [/var/lib/docker/containers:/var/lib/docker/containers:ro, /var/log:/var/log:ro]
    # pipeline_stages: regex on the postgres log prefix to extract datname -> label tenant_db
    # and on Django structlog JSON to extract tenant_slug
```
Rules: (1) one Loki label per log stream dimension that you will *filter* on — `job`, `container`, `tenant_slug` (≤ 500 values, acceptable, but prefer **structured metadata** in Loki 3 so it does not enter the index); (2) never put `user_id`, `request_id`, `payslip_id` in labels — put them in the log body as JSON; (3) the Django logging filter must *drop* rows whose `tenant_slug` does not match `request.tenant` — a single accidental `logger.info(payslip)` in a shared worker writes tenant A's salary into tenant B's log stream, and that is an NDPA reportable breach; (4) retention 14 days hot in Loki, 90 days in B2 via `rclone` of compressed chunks if you need audit trails.

Alerting destinations: Alertmanager → email + Telegram bot (cheap, reliable in Nigeria) or a Slack webhook. Uptime: **Uptime Kuma** (single container, ~150 MB) but host it on a *second* box or free tier (Better Stack free 10 monitors, Healthchecks.io free 20 checks) — an uptime monitor on the same VPS tells you nothing when the VPS dies. Add a `/health/` that checks DB (`SELECT 1`), Redis (`PING`), and the pgbouncer socket, and a separate `/health/tenant/` that asserts the control plane can open one tenant DB.

Status page: static HTML on Cloudflare Pages (free, survives the VPS being down) updated by hand during incidents; Uptime Kuma's built-in status page is fine as a stopgap but it dies with the box.

### Inferences
- At 500 tenants, `pg_stat_database` gives you 500 × ~12 useful series ≈ 6 000 series — comfortable for a single Prometheus with 15 s scrape and 30-day retention (~2-4 GB on disk). Do not scrape per-tenant *custom* SQL (500 queries per scrape would cost more than the app).
- The highest-value alert in this whole system is not latency, it is **"backup last success > 26 h"** and **"disk available < 15%"**, because those are the two failures that turn a bad day into a lost company.
- Signup-funnel instrumentation belongs in the control plane (marketing site → payment → provisioning → first login), with each step a counter; provisioning failures (the `CREATE DATABASE` or first `migrate` failing after Paystack charged the customer) are the specific funnel step that needs a pager, not a dashboard.

### Gaps
- No source found on `postgres_exporter` behaviour with 500 databases and `--auto-discover-databases` (it opens a connection per DB per scrape by default — that would be catastrophic here). **Do not enable auto-discovery**; use the default `pg_stat_database` collector, which needs one connection. Flagging this as a design trap rather than citing it.
- No benchmark for Loki ingest at ~5 GB/day on a shared 16 vCPU box; it may compete with Postgres for IO. Consider Grafana Cloud free tier (50 GB logs) if it does.

---

## Q6. Single-VPS resilience: what actually fails, and a DR runbook

### Takeaway
Rank failure modes by probability × damage: **disk full (very likely, catastrophic, preventable)**, **OOM killer taking Postgres (likely, preventable by cgroup placement)**, **Docker daemon restart (annoying, mitigated by `live-restore`)**, **Postgres corruption (rare, needs PITR)**, **host loss (rare, needs off-site + a rehearsed runbook)**. Spend the effort in that order; a warm standby VPS is the last 10%, not the first.

### Cited Findings
- Docker supports `live-restore` so containers keep running while the daemon is stopped/upgraded — [Docker live-restore docs](https://docs.docker.com/engine/daemon/live-restore/)
- json-file logs grow unbounded without `max-size`/`max-file`; Docker's recommended pattern is the `local` driver or explicit rotation caps — [Docker logging drivers](https://docs.docker.com/engine/logging/configure/)
- `earlyoom` kills the largest memory hog before the kernel's OOM killer picks the postmaster; `systemd-oomd` is the alternative on modern distros — [earlyoom](https://github.com/rfjakob/earlyoom)
- Debian's `unattended-upgrades` can apply security updates automatically, with `Unattended-Upgrade::Package-Blacklist` to pin packages — [Debian wiki: unattended-upgrades](https://wiki.debian.org/UnattendedUpgrades)
- Streaming replication + `pg_ctl promote` is the standard manual failover for a self-managed standby; `pg_basebackup -R` writes `standby.signal` and `primary_conninfo` for you — [PG16 Log-Shipping Standby Servers](https://www.postgresql.org/docs/16/warm-standby.html)
- Contabo's disk-IO performance grades poorly in independent testing ("Disk IO Perf: D" for Cloud VPS Plus 8) while Hetzner's CX line wins on single-core price/perf — relevant when choosing where the Postgres volume lives — [VPSBenchmarks: Contabo](https://www.vpsbenchmarks.com/compare/contabo); [BetterStack Hetzner review 2026](https://betterstack.com/community/guides/web-servers/hetzner-cloud-review/)

### Failure modes and the specific guard
| Failure | Symptom | Guard (implementable today) |
|---|---|---|
| Disk full | Postgres panics with "No space left on device", containers crash-loop | 3 layers: alert at 75%/85%; `tune2fs -m 3` reserved blocks; nightly dump streamed to B2 (never written locally); log caps; `du` report on `pg_wal`, `/var/lib/docker`, media |
| OOM kills Postgres | connections reset, "server closed the connection unexpectedly", `dmesg` shows oom-kill | `mem_limit` on every container; Postgres limit set *above* its real usage so the kernel kills celery first; `earlyoom -m 5 -s 5`; swap 4-8 GB with `vm.swappiness=10` |
| Docker daemon restart / upgrade | all containers restart, in-flight requests 502 | `{"live-restore": true}` in `/etc/docker/daemon.json`; restart only in a maintenance window; `restart: always` already set |
| Postgres corruption | "invalid page in block", crash loop on start | PITR via pgBackRest; `ignore_system_indexes` as a last resort; do not run `pg_resetwal` on production without a copy |
| WAL explosion | `pg_wal` grows to tens of GB, disk full | `max_wal_size=8GB`, `wal_keep_size`, alert on `pg_wal` size, `archive_command` failure alerting (`pg_stat_archiver.last_failed_wal`) |
| Bad deploy | 500s across all tenants | image tags + `docker compose up -d` rollback in <2 min; expand/contract schema |
| Single runaway query | box load 200 | `statement_timeout` global 30 s + per-role; cron killer (Q2) |
| Host/provider loss | everything | off-site backups + runbook below + DNS TTL 60 s |

Concrete host hardening:
```bash
# /etc/docker/daemon.json
{ "live-restore": true,
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "3" },
  "default-address-pools": [{"base": "172.30.0.0/16", "size": 24}] }

# /etc/sysctl.d/99-paroll.conf
vm.swappiness = 10
vm.vfs_cache_pressure = 50
vm.overcommit_memory = 0
kernel.panic_on_oops = 0
net.core.somaxconn = 4096

# swap (4 GB on NVMe; swappiness 10 keeps Postgres' shared_buffers out of it in practice)
fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab

# daily disk guard, runs before the backup window
cat >/usr/local/bin/disk-guard.sh <<'EOF'
#!/bin/bash
AVAIL=$(df --output=pcent / | tail -1 | tr -dc '0-9')
[ "$AVAIL" -gt 85 ] && { docker compose -f /srv/paroll/docker-compose.prod.yml exec -T redis redis-cli BGREWRITEAOF; find /var/lib/docker/containers -name '*-json.log' -size +100M -delete; }
EOF
```
`unattended-upgrades` for security only, and **hold** the risky majors so a Wednesday-morning auto-upgrade does not restart Postgres:
```bash
apt-mark hold postgresql-16 docker-ce containerd.io
# /etc/apt/apt.conf.d/50unattended-upgrades
Unattended-Upgrade::Automatic-Reboot "false";
```

Warm standby on a second VPS (the only real answer to "one VPS"):
```bash
# on standby, once
pgbackrest --stanza=paroll --pg1-path=/var/lib/postgresql/data restore   # from B2
# or live streaming: pg_basebackup -h primary -D $PGDATA -R -Xs -P -c fast
# then keep the standby following the primary over the private network
# /etc/postgresql/16/main/postgresql.conf on standby:
primary_conninfo = 'host=10.0.0.2 port=5432 user=replicator password=... application_name=standby1'
# failover (manual, documented, 5 commands)
pg_ctl promote -D /var/lib/postgresql/data
docker compose up -d                      # app on standby box
# flip DNS: Cloudflare A record, TTL 60s, or a floating IP if the provider offers one
```
Run the standby *smaller* than the primary (it only needs to survive, not serve 500 tenants at full speed) but with the same disk size, and rehearse promote **quarterly** — an unrehearsed standby is a config file with ambitions. Automation options that stay within scope: `pg_auto_failover` (2-node, monitor on either node) or plain cron + healthchecks.io paging you to run the 5 commands. Do **not** build Patroni/etcd on one box; it adds a distributed-consensus failure mode to a single point of failure.

DR runbook (whole box lost), target 90-120 min:
```
T+0    Uptime Kuma (off-box) pages; check provider status page
T+5    Provision replacement VPS, same region, SSH keys, docker, ufw, fail2ban
T+15   git clone infra repo; restore .env + secrets from the encrypted off-box copy
T+25   docker compose pull; docker compose up -d db redis   (empty DB)
T+30   pgbackrest --stanza=paroll --delta restore            # from B2, 20-60 min for 50-100 GB
T+60   start postgres; verify `SELECT count(*) FROM pg_database` == expected tenant count
T+70   docker compose up -d web celery-worker celery-beat daphne pgbouncer caddy
T+80   rclone sync b2:paroll-media /srv/paroll/media         # background, app works without it
T+85   smoke: login to 3 tenants (canary, biggest, newest), run a payslip preview
T+90   flip DNS (Cloudflare, TTL 60) or floating IP; watch 5xx for 15 min
T+120  post-incident: announce on status page, write the timeline, fix the cause
```
What you must have *before* the incident: a written list of exactly which secrets exist and where their offline copy is (an encrypted 1Password/Bitwarden item), the infra repo (compose files, Caddyfile, pgbouncer.ini, systemd units) in git, and B2 keys that are not stored only on the dead box.

### Inferences
- On an 8-16 vCPU box with 32 GB, the most probable serious outage in year one is **disk full caused by WAL + Docker logs + media, in that order** — not a provider failure. Budget the 640 GB NVMe option, alert early, and keep `pg_wal` off the same filesystem as media if you can buy a second volume.
- Swap on NVMe is acceptable for the app containers and dangerous for Postgres; with `mem_limit` set correctly Postgres will never be swapped in normal operation, but a `shared_buffers` page fault storm after a container restart will spike IO. Monitor `pg_stat_database.blks_read` after restarts.
- A single-VPS architecture's RTO is dominated by *human* steps (finding keys, remembering the runbook). The only way to compress it is to script the runbook (`make dr-restore`) and run it on a throwaway VPS twice a year.

### Gaps
- No source found comparing manual `pg_ctl promote` vs `pg_auto_failover` recovery times in a 2-node Docker setup; the 90-120 min RTO is my estimate from restore throughput, not a measured drill.
- DigitalOcean/Lightsail 2026 pricing for 8 vCPU/32 GB was not retrieved (search returned Hetzner/Contabo only); see Q7 gaps.

---

## Q7. Cost model: 2026 pricing, cost per tenant, and when to shard

### Takeaway
At 2026 prices, a 16 vCPU / 32 GB box is **€40-140/month**; backups and email are **€10-30/month**; therefore cost per tenant at 500 tenants is **≈ €0.10-0.30/month** — utterly dominated by payment fees, support time, and your own attention. Shard to a second VPS for *blast radius and backup windows*, not for cost.

### Cited Findings (2026 prices)
- Hetzner raised cloud prices twice in 2026 (1 April, 15 June): CPX (shared AMD) up 2.4-2.75×, CCX (dedicated) up 2.1-2.73×, CX/CAX only ~1.3-1.4× — [Northflank breakdown](https://northflank.com/blog/hetzner-cloud-server-price-increases); [BetterStack review](https://betterstack.com/community/guides/web-servers/hetzner-cloud-review/)
- Current Hetzner list (Dec 2026): CX23 2 vCPU/4 GB/40 GB €5.49; CAX21 4/8/80 €10.49; **CAX41 16 vCPU/32 GB/320 GB €40.99**; CPX42 8/16/320 €69.49; CPX52 12/24/480 €100.49; CPX62 16/32/640 €130.49; CCX33 8/32/240 €138.49; CCX43 16/64/360 €275.99 — [CostGoat Hetzner calculator, Dec 2026](https://costgoat.com/pricing/hetzner); [Hetzner CPX page](https://www.hetzner.com/cloud/regular-performance/)
- Hetzner CPX plans are reportedly not orderable in the console for new customers in late 2026, leaving CX/CAX as the practical shared options — [BetterStack](https://betterstack.com/community/guides/web-servers/hetzner-cloud-review/)
- Contabo: Cloud VPS 16 advertised around $35.60/month on 12-month terms, Cloud VPS Plus 8 (8 vCPU/24 GB/450 GB) €35/month; "Cloud VPS 8: 30 GB RAM, 8 vCPU, 1.2 TB SSD" listings around $24-52/month depending on term/promo — [Contabo pricing](https://contabo.com/en-us/pricing/); [VPSBenchmarks Contabo](https://www.vpsbenchmarks.com/compare/contabo); [Cybernews Contabo pricing guide](https://cybernews.com/best-web-hosting/contabo-review/pricing/). Contabo's disk-IO grade is D vs Hetzner CX's better showing — do not put a busy Postgres there.
- Backblaze B2: $6.95/TB/mo, free egress ≤ 3× stored, $0.01/GB beyond — [Backblaze](https://www.backblaze.com/cloud-storage/pricing)
- Hetzner Storage Box: 1 TB €3.20/mo, unlimited traffic, SFTP/rsync (not S3) — [Hetzner](https://www.hetzner.com/storage/storage-box/); Hetzner Object Storage from ~$5.99/€4.99 per month including 1 TB storage + 1 TB egress — [Hetzner Object Storage announcement](https://www.hetzner.com/news/object-storage/)
- Hetzner includes 20 TB transfer on cloud instances (EU) — [CostGoat](https://costgoat.com/pricing/hetzner)

### The bill (monthly, EUR)
| Item | Spec | Price |
|---|---|---|
| VPS | Hetzner CAX41: 16 vCPU (ARM), 32 GB, 320 GB NVMe | €40.99 |
| — or | Hetzner CPX62: 16 vCPU (x86), 32 GB, 640 GB NVMe | €130.49 |
| Second volume for media/dumps | 100 GB | ~€4-5 |
| Off-site backups | 400 GB on B2 | $2.80 |
| Off-site backups (alt) | Hetzner Storage Box 1 TB | €3.20 |
| Transactional email | Postmark 10k/mo tier (~$15) or SES $0.10/1k | $1-15 |
| Uptime/status | Better Stack free / Uptime Kuma off-box | €0 |
| Domain + Cloudflare | .ng + free DNS | ~€1-3 |
| **Total** | | **≈ €55-160** |

### Cost per tenant (using €55 fixed and €160 fixed)
| Tenants | €55/mo box | €160/mo box | ₦/tenant/mo @ ₦1,700/€ (€0.11) |
|---|---|---|---|
| 100 | €0.55 | €1.60 | ₦187-₦2,720 |
| 500 | €0.11 | €0.32 | ₦187-₦544 |
| 2 000 | €0.03 (needs >1 box) | €0.08 | ₦51-₦136 |

Context for the owner: a ₦15 000/month plan means infrastructure is **1-4% of revenue** at 500 tenants. Payment fees dwarf it: Paystack's local rate is ~1.5% + ₦100 (capped ₦2 000), i.e. **₦325 on a ₦15 000 charge** — three times the entire per-tenant infrastructure cost. Optimise onboarding conversion and support load, not servers.

### When to shard to a second VPS
Shard when **any** of these is true (all measurable from Q5 dashboards):
1. Data + WAL + media > 60% of the disk (you need room for a PITR scratch restore, which is 1× cluster size).
2. Peak active backends > 2× vCPU for >15 min/day, or p99 request latency doubled with no app change.
3. Nightly backup window > 3 h (per-DB dumps no longer finish before business hours).
4. A single tenant's incident can take down a customer with a contractual 99.9% SLA.
5. Tenant count > ~800 on one cluster (not a hard limit, a "pg_dump fleet + autovacuum + blast radius" comfort limit; PlanetScale's "likely won't scale beyond a few hundred" is about *connections*, which you have solved, not about data volume).
6. You need a security/compliance boundary an auditor will accept (dedicated cluster per tenant, then per box).

Sharding mechanics that keep it cheap: the control-plane `tenant` row already holds `db_host`; add `db_host` to the alias config. Moving a tenant = `pg_dump` one DB → restore on box B → flip `db_host` → keep the source DB read-only for 7 days → drop. Because of that single column, sharding is a data migration, not an architecture change. Shard by **cohort**, not by hash: put new signups on the new box (they are empty) and leave existing tenants where they are; that avoids moving live data at all.

### Inferences
- ARM (CAX41, €40.99 for 16 vCPU/32 GB) is the value pick; Postgres and CPython both run fine on aarch64, but verify your Docker images are multi-arch (the official `postgres`, `redis`, `python` images are) before committing. The x86 equivalent (CPX62) costs 3.2× more for the same RAM.
- Contabo is cheaper per GB of RAM but its D-grade disk IO is exactly the wrong trade for a Postgres host with 500 tenants; use it, if at all, for the standby or for off-site rsync targets.
- At these prices, the correct sharding trigger is *operational* (backup window, blast radius) rather than financial — a second box costs less than one hour of a Nigerian senior engineer's month.

### Gaps
- DigitalOcean and AWS Lightsail 2026 pricing for an 8-16 vCPU/32-64 GB instance was not retrieved (searches surfaced only Hetzner/Contabo). Historically DO lands ~$160-192/mo and Lightsail ~$160/mo for that class; **verify on the provider pages before quoting**, do not trust my recollection.
- Paystack/Flutterwave 2026 fee schedule was not researched here (out of scope for this researcher); the 1.5% + ₦100 cap ₦2 000 figure is from memory and should be confirmed on Paystack's pricing page.
- Hetzner's 2026 price *path* is a risk: two increases in one year means the €40.99 CAX41 may not hold through 2027. Model a 2× increase and confirm the business case survives.

---

## Q8. Suspension, export, deletion, and proving it

### Takeaway
Suspension is a **control-plane state** that fans out to five enforcement points (HTTP, DB connect, DB terminate, Celery, Paystack billing), never a `DROP`. Deletion is a **two-phase, 30-day-grace, evidence-generating** process: export → hash → notify → grace → drop → wipe → certificate. Build it as one idempotent management command so "prove you deleted it" is a query, not an archaeology project.

### Cited Findings
- `ALTER DATABASE ... ALLOW_CONNECTIONS false` blocks new connections without dropping existing sessions (superuser only), and `pg_terminate_backend(pid)` is the companion that kicks the live ones — [ALTER DATABASE](https://www.postgresql.org/docs/16/sql-alterdatabase.html); [PG16 system admin functions](https://www.postgresql.org/docs/16/functions-admin.html)
- `DROP DATABASE` removes the data directory and is not recoverable; `DROP DATABASE ... WITH (FORCE)` (PG13+) terminates sessions first — [DROP DATABASE](https://www.postgresql.org/docs/16/sql-dropdatabase.html)
- Django's `flush`/`sqlflush` empties tables but keeps the DB; for a *provable* wipe on the same cluster, dropping the database (and its files) is the only meaningful guarantee, since `UPDATE ... SET x=NULL` leaves data in dead tuples until vacuum — [PG16 VACUUM](https://www.postgresql.org/docs/16/sql-vacuum.html) (`VACUUM FULL`/`pg_rewrite` leave forensic traces in WAL and backups)
- Caddy obtains certificates per hostname automatically; wildcard certs require the DNS-01 challenge, and on-demand TLS should be gated by an `ask` endpoint so a deprovisioned subdomain cannot mint a new certificate — [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https); [on-demand TLS](https://caddyserver.com/docs/automatic-https#on-demand-tls)
- Redis logical databases are limited (`databases` directive, default 16) and share one memory space — so "wipe a tenant's Redis" means prefix deletion, not `FLUSHDB` — [Redis SELECT/databases docs](https://redis.io/docs/latest/commands/select/)
- Under the Nigeria Data Protection Act 2023 the controller must be able to demonstrate compliance and honour data-subject rights (erasure), and must notify breaches; the NDPC publishes guidance — [NDPC](https://ndpc.gov.ng/). *Legal specifics were not verified in this research; see gaps.*

### Suspension (reversible, keeps data, stops cost and abuse)
```bash
# 1. control plane
psql -d paroll_control -c "UPDATE tenant SET status='suspended', suspended_at=now() WHERE slug='acme';"
# 2. HTTP: middleware returns 402 for that subdomain (Caddy stays up so the payment page works)
# 3. DB: no new connections, then kill live ones
psql -d postgres -c "ALTER DATABASE t_7f3a_db WITH ALLOW_CONNECTIONS false;"
psql -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='t_7f3a_db';"
# 4. workers: stop that tenant's queue consumption and purge pending non-critical tasks
docker compose exec celery-worker celery -A core control cancel_consumer t_7f3a
docker compose exec redis redis-cli --scan --pattern 't:7f3a:*' | xargs -r redis-cli del
# 5. pgbouncer: drop the pool so nothing reconnects
psql -p 6432 -U admin pgbouncer -c "KILL t_7f3a_db;"
```
Keep billing webhooks alive; on reactivation reverse 1-5 (`ALLOW_CONNECTIONS true`, `celery control add_consumer`). Do **not** stop the shared workers — one suspended tenant must never take a worker down for the other 499.

### Export before deletion (the customer's right, and your exit ramp)
```bash
pg_dump -Fc -Z6 --no-owner t_7f3a_db > /tmp/acme.dump
tar czf /tmp/acme-media.tar.gz -C /srv/paroll/media 7f3a
# manifest with hashes for the deletion certificate
sha256sum /tmp/acme.dump /tmp/acme-media.tar.gz > /tmp/acme.sha256
# also emit machine-readable CSVs for the things a customer actually wants
psql -d t_7f3a_db -c "\copy (SELECT * FROM payroll_employee) TO '/tmp/employees.csv' CSV HEADER"
# encrypt + upload; hand a 7-day presigned URL (B2 native, or rclone link)
age -r $CUSTOMER_PUBKEY /tmp/acme.dump > acme.dump.age && rclone copy acme.dump.age b2:paroll-exports/
```
Deliver the bundle **before** the grace period ends, with a signed URL that expires; do not email a 200 MB attachment from the VPS.

### Deletion (irreversible, auditable)
```bash
# day 0: request recorded, export delivered, status='pending_deletion', delete_after=now()+30d
# day 30: (cron) pick up tenants past delete_after and run:
psql -d postgres -c "DROP DATABASE IF EXISTS t_7f3a_db WITH (FORCE);"
psql -d postgres -c "DROP ROLE IF EXISTS t_7f3a;"
rm -rf /srv/paroll/media/7f3a
rclone purge b2:paroll-tenant-dumps/daily/*/t_7f3a_db.dump.age   # and weekly/monthly prefixes
redis-cli --scan --pattern 't:7f3a:*' | xargs -r redis-cli unlink
# Caddy: with a wildcard *.paroll.ng cert there is nothing to revoke; if using on-demand TLS,
# make the `ask` endpoint return 404 for deleted tenants so no cert is reissued, and the
# 90-day cert simply expires. Remove the DNS record only if each tenant had its own.
psql -d paroll_control -c "UPDATE tenant SET status='deleted', deleted_at=now(), db_name=NULL WHERE slug='acme';"
```
Proving deletion, for an NDPA subject-access or erasure request or an enterprise security questionnaire:
1. **Row in an append-only audit table** (`audit_erasure(tenant_slug_hash, requested_at, exported_at, deleted_at, operator, evidence_sha256)`); make the table insert-only (`REVOKE UPDATE, DELETE` from the app role).
2. **Before/after evidence**: `pg_database_size(t_7f3a_db)` captured before the drop, the `DROP DATABASE` command and its timestamp, `ls /srv/paroll/media/7f3a` returning ENOENT, `rclone lsf` returning empty.
3. **Backup expiry is part of the proof**: backups contain the data until they age out. Either (a) exclude deleted tenants from future dumps and state the residual retention window (e.g. "data persists in encrypted backups for a maximum of 90 days, then is destroyed by retention policy"), or (b) for enterprise contracts, restore-and-re-dump the cluster minus that DB (expensive, rarely needed). Set a B2 lifecycle rule so the claim is automatically true, and record the rule id in the certificate.
4. **A signed PDF/JSON certificate** generated from the audit row ("Data erasure certificate — tenant acme, 2026-12-15T10:04Z, databases dropped, media removed, backups expiring 2027-03-15").
5. Keep the *minimum* legally required records (invoices, tax documents) — Nigerian company/tax law likely requires ~6-7 years for financial records, which overrides an erasure request for those specific records. **Confirm with counsel**; write the carve-out into the privacy policy so the ops process matches the published promise.

Certificates/DNS to clean up: with a **wildcard** `*.paroll.ng` certificate (DNS-01, one cert, renews itself) deprovisioning needs *no* certificate work — this is a strong argument for wildcard over per-tenant certs at 500 tenants (also avoids Let's Encrypt rate limits: 50 certs/registered domain/week). DNS: only if you gave each tenant a `tenant.paroll.ng` CNAME (don't — use the wildcard) or a custom domain (then the customer's DNS is theirs to remove; you just delete the Caddy site block).

### Inferences
- The dominant risk in deprovisioning is **silent partial deletion**: DB dropped, media left, Redis keys left, backups still containing the data for 90 days, and a marketing list still emailing the ex-customer. The management command must be idempotent and must *report* each of the six artefacts (DB, role, media, dumps, redis, control-plane row), so a re-run proves completeness rather than assuming it.
- "Secure wipe" on a VPS is a fiction for the *physical* disk: you do not control the hypervisor's block reclamation. The honest posture is: drop the DB (files unlinked), rely on provider disk encryption, and state in the DPA that deletion means logical deletion plus backup expiry. Do not promise DoD-style overwrite.
- Suspension is also your **noisy-neighbour circuit breaker** — the ability to `KILL` one tenant's pool and stop its queue in 30 seconds is worth more operationally than any per-tenant cgroup.

### Gaps
- NDPA 2023 / NDPC guidance on erasure timelines, breach notification (72 h is the GDPR norm; the NDPA has its own), and cross-border transfer adequacy for EU-hosted data was **not researched here** — the project brief asserts NDPR/NDPA obligations; the implementer must read the NDPC guidance and the Act itself before publishing a retention policy.
- No source found on whether `DROP DATABASE` on an overlay/ZFS-backed Docker volume leaves recoverable blocks; provider-specific and not answerable from docs.

---

## Q9. Onboarding to operations: the per-tenant inventory, the control plane, and the runbooks that get used

### Takeaway
One control-plane database (`paroll_control`, small, always connected, backed up first) is the source of truth for every per-tenant artefact. Every ops action — migrate, back up, suspend, restore, delete, shard — should be a row-driven command over that table, never a hand-typed `psql` session. If a fact about a tenant is not in the table, it does not exist.

### Cited Findings
- Per-tenant isolation only pays off if each tenant's resources are tracked as one unit ("clear ownership. Every table has exactly one owning role"), which is the argument for a control plane rather than convention — [OneEnv](https://blog.oneenv.io/articles/database-per-service-on-postgresql-schemas-roles-and-limits)
- Postgres roles are **cluster-wide**: a role created for one tenant is visible from every database in the cluster, even though its privileges are per-database — so leaked credentials are cluster-scoped, and role hygiene (one role per tenant, `REVOKE ALL ... FROM PUBLIC`, no `CREATEDB`/`CREATEROLE`) is an operational control, not a nicety — [SME Cookbook](https://postgresql.codeguides.io/installation-cluster-basics/the-postgresql-cluster/)
- `pg_database_size(datname)` and `pg_stat_database` give per-tenant storage and activity without touching tenant data — [PG16 monitoring](https://www.postgresql.org/docs/16/monitoring-stats.html)
- Django management commands are the natural home for fleet operations (`--database` alias per tenant) — [Django custom management commands](https://docs.djangoproject.com/en/5.1/howto/custom-management-commands/)

### Control-plane schema
```sql
CREATE TABLE tenant (
  id             bigserial PRIMARY KEY,
  slug           text UNIQUE NOT NULL,          -- 'acme' (subdomain, immutable)
  company_name   text NOT NULL,
  db_name        text UNIQUE NOT NULL,          -- 't_7f3a9c21'
  db_user        text UNIQUE NOT NULL,          -- 't_7f3a9c21'
  db_host        text NOT NULL DEFAULT 'db',    -- shard pointer for Q7
  db_password_enc bytea NOT NULL,               -- pgcrypto / app-level KMS
  redis_prefix   text NOT NULL,                 -- 't:7f3a9c21:'
  media_prefix   text NOT NULL,                 -- '/srv/paroll/media/7f3a9c21'
  queue          text NOT NULL DEFAULT 'default',
  plan           text NOT NULL,                 -- trial|starter|growth|enterprise
  status         text NOT NULL,                 -- provisioning|active|suspended|pending_deletion|deleted
  app_version    text,                          -- image tag last successful
  schema_version text,                          -- release id from migrate_fleet
  flags          jsonb NOT NULL DEFAULT '{}',
  storage_bytes  bigint NOT NULL DEFAULT 0,
  db_bytes       bigint NOT NULL DEFAULT 0,
  concurrency_limit int NOT NULL DEFAULT 4,     -- pgbouncer / app budget
  payment_ref    text,                          -- Paystack reference
  created_at     timestamptz DEFAULT now(),
  activated_at   timestamptz,
  suspended_at   timestamptz,
  delete_after   date,
  deleted_at     timestamptz,
  last_backup_at timestamptz
);
CREATE TABLE tenant_event (
  id bigserial PRIMARY KEY, tenant_id bigint REFERENCES tenant(id),
  at timestamptz DEFAULT now(), kind text, detail jsonb, actor text
);
CREATE TABLE tenant_migration_log (
  tenant_id bigint, release text, started timestamptz, finished timestamptz,
  ok boolean, error text, PRIMARY KEY (tenant_id, release)
);
```
`tenant_event` is append-only (`REVOKE UPDATE, DELETE`), because it is your incident timeline, your deletion evidence, and your onboarding audit in one place.

### Provisioning: the ordered, idempotent sequence
```
1  Paystack/Flutterwave webhook verified (signature, amount, reference) -> tenant row status='provisioning'
2  slug + db identifiers generated from secrets.token_hex(4)   (never from the company name)
3  CREATE ROLE / CREATE DATABASE ... TEMPLATE template_tenant  (~300 ms)
4  ALTER DATABASE/ROLE ... SET (statement_timeout, work_mem, temp_file_limit, ...)
5  mkdir -p /srv/paroll/media/<prefix> ; chown app
6  seed: admin user, chart of accounts, Nigerian PAYE bands, default payroll calendar
7  Caddy: nothing to do (wildcard DNS + wildcard cert)
8  tenant.status='active' ; tenant_event('provisioned') ; email the owner (Postmark template)
9  first login -> onboarding wizard
```
Every step must be safe to re-run: if step 6 fails after step 3, the retry must detect the existing DB (`SELECT 1 FROM pg_database WHERE datname=...`) and continue, not fail on `CREATE DATABASE`. Wrap the whole thing in a Celery task on the `critical` queue with `max_retries=3`, and page on final failure — a customer who paid and got no workspace is a refund and a bad review.

### Weekly ops review (30 minutes, all from one SQL file)
```sql
-- fleet health
SELECT status, count(*) FROM tenant GROUP BY 1;
SELECT count(*) FILTER (WHERE schema_version <> '2026.12.1') AS drifted,
       count(*) FILTER (WHERE last_backup_at < now()-interval '26 hours') AS unbacked_up
FROM tenant WHERE status='active';
SELECT slug, pg_size_pretty(db_bytes) FROM tenant ORDER BY db_bytes DESC LIMIT 10;
SELECT slug, pg_size_pretty(storage_bytes) FROM tenant ORDER BY storage_bytes DESC LIMIT 10;
SELECT datname, sum(blks_hit)*100.0/nullif(sum(blks_hit+blks_read),0) AS cache_hit_pct,
       sum(deadlocks) AS deadlocks, sum(temp_bytes)/1e9 AS temp_gb
FROM pg_stat_database WHERE datname LIKE 't\_%' GROUP BY 1 ORDER BY temp_gb DESC LIMIT 10;
SELECT datname, count(*) FROM pg_stat_activity WHERE datname LIKE 't\_%' GROUP BY 1 ORDER BY 2 DESC;
```
Plus: restore drill result, WAL archive failures (`pg_stat_archiver`), disk trend, top-5 slow queries (`pg_stat_statements` joined to tenant), open incidents from `tenant_event`.

### Runbooks to write on day one (each ≤ 1 page, each with copy-pasteable commands)
| Incident | First action | Verification |
|---|---|---|
| "Tenant says data is missing" | find newest good dump; restore to `_restore`; diff row counts | customer confirms, then swap names |
| "Tenant's payroll run hangs" | `pg_stat_activity` for that datname; `pg_cancel_backend`; check `temp_bytes` and missing index | run completes < 60 s |
| "Everyone is slow" | `top`, `iostat -x 5`, `pg_stat_activity` grouped by datname, `docker stats` | identify hog, apply per-role timeout, or `KILL` pool |
| "Disk > 85%" | `du -sh /var/lib/docker/* /var/lib/postgresql/data/pg_wal /srv/paroll/media`, prune logs, force checkpoint, move media | df < 75% |
| "Backup failed" | `pgbackrest check`, `pg_stat_archiver`, B2 key validity, disk space | `pgbackrest info` shows recent backup |
| "Deploy broke everything" | `docker compose up -d` with previous `IMAGE_REF`, confirm old code works on migrated schema | 5xx back to baseline |
| "Signup paid but no workspace" | find `tenant_event`, re-run provisioning task, or provision manually from template | customer logs in |
| "Tenant requests deletion" | Q8 sequence; export first, then 30-day timer | certificate emitted |
| "Pgbouncer 'no more connections allowed'" | `SHOW POOLS`, raise `max_db_connections` for that DB, `KILL` stuck pool | new logins succeed |
| "Certificate expired / rate-limited" | confirm wildcard cert, `caddy reload`, check DNS-01 creds | HTTPS 200 |

Onboarding *the human*: a single `ops/README.md` in the infra repo with (a) how to get the secrets, (b) the 10 commands above, (c) who to call, (d) the DR runbook from Q6. Anything that lives only in the owner's head is a single point of failure that no amount of Postgres tuning fixes.

### Inferences
- The control plane will become a **second single point of failure** if you let tenant request paths read it synchronously on every request. Cache the tenant row in Redis (`t:<id>:meta`, TTL 60 s, invalidated on write) so a control-plane hiccup degrades to stale metadata rather than a site-wide 500.
- Provisioning is the highest-risk code in the system because it runs *after money has been taken* and touches five subsystems (DB, storage, cache, queue, email). Write it as a saga with compensating actions and a manual "finish provisioning" button before you write a single line of marketing copy.
- Expect 1-3 % of signups to fail provisioning for environmental reasons (slug collision, disk full mid-create, template DB locked by a migration). At 500 tenants that is ~10 support tickets; the runbook and the idempotency are what keep them cheap.

### Gaps
- No source found for a "tenant inventory / control-plane" pattern in DB-per-tenant Django SaaS at this scale; the schema above is my synthesis of the isolation requirements with Django management-command mechanics, not a cited design.
- The Nigerian PAYE/pencom/ITF seeding content (step 6) is payroll-domain, out of scope for this researcher.
