# Security, No-Leak Guarantees and Compliance for a Database-per-Tenant Payroll SaaS (single VPS, Nigeria-first)

Scope note: Paroll today = Django 5.1, Postgres 16, Redis 7, Celery + django-celery-beat, Channels/Daphne, DRF, one Linux VPS, docker-compose, shared schema scoped by `Company` FK and `company.middleware.ActiveCompanyMiddleware`. Target = self-serve signup → auto-provisioned Postgres DB per tenant + Redis namespace + media prefix + isolated job execution, same VPS, no k8s, no managed DB. Everything below assumes that migration and is written for a 1–5 person team.

---

## 1. Threat model for database-per-tenant on one host

### Takeaway
Database-per-tenant removes the *class* of bug that hurts most (a missing `WHERE company_id = …` in shared tables) but replaces it with a smaller, sharper set: wrong-connection routing, credential scope, context loss in async/background paths, and operator access. Each of those is testable in CI; the only threat a small team cannot fully close on one VPS is host root / provider-level access, so that must be handled contractually and with app-level encryption rather than pretended away.

### Cited Findings
- OWASP's Multi-Tenant Cheat Sheet (current revision, includes RLS/connection-reuse guidance added after the 2024 proposal) states a single vulnerability "can expose all tenants' data", and prescribes: derive tenant context from server-verified identity + current membership; treat client-supplied tenant IDs as *selectors only*; bind tenant context per transaction; never serve tenant requests through a superuser/`BYPASSRLS` role; include tenant in cache keys; classify async work as global/tenant-scoped/cross-tenant; partition object storage by tenant and reject `..`; test isolation through the same role/pooling path as production — [OWASP Multi-Tenant Application Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- OWASP ASVS 5.0 requirement 8.4.1 requires cross-tenant controls such that "consumer operations will never affect tenants with which they do not have permissions to interact"; the API Security Top 10 ranks Broken Object Level Authorization (BOLA) #1 — [ASVS](https://owasp.org/www-project-application-security-verification-standard/), [API Top 10 2023 A1](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/)
- Real cross-tenant incident: Asana's MCP server (launched 1 May 2025) leaked data across workspaces on 4 June 2025 because "tenant scoping had been lost" in a new query surface; ~1,000 customers notified, service taken offline 5 June, restored 17 June after fixing authorization logic — [Safeguard.sh analysis](https://safeguard.sh/resources/blog/asana-mcp-cross-tenant-data-leak-2025), [Nudge Security](https://www.nudgesecurity.com/post/asana-mcp-server-data-exposure-incident)
- Real cross-tenant incident: tl;dv — "any authenticated tl;dv user can query every meeting across every account on the platform" (AI notetaker, cross-tenant meeting exposure) — [ShadowLock incident list](https://shadowlock.io/resources/shadow-ai-incidents) (secondary aggregator; treat as corroboration only)
- Token/connector compromise cascades across tenants: Salesloft Drift → Salesforce tenants (Cloudflare exfiltrated 12–17 Aug 2025, detected 25 Aug) — the lesson for Paroll is that *outbound* integrations are a tenant-isolation surface, not just inbound requests — [Cloudflare incident writeup](https://blog.cloudflare.com/response-to-salesloft-drift-incident)
- The standard pen-test method for this class is the "two-tenant rule": create tenants A and B, record every request carrying an identifier (object ID, tenant ID, filename, job ID, invite token), replay with A's session + B's identifiers across API, exports, file downloads, search and background jobs, in both directions and for every role — [DeepStrike](https://deepstrike.io/blog/saas-penetration-testing), [Qatronic](https://qatronic.com/blog/one-query-away-from-a-data-breach-testing-tenant-isolation-in-multi-tenant-saas)
- OWASP explicitly warns that `FORCE ROW LEVEL SECURITY` does *not* constrain superusers or `BYPASSRLS` roles, and that a `SET` (session-scoped) tenant variable can be inherited by the next request over a reused pooled connection — [PostgreSQL Row Security Policies](https://www.postgresql.org/docs/16/ddl-rowsecurity.html), [OWASP MT cheat sheet §2](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)

### Threat → control → proof (the checklist to implement)

| # | Threat | Concrete attack path | Control (defence) | Test that proves it |
|---|---|---|---|---|
| 1 | Cross-tenant read via routing bug | A view calls `Payslip.objects.all()` while the process is still bound to the previous tenant's connection | (a) one Django DB alias `tenant` whose `settings_dict` is rewritten per request; (b) `execute_wrapper` guard asserts `connection.settings_dict["NAME"] == ctx.tenant.db_name` and raises `TenantConnectionMismatch`; (c) connection closed in `finally` | `pytest -m isolation` test that issues two requests on one thread (A then B) and asserts B never sees A's rows; unit test that unbound query raises |
| 2 | Leaked connection string | `.env` in a leaked backup / `docker inspect` / traceback | scram-sha-256; per-tenant role `r_<id>`; `REVOKE CONNECT … FROM PUBLIC` + `GRANT CONNECT` only on own DB; pg_hba line pinning `(database,user)` pair; creds encrypted (Fernet/AES-GCM) in control DB under a KEK that lives only in `/run/secrets`; `django.db.backends` logger at WARNING so DSN never logs | test connects with tenant A's creds to tenant B's DB and asserts `psycopg.OperationalError: permission denied for database`; `manage.py check --deploy` asserts no DSN in settings repr |
| 3 | SSRF → internal Postgres/Redis or cloud metadata | "Import logo from URL", webhook test button, PDF/HTML render fetching remote CSS | outbound allowlist (Paystack, Flutterwave, SMTP host only); resolve DNS then connect to the *IP*, rejecting RFC1918/loopback/link-local/`169.254.169.254`; no user-supplied URLs in `<img>` fetched server-side; WeasyPrint/wkhtmltopdf run in a network-less container (`network_mode: none`) with `--disable-local-file-access` | test posts `http://127.0.0.1:5432`, `http://[::1]`, `http://169.254.169.254/`, and a DNS-rebind domain; all must 400 before any socket connect (assert via `pytest-socket` blocking all but allowlisted) |
| 4 | Tenant confusion in background jobs | Shared worker picks up a task whose payload lacks/forges `tenant_id`; retry re-runs under a different tenant | `TenantTask` base class: `apply_async` stamps `tenant_id` header from the contextvar; `before_start` rejects (`Reject`) if header missing or tenant inactive; idempotency keys namespaced `t:<id>:…`; queue named `t.<id>.celery`; ACL-limited Redis user | test dispatches a task with no header → asserts `Reject`; test manually publishes a tenant-A task to tenant-B's queue and asserts worker rejects |
| 5 | Cache key collision | `cache.set(f"payroll:{period}", …)` shared across tenants; or user IDs collide across tenants | `KEY_FUNCTION` that raises `TenantNotBound` when no tenant in context and prefixes `t:<id>:v<version>:`; separate cache alias `control` for platform data; Redis ACL `~t:<id>:*` | test sets key under A, reads under B, asserts miss; test calling cache with no context raises |
| 6 | Log bleed | One JSON log stream, `tenant` field optional → support engineer greps and sees all payroll; tracebacks include salary in locals | structlog + `contextvars` binding (`tenant_id`, `actor_id`, `request_id`) with a processor that **hard-fails** if `tenant_id` absent outside the public-path allowlist; redaction processor for BVN/NIN/account/salary; Sentry `send_default_pii=False` + `before_send` scrubber | canary test: request carrying `CANARY-<uuid>` then `grep` the log sink; assert canary absent from any log line of other tenants; assert every line parses with a `tenant_id` key |
| 7 | Backup restored into the wrong DB | Operator runs `pg_restore -d t_bravo` on tenant Alpha's dump "to check something" | per-tenant logical dump encrypted to a per-tenant `age` recipient; manifest with `{tenant_id, dump_sha256, created_at}` HMAC-signed; restore script refuses unless `--target-tenant` matches manifest *and* target name is `restore_<id>`; restore writes an audit row before/after | weekly automated drill: restore A into scratch, assert `SELECT count(*) FROM payslip WHERE company_id <> '<A>'` = 0 and canary B string absent; assert dump with tampered manifest is rejected |
| 8 | Admin/support impersonation | Staff `is_superuser` in Django admin reading payroll without the customer knowing | staff exist only in control DB; tenant data reachable only through a `SupportGrant` (tenant_id, actor, reason, consent_ref, expires_at ≤ 60 min) that middleware requires; banner in UI; every request audit-logged; no shared tenant DB credentials given to humans | test: staff session without grant → 403 on every tenant URL; grant for A → 403 on B; expired grant → 403 |
| 9 | Shared Redis pub/sub / channel leakage | `group_send("payroll", …)` where two tenants both use group `payroll`; or one Redis logical DB for all | group names always `t:<tenant_uuid>.<room>`; `channels_redis` `prefix="paroll:<env>"`; per-tenant ACL user so a compromised worker can only touch its own keys; `group_add` only after tenant assertion in `connect()` | `WebsocketCommunicator` connect as A, `group_send` to B's group, `receive_nothing(timeout=1)`; also assert a consumer with no tenant in scope closes 4403 |
| 10 | WebSocket authz | Long-lived socket stays open after user is removed from the company / tenant suspended | re-check membership on every inbound frame for mutating actions; close sockets on `tenant.suspended` / role change via a control-plane signal; `OriginValidator` + session auth only | test suspends tenant, asserts open socket receives close frame within 1s; test removed user's frame → 4403 |
| 11 | File path traversal in media | `?path=../../t_other/docs/payslip.pdf`; uploaded filename `..%2f..%2f`; tenant-prefix confusion `tenants/acme` matching `tenants/acme-west` | storage key fully server-generated: `<tenant_uuid>/<uuid4>.<ext>` (never from filename); serving view resolves `Path(MEDIA_ROOT, name).resolve()` and requires `is_relative_to(MEDIA_ROOT/tenant_uuid)`; files outside webroot, served only by an authenticated view (`FileResponse` or `X-Accel-Redirect` with nginx `internal;`); exact-prefix tenant delete | parametrized tests: `../`, `..%2f`, absolute `/etc/passwd`, `%00`, unicode dot variants, and a name belonging to tenant B → all 400/404, none 200 |
| 12 | Partial provisioning / orphaned resources | Signup webhook fires twice; provision fails after `CREATE DATABASE`; tenant deleted but DB and media remain | idempotent state machine with `pg_advisory_lock(hash(slug))`, per-step rows in `provision_step`, compensating rollback, `tenants.status` enum (`pending→provisioning→active→suspended→deleting→deleted`); deletion is a 7-step job with 30-day grace | test runs the provision endpoint twice concurrently and asserts exactly one DB; test kills the job mid-way and asserts rollback leaves no `t_*` DB; test delete → asserts DB, media prefix, Redis keys, Celery queue all gone |
| 13 | Noisy neighbour / DoS via self-serve | 200 free trials → 200 databases → disk and connection exhaustion | payment/verification before provision; provisioner queue concurrency 1; per-role `statement_timeout=30s`, `idle_in_transaction_session_timeout=10s`, `work_mem=8MB`, per-DB `temp_file_limit=2GB`; disk >80% alarm blocks new provisioning | load test provisioning 20 tenants; assert `max_connections` never exceeded and p95 web latency unaffected (<2×) |
| 14 | Wrong-DB migration | `migrate` run against one DB, silently skipped on 40 others → drift | `migrate_tenants` command: canary tenant first, then batches of 5; records applied migration hashes per tenant in control DB; refuses to continue if a tenant's plan differs from canary | CI job asserts `django_migrations` checksum identical across canary + 2 sample tenants after migrate |
| 15 | Email/notification cross-send | Reset link built from request host while tenant context is wrong; template cache shared | emails rendered with explicit `tenant` argument (no ambient lookup); reset tokens bound to `(tenant_id, user_id)` and validated against tenant; template fragment cache keys include tenant | test: request reset for A's email on B's host → generic 200, no email, no token usable on A; test token from A on B host → 400 |

### Inferences
- **Threats 1, 4, 5, 9, 10, 15 are all the same root cause** — implicit ambient tenant — so one mechanism (a contextvar that raises when unset, plus a DB-level assertion) covers six rows of the table. Build that first; it has the highest control-per-line ratio.
- **Threat 2 is the one that survives a correct application.** In silo mode a leaked DSN is the whole tenant; therefore the *database boundary itself* must reject cross-DB use (CONNECT revocation + pg_hba pinning), not the app.
- **Threat 7 is the most likely real-world breach in a small team** because restores are done under stress at 2 a.m. by one person. Treat the restore script as production code with tests and a mandatory `--target-tenant` + HMAC manifest.
- **Threat 8 (support) is a sales problem as much as a security one.** Nigerian enterprise buyers ask "can your staff see our salaries?" — a verifiable break-glass design with customer-visible consent is a differentiator, not just a control.
- Threat 14 (migration drift) creates *silent* divergence; drift is how "tenant B's DB is missing a column, so someone wrote a script that reads tenant A's" starts.

### Gaps
- No public, detailed post-mortem was found for a *payroll* vendor cross-tenant leak; the closest analogues are Asana MCP (authorization logic) and tl;dv (query scoping). Payroll-specific breach narratives are usually disclosed as "unauthorised access" without root cause.
- No authoritative benchmark found for "how often small SaaS companies suffer cross-tenant leaks"; do not quote a frequency statistic.

---

## 2. Defense in depth in Postgres: role-per-tenant, REVOKE, RLS even in silo mode

### Takeaway
Give each tenant DB a *non-owner* login role that can connect to exactly one database, make the owner a separate migration-only role, revoke `CONNECT` from `PUBLIC` everywhere, pin `(database, user)` in `pg_hba.conf`, and still enable `FORCE ROW LEVEL SECURITY` keyed on `current_setting('app.company_id')` with no `missing_ok` — so an unset tenant raises instead of returning all rows. This costs ~15 lines of SQL per tenant and is the difference between "a bug leaks one tenant" and "a bug leaks nothing".

### Cited Findings
- `FORCE ROW LEVEL SECURITY` makes policies apply to the table owner but **not** to superusers or roles with `BYPASSRLS`; therefore the request-path role must be neither — [PostgreSQL docs, Row Security Policies](https://www.postgresql.org/docs/16/ddl-rowsecurity.html)
- `current_setting('app.x')` without `missing_ok => true` raises an error when the setting is absent — a deliberate fail-closed choice; `set_config(name, value, true)` and `SET LOCAL` scope the value to the current transaction, whereas plain `SET` persists for the session and can leak across pooled requests — [PostgreSQL: SET](https://www.postgresql.org/docs/16/sql-set.html), [system admin functions](https://www.postgresql.org/docs/16/functions-admin.html#FUNCTIONS-ADMIN-SET)
- `REVOKE ALL ON DATABASE … FROM PUBLIC` then `GRANT CONNECT` only to the intended role, and `REVOKE ALL ON SCHEMA public FROM PUBLIC`, are the documented pattern; PostgreSQL 15+ already removed `CREATE` on `public` from `PUBLIC` and made the schema owned by `pg_database_owner`, but existing clusters and `TEMPLATE`-copied DBs still need explicit grants — [REVOKE](https://www.postgresql.org/docs/16/sql-revoke.html), [GRANT](https://www.postgresql.org/docs/16/sql-grant.html), [Schemas](https://www.postgresql.org/docs/16/ddl-schemas.html), [PG15 release notes](https://www.postgresql.org/docs/16/release-15.html)
- `pg_hba.conf` matches on database *and* user, so a line `hostssl t_x r_x …` rejects `r_x` connecting to any other database — [PostgreSQL pg_hba.conf](https://www.postgresql.org/docs/16/auth-pg-hba-conf.html)
- OWASP's coverage test: derive the tenant-scoped table list from the schema, compare against `pg_class.relrowsecurity`/`relforcerowsecurity` and `pg_policies`, and fail when a new table has no classification or policy; also assert the deployed role has `rolsuper=false` and `rolbypassrls=false` from `pg_roles` — [OWASP MT cheat sheet §2 "Verify Tenant Isolation"](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- OWASP recommends scoping tenant context to the transaction and re-establishing it for every transaction, never assuming a borrowed connection is clean — same source.
- Provisioning with `CREATE DATABASE … TEMPLATE template_tenant` is the cheap way to get a pre-migrated DB in ~1 s instead of 30–60 s of `migrate`; `template_tenant` must have `datallowconn = false` — [CREATE DATABASE](https://www.postgresql.org/docs/16/sql-createdatabase.html)

### Implementation notes

Provisioning SQL (run as `paroll_provisioner`, which has `CREATEDB`/`CREATEROLE` but **not** `SUPERUSER`, from a provisioning worker only — never from web):

```sql
-- 1. database from pre-migrated template (fast path)
CREATE DATABASE t_7f3a9c2b14d0 TEMPLATE template_tenant OWNER paroll_migrator;

-- 2. no public access, ever
REVOKE ALL ON DATABASE t_7f3a9c2b14d0 FROM PUBLIC;
REVOKE ALL ON DATABASE postgres      FROM PUBLIC;   -- once, cluster-wide
REVOKE ALL ON DATABASE template1     FROM PUBLIC;   -- once, cluster-wide

-- 3. least-privilege login role
CREATE ROLE r_7f3a9c2b14d0 LOGIN PASSWORD :'pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT CONNECT, TEMPORARY ON DATABASE t_7f3a9c2b14d0 TO r_7f3a9c2b14d0;

-- 4. blast-radius caps (per role, survive reconnects)
ALTER ROLE r_7f3a9c2b14d0 SET statement_timeout = '30s';
ALTER ROLE r_7f3a9c2b14d0 SET idle_in_transaction_session_timeout = '10s';
ALTER ROLE r_7f3a9c2b14d0 SET work_mem = '8MB';
ALTER ROLE r_7f3a9c2b14d0 SET search_path = public;
ALTER DATABASE t_7f3a9c2b14d0 SET temp_file_limit = '2GB';

-- 5. schema privileges (inside the DB)
\c t_7f3a9c2b14d0
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO r_7f3a9c2b14d0;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES    IN SCHEMA public TO r_7f3a9c2b14d0;
GRANT USAGE, SELECT                  ON ALL SEQUENCES IN SCHEMA public TO r_7f3a9c2b14d0;
ALTER DEFAULT PRIVILEGES FOR ROLE paroll_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES    TO r_7f3a9c2b14d0;
ALTER DEFAULT PRIVILEGES FOR ROLE paroll_migrator IN SCHEMA public
  GRANT USAGE, SELECT                  ON SEQUENCES TO r_7f3a9c2b14d0;

-- 6. RLS, belt and braces (company_id == tenant uuid)
ALTER TABLE payroll_payslip ENABLE ROW LEVEL SECURITY;
ALTER TABLE payroll_payslip FORCE  ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON payroll_payslip
  FOR ALL TO r_7f3a9c2b14d0
  USING      (company_id = current_setting('app.company_id')::uuid)
  WITH CHECK (company_id = current_setting('app.company_id')::uuid);
```

Second layer — reject cross-tenant *writes* even if a bug picked the right DB but the wrong company (e.g. data imported from the legacy shared DB):

```sql
CREATE OR REPLACE FUNCTION assert_company_id() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('app.company_id') IS NULL THEN
    RAISE EXCEPTION 'tenant context missing';
  END IF;
  IF NEW.company_id <> current_setting('app.company_id')::uuid THEN
    RAISE EXCEPTION 'cross-tenant write blocked: % != %',
      NEW.company_id, current_setting('app.company_id');
  END IF;
  RETURN NEW;
END $$;
-- attach to every tenant-owned table from the model registry, generated by a migration
```

`pg_hba.conf` (generated per tenant at provision time, then `SELECT pg_reload_conf()`):

```
# TYPE   DATABASE              USER                  ADDRESS           METHOD
hostssl  t_7f3a9c2b14d0        r_7f3a9c2b14d0        172.28.0.0/16     scram-sha-256
hostssl  all                   all                   0.0.0.0/0         reject
local    all                   postgres                                peer
```

Tradeoffs to accept deliberately:
- **100 tenants × 1 hba line**: fine; `pg_reload_conf()` is cheap and does not drop connections. Alternative if lines grow past ~500: a single `hostssl all all` line + CONNECT-only grants (weaker, because a leaked role can *authenticate* but not connect — still blocks reads).
- **Role-per-tenant vs shared app role**: shared role = one credential to leak, simpler ops; role-per-tenant = the DB itself enforces the boundary and `pg_stat_activity`/logs show `u@d` so the audit trail is per tenant (`log_line_prefix = '%m [%p] %q%u@%d/%a '`). For payroll, take the per-tenant role.
- **RLS in silo mode** costs ~1–3% on hot queries and one extra `set_config` per transaction; it buys you protection against (a) restoring a dump into the wrong DB, (b) a future shared "analytics" DB, (c) a `psql` session by an engineer who forgot `WHERE`. Keep it.
- **`company_id` must equal the tenant UUID** (not a random per-DB UUID) so a contaminated restore is detectable by a single `count(*) where company_id <> :tenant`.
- **Do not** put `paroll_migrator` credentials in the web container; migrations run as a one-shot container (`docker compose run --rm migrate`).

### Gaps
- No benchmark found quantifying RLS overhead on Django/Postgres 16 specifically; the 1–3% figure is an engineering estimate, not a cited measurement — measure with `pgbench` before quoting it to a customer.

---

## 3. Tenant context propagation in Django: middleware, DRF, Celery, Channels, commands

### Takeaway
Make tenant binding *ambient but unignorable*: one `contextvars.ContextVar` set by middleware, an ORM router that sends tenant apps to the `tenant` alias, a DB `execute_wrapper` that asserts the alias' `NAME` matches the context, and base classes (`TenantTask`, `TenantCommand`, `TenantConsumer`, `TenantManager`) that raise rather than default. The single most important detail is `connections["tenant"].close()` in `finally` plus `set_config(..., true)` inside `transaction.atomic()` — that combination is what prevents the pooled-connection leak OWASP warns about.

### Cited Findings
- `contextvars` is the correct mechanism for async-safe implicit context; `threading.local` breaks under ASGI because a coroutine can resume on a different thread and Django's sync views run in a thread pool — [Python contextvars](https://docs.python.org/3/library/contextvars.html); OWASP warns to bind context early and never let downstream components substitute unverified input — [OWASP MT cheat sheet §1](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- Django provides `connection.execute_wrapper()` specifically to instrument every query executed through a connection — the right hook for a fail-closed tenant assertion — [Django: Database instrumentation](https://docs.djangoproject.com/en/5.1/topics/db/instrumentation/)
- Django's persistent connections (`CONN_MAX_AGE`) reuse connections across requests; with a per-request tenant you want either `CONN_MAX_AGE=0` or an explicit close, or you inherit the previous request's session state — [Django: Connection management](https://docs.djangoproject.com/en/5.1/ref/databases/#connection-management)
- Django sessions/CSRF cookies set with `SESSION_COOKIE_DOMAIN` are shared across subdomains; for `acme.paroll.ng` vs `bravo.paroll.ng` you must leave it `None` (host-only) so a session cookie for one tenant is not even sent to another — [Django settings reference](https://docs.djangoproject.com/en/5.1/ref/settings/#session-cookie-domain)
- Celery supports custom task base classes and `before_start`/`on_failure` hooks — the place to validate and bind tenant context and to reject work that arrives without it — [Celery: Custom task classes](https://docs.celeryq.dev/en/stable/userguide/tasks.html#custom-task-classes)
- Channels consumers get `scope`; authorization must be re-checked at connect *and* on mutating frames; group names must be unguessable/namespaced — [OWASP WebSocket Security Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html), [Channels docs](https://channels.readthedocs.io/en/latest/), [channels_redis](https://github.com/django/channels_redis)
- OWASP: async work must be classified global / tenant-scoped / explicitly cross-tenant; consumers must re-establish tenant context and re-authorize because a delayed job's original authorization may be stale — [OWASP MT cheat sheet §5](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)

### Implementation notes

**Context + fail-closed guard** (`tenants/context.py`):

```python
import contextvars
_tenant: contextvars.ContextVar = contextvars.ContextVar("paroll_tenant", default=None)

class TenantNotBound(RuntimeError): ...
class TenantConnectionMismatch(RuntimeError): ...

def get_tenant():
    t = _tenant.get()
    if t is None or t.status != "active":
        raise TenantNotBound("no active tenant in context")
    return t

def tenant_guard(execute, sql, params, many, context):
    conn = context["connection"]
    if conn.alias != "tenant":
        return execute(sql, params, many, context)
    t = _tenant.get()
    if t is None:
        raise TenantNotBound(f"query without tenant: {sql[:120]}")
    if conn.settings_dict["NAME"] != t.db_name or conn.settings_dict["USER"] != t.db_user:
        raise TenantConnectionMismatch(
            f"{conn.settings_dict['NAME']} != {t.db_name} while bound to {t.id}")
    return execute(sql, params, many, context)
```

**Router** (so devs write plain `.objects`, and no `using=` discipline is required):

```python
TENANT_APPS = {"payroll", "hr", "accounting", "inventory", "documents", "audit"}

class TenantRouter:
    def db_for_read(self, model, **h):
        return "tenant" if model._meta.app_label in TENANT_APPS else "default"
    db_for_write = db_for_read
    def allow_migrate(self, db, app_label, **h):
        return (db == "tenant") == (app_label in TENANT_APPS)
    def allow_relation(self, a, b, **h):
        return (a._meta.app_label in TENANT_APPS) == (b._meta.app_label in TENANT_APPS)
```

**Middleware** (order: `TenantMiddleware` before `AuthenticationMiddleware`; tenant is resolved from the *Host*, never from a header or session):

```python
class TenantMiddleware:
    PUBLIC_PREFIXES = ("/health", "/static", "/webhooks/paystack", "/signup", "/")

    def __call__(self, request):
        host = request.get_host().split(":")[0].lower()
        tenant = tenant_cache.get(host)          # control DB lookup, 60s TTL
        if tenant is None:
            if request.path.startswith(self.PUBLIC_PREFIXES):
                return self.get_response(request)   # control-plane only
            raise Http404
        token = _tenant.set(tenant)
        conn = connections["tenant"]
        try:
            if conn.settings_dict["NAME"] != tenant.db_name:
                conn.close()
                conn.settings_dict.update(NAME=tenant.db_name, USER=tenant.db_user,
                                          PASSWORD=secrets.get_db_password(tenant))
            with transaction.atomic(using="tenant"), \
                 conn.execute_wrapper(tenant_guard):
                with conn.cursor() as c:
                    c.execute("SELECT set_config('app.company_id', %s, true)",
                              [str(tenant.id)])
                request.tenant = tenant
                return self.get_response(request)
        finally:
            _tenant.reset(token)
            conn.close()          # non-negotiable under ASGI thread reuse
```

`ATOMIC_REQUESTS=False` on the `tenant` alias (we own the transaction), `CONN_MAX_AGE=0`, `OPTIONS={"connect_timeout": 3}`, `CONN_HEALTH_CHECKS=True`.

**Celery** — tenant in the message, validated at start, and one queue per tenant:

```python
class TenantTask(Task):
    acks_late = True
    reject_on_worker_lost = True

    def apply_async(self, args=None, kwargs=None, **opts):
        opts.setdefault("headers", {})["tenant_id"] = str(get_tenant().id)
        opts["queue"] = f"t.{get_tenant().id}.celery"
        return super().apply_async(args, kwargs, **opts)

    def before_start(self, task_id, args, kwargs):
        tid = getattr(self.request, "tenant_id", None)   # verify attr on your Celery version
        if not tid:
            raise Reject("task without tenant header", requeue=False)
        tenant = Tenant.objects.get(id=tid)
        if tenant.status != "active":
            raise Reject("tenant not active", requeue=False)
        _tenant.set(tenant)
        connections["tenant"].close()
        connections["tenant"].settings_dict.update(
            NAME=tenant.db_name, USER=tenant.db_user,
            PASSWORD=secrets.get_db_password(tenant))

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error("task_failed", tenant_id=str(_tenant.get().id), exc_info=einfo)

    def after_return(self, *a, **kw):
        connections["tenant"].close()
        _tenant.set(None)
```

Beat: run **one** `celery-beat` against the *control* DB only (`django_celery_beat` lives in the control plane). Per-tenant schedules are rows in the control DB with a `tenant_id` column; a `fanout_periodic` task enumerates active tenants and dispatches each with an explicit header. Never give each tenant its own scheduler — N schedulers on one VPS is unmanageable and each one can drift.

**Channels** — resolve tenant in ASGI middleware from the `Host` header, then assert in the consumer:

```python
class TenantConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        tenant, user = self.scope.get("tenant"), self.scope.get("user")
        if tenant is None or user is None or user.is_anonymous:
            return await self.close(code=4401)
        if not await database_sync_to_async(is_member)(user.id, tenant.id):
            return await self.close(code=4403)
        self.group = f"t.{tenant.id}.{self.room}"
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def payroll_event(self, event):     # only reachable via self.group
        await self.send_json(event["payload"])
```

**Management commands** — no implicit tenant:

```python
class TenantCommand(BaseCommand):
    def add_arguments(self, p):
        p.add_argument("--tenant", required=False)
        p.add_argument("--all-tenants", action="store_true")
        p.add_argument("--yes", action="store_true")

    def handle(self, *a, **o):
        targets = resolve_targets(o)      # raises if neither flag, or both
        for t in targets:
            if not o["yes"] and not confirm(t): continue
            with tenant_scope(t), transaction.atomic(using="tenant"):
                self.handle_tenant(t, *a, **o)
```

Apply the same idea to `dumpdata`, `loaddata`, `createsuperuser`, `shell_plus` (refuse unless `PAROLL_TENANT` env is set).

**Cache**: `KEY_FUNCTION` = `lambda key, prefix, version: f"t:{get_tenant().id}:v{version}:{prefix}:{key}"`; control-plane cache uses a separate `CACHES["control"]` alias with its own function. Redis ACL per tenant (Redis 6+):

```
ACL SETUSER r_7f3a9c2b14d0 on >pass ~t:7f3a9c2b14d0:* ~_kombu.binding.t.7f3a9c2b14d0.* +@all -@dangerous -@admin
```
(the `_kombu.binding.*` grant is required or Celery queue declaration fails — a practical gotcha).

### Inferences
- Under ASGI with sync Django views, the *connection object* is thread-local while the *contextvar* is coroutine-local. Those two facts disagree in exactly the case that leaks: request A's thread finishes, request B is scheduled on the same thread, and `connections["tenant"]` still points at A's DB. The `execute_wrapper` assertion is what converts that silent leak into a 500; the `close()` in `finally` is what prevents it. Ship both.
- Cookie scoping is a real, underrated control: with `SESSION_COOKIE_DOMAIN=None`, a session for `acme.paroll.ng` is simply not sent to `bravo.paroll.ng`, so even a routing bug cannot authenticate the wrong tenant's session.
- Per-tenant queues give you per-tenant backpressure and a natural isolation boundary at the cost of more Redis keys and slightly more worker idle time. For ≤200 tenants on one VPS, run 2–4 workers subscribed to `t.*` via one shared queue plus a premium queue for large tenants, rather than 200 queues.
- `django-celery-beat` in tenant DBs is a trap: it needs a scheduler process per DB and its `PeriodicTask` rows become another place tenant data lives outside the control plane.

### Gaps
- The exact Celery attribute for reading a custom header (`self.request.tenant_id` vs `self.request.headers`) has changed across 5.x releases; verify against the installed version — I did not confirm it for Celery 5.5/5.6 in this research.
- No source found quantifying `contextvars` propagation cost in Daphne at Paroll's concurrency; measure, don't assume.

---

## 4. Automated isolation testing: canaries, poison records, CI gates

### Takeaway
A small team can realistically run a 5-minute cross-tenant suite on every deploy if it is built from three fixtures — two seeded tenants, a canary tenant, and poison rows — plus two static checks (RLS coverage over the live catalog, role privileges). The rest (full-surface replay, pen test) runs nightly or quarterly.

### Cited Findings
- OWASP prescribes four concrete isolation tests: per-table authorization matrix, schema-derived RLS coverage discovery compared with `pg_class`/`pg_policies`, deployed-role privilege assertion (`rolsuper`, `rolbypassrls`), and connection-reuse testing across two tenants — [OWASP MT cheat sheet §2](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- The "two-tenant rule" method: seed A and B, record every identifier-bearing request from A, replay with B's identifiers across API/exports/downloads/webhooks/jobs, both directions, every role — [DeepStrike](https://deepstrike.io/blog/saas-penetration-testing)
- Cross-tenant bugs typically appear in *secondary* surfaces (exports, file downloads, search, async jobs), not the main CRUD path — [Qatronic](https://qatronic.com/blog/one-query-away-from-a-data-breach-testing-tenant-isolation-in-multi-tenant-saas)
- The failure mode to test explicitly is a tenant check against a *client-controlled* parameter (header, query param, body field, token claim), which "faithfully filters the query by whatever tenant ID the attacker chose" — same source; also [Safeguard.sh threat-model notes](https://safeguard.sh/resources/blog/threat-model-a-multi-tenant-saas-tenant-isolation)
- Restore isolation is a named test: "recover one tenant, verify the other tenant's records and objects are absent, and reject a restore request by an unauthorized actor" — [OWASP MT cheat sheet §7](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)

### Implementation notes

Fixtures:
```python
# conftest.py
@pytest.fixture
def tenants(db):                     # clones template_tenant twice, ~1s each
    a, b = provision("alpha"), provision("bravo")
    seed(a, employees=50, payslips=600)
    seed(b, employees=50, payslips=600)
    return a, b

CANARY = "CANARY-7f3a9c2b-9d31-4c0e-8a55-2f0f1f9b1c11"
@pytest.fixture
def canary(tenants):
    t = provision("canary")
    seed_canary(t, marker=CANARY, salary=Decimal("999999999.00"))
    return t
```

Test 1 — replay every identifier across tenants (generated, not hand-listed):
```python
@pytest.mark.isolation
@pytest.mark.parametrize("model,url", tenant_object_urls())   # introspects urlconf + models
def test_cross_tenant_object_404(client, tenants, model, url):
    a, b = tenants
    obj = model.objects.using("tenant").filter(company_id=b.id).first()
    client.force_login(user_of(a))
    r = client.get(url(obj))
    assert r.status_code == 404            # 404, not 403: do not confirm existence
```

Test 2 — connection reuse (the ASGI leak):
```python
@pytest.mark.isolation
def test_context_does_not_leak_across_requests(client, tenants):
    a, b = tenants
    client.force_login(user_of(a)); client.get("/payroll/payslips/")
    client.force_login(user_of(b)); r = client.get("/payroll/payslips/")
    assert a.canary_marker not in r.content.decode()
```

Test 3 — no query without tenant:
```python
@pytest.mark.isolation
def test_unbound_query_raises(db):
    with pytest.raises(TenantNotBound):
        list(Payslip.objects.all())        # router -> "tenant" alias -> guard fires
```

Test 4 — schema-derived RLS coverage (fails when someone adds a table):
```python
@pytest.mark.isolation
def test_every_tenant_table_has_forced_rls(tenant_db):
    expected = {m._meta.db_table for m in tenant_models()}
    rows = dict(cursor.fetchall("""
        SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind='r'"""))
    assert set(rows) - CONTROL_TABLES == expected, "unclassified table"
    assert all(rows[t] for t in expected), [t for t in expected if not rows[t]]
```

Test 5 — role privileges:
```python
def test_request_role_is_unprivileged(tenant_db):
    r = cursor.one("""SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
                      FROM pg_roles WHERE rolname = current_user""")
    assert r == (False, False, False, False)
    assert cursor.one("SELECT has_database_privilege(current_user, %s, 'CONNECT')",
                      [other_tenant_db]) is False
```

Test 6 — canary leak scan on every response (autouse in the isolation mark):
```python
class CanaryScanner:
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        resp = self.get_response(request)
        if getattr(settings, "CANARY_MODE", False) and hasattr(resp, "content"):
            assert CANARY.encode() not in resp.content, "CANARY LEAK"
        return resp
```

Test 7 — poison records. Insert, as `paroll_migrator`, one row per tenant table with `company_id = <a different random uuid>` and `marker='POISON'`. Any query path that returns it means the app filter *and* the RLS policy both failed (or RLS was dropped on that table). Pair with a `pytest` assertion that no list view ever returns `marker='POISON'`.

Test 8 — fuzz IDs in URLs:
```python
@given(st.uuids())
def test_random_uuid_is_404(client, tenants, uuid):
    client.force_login(user_of(tenants[0]))
    assert client.get(f"/api/payslips/{uuid}/").status_code in (404, 400)
```
Add a `--fail-on-500` rule: an unhandled `TenantConnectionMismatch` must never be swallowed into a 500 in production (return a generic 500 page *and* alert).

Every-deploy gate (target < 6 minutes on the VPS):
```yaml
# .github/workflows/ci.yml (or a local pre-push hook)
- run: python manage.py check --deploy --fail-level WARNING
- run: pytest -m isolation -q --reuse-db --create-db-per-tenant   # ~4 min, 60-80 tests
- run: python manage.py audit_tenant_schema --all --fail          # RLS + role + grants
- run: python manage.py check_no_public_connect                   # has_database_privilege sweep
- run: bandit -r apps -ll -q
- run: pip-audit -r requirements.lock
```
Nightly: full-surface replay across all GET/POST endpoints for both tenants, restore drill, `pg_dump`/`pg_restore` round-trip, canary grep of the log sink.
Quarterly: external pen test scoped to tenant isolation (see §9 checklist) or a structured internal two-tenant exercise.

Pen-test checklist for Paroll specifically (give this to the tester):
1. Two tenants, three roles each (owner, HR, employee) → 36-session matrix.
2. Every `/api/*` object route with swapped UUIDs, including `?company=`, `?tenant=`, `X-Company-ID`, `X-Tenant-ID`.
3. Export endpoints (CSV/XLSX/PDF payslips, bank schedule) — the classic leak.
4. File download/signed URLs, including expired and re-signed.
5. WebSocket: subscribe to another tenant's group name, and to a guessed room.
6. Password reset and invite tokens across hosts.
7. Support-grant flows: forge grant, reuse after expiry, use on another tenant.
8. Background job triggers (recalculate payroll, send payslips) with another tenant's object IDs.
9. Paystack webhook replay with a different `metadata.tenant` claim.
10. Subdomain handling: `acme.paroll.ng.evil.com`, `ACME.paroll.ng`, deleted tenant's subdomain, `Host` header injection.

### Inferences
- The highest-yield single test is #1 (generated URL replay): it costs ~40 lines of introspection and catches the IDOR class that OWASP ranks #1. The second is #4 (schema-derived RLS coverage), because it fails *when a developer adds a model*, which is exactly when isolation regresses.
- Canary strings are worth more than assertions because they survive refactors and catch leaks in places you did not think to assert (emails, PDFs, error pages, Sentry events).
- A 60-test suite at ~4 minutes is realistic with `--reuse-db` and template-cloned tenant DBs; without template cloning it becomes 15+ minutes and the team will disable it.
- Anything not in CI will rot. Put the RLS coverage test in CI, not in a runbook.

### Gaps
- No published, reusable open-source Django "cross-tenant test harness" was found; `django-tenants` has schema-switching tests but not a two-tenant replay generator. Budget ~2 days to build `tenant_object_urls()`.
- No data found on realistic CI runtime for per-tenant DB fixtures on a 2-vCPU runner; the 4-minute estimate is a design target.

---

## 5. Secrets, key management and encryption at rest on one VPS

### Takeaway
SOPS+age (or Docker secrets from files) is the right answer at this scale; Vault is not. Use envelope encryption: a KEK from `/run/secrets` wraps one DEK per tenant; the DEK encrypts only high-risk identifiers (BVN, NIN, bank account, next-of-kin phone) at the application layer, while salaries stay plaintext-but-disk-encrypted so payroll aggregates and reports still work. Backups get their own per-tenant key so a dump plus a stolen disk is still useless, and deleting the key is your crypto-shred for erasure.

### Cited Findings
- OWASP: generate tenant credentials with a CSPRNG (≥128 bits), return once, store only a hash; separate keys per tenant "when the risk or compliance model requires cryptographic isolation"; apply retention/deletion policy to "active stores, caches, object versions, replicas, exports, backups, and encryption keys"; delete a tenant key only after every copy encrypted under it has passed retention — [OWASP MT cheat sheet §7](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- Application-level encryption "offers the most flexibility" and means "the database need never be aware of the second key", at the cost of key-management overhead and loss of server-side search/sort on encrypted columns — [Crunchy Data: Data Encryption in Postgres](https://www.crunchydata.com/blog/data-encryption-in-postgres-a-guidebook)
- `pgcrypto` can implement per-tenant column encryption with the key bound into the query at execution time, but the raw key then exists in application memory *and* transits the database session; it protects against stolen dumps, not against a DB superuser or SQL injection — [Xata: multi-tenant BYOK encryption with pgcrypto](https://xata.io/blog/multi-tenant-byok-encryption-in-postgresql-with-pgcrypto), [EnterpriseDB column encryption](https://www.enterprisedb.com/docs/pgd/latest/ensuring-security/column-encryption/)
- SOPS encrypts values (not just the file) with age/KMS recipients and keeps structure diff-able in git; `sops exec-env` injects at runtime without writing plaintext to disk — [getsops/sops](https://github.com/getsops/sops), [age](https://github.com/FiloSottile/age)
- Docker Compose `secrets:` mounts files under `/run/secrets` in tmpfs, not in the image or `docker inspect` env — [Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)
- OWASP Secrets Management guidance: prefer short-lived/dynamic credentials, never bake into images, keep them out of logs and crash dumps — [OWASP Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)

### Implementation notes

What to encrypt, and with what:

| Data | At rest mechanism | Why | Cost |
|---|---|---|---|
| Whole disk / volume | LUKS2 (or provider volume encryption if LUKS unavailable) | Stolen disk / snapshot | 0–5% I/O; needs boot-time unlock (`dropbear-initramfs` + SSH key, or accept manual unlock) |
| Postgres data files | Provider volume encryption only if LUKS impossible | Protects physical media, **not** live root | free |
| BVN, NIN, bank account no., next-of-kin phone | App-layer AES-256-GCM (or Fernet) with per-tenant DEK | Survives DB dump + root-on-disk; limits blast radius | breaks `LIKE`/`ORDER BY`; use HMAC-SHA256 blind index for lookup |
| Salary, allowances, deductions | Plaintext columns (DB + disk encryption) | Payroll reporting/aggregation, PAYE schedules, audits | none |
| Backups | `age` recipient per tenant / pgBackRest `repo-cipher` | Dump + key = data; dump alone = noise; key deletion = crypto-shred | negligible |
| Audit log | Plaintext in control DB + HMAC chain + offsite WORM | Tamper evidence | negligible |

Envelope design (control DB):
```
tenant(id, db_name, db_user, db_password_ct, dek_wrapped, age_recipient, age_fingerprint, …)
kek  := 32 bytes, only in /run/secrets/db_kek (SOPS-decrypted at deploy or read from file)
dek  := 32 random bytes per tenant, wrapped with AES-GCM(KEK) and stored in dek_wrapped
field ciphertext := AESGCM(DEK, plaintext, aad=f"{tenant_id}:{column}:{row_id}")
blind_index(bvn)  := HMAC-SHA256(tenant_dek_bidx, normalised_bvn)  -- per tenant, so equality search is scoped
```
Rotation: `MultiFernet`-style key list (`[new, old]`) → background job re-encrypts in batches of 500 → drop old key. KEK rotation does **not** rewrite row data because DEKs are wrapped, not derived.

Django field sketch:
```python
class EncryptedCharField(models.CharField):
    def get_prep_value(self, v):
        if v in (None, ""): return v
        return b64e(aesgcm_encrypt(get_tenant().dek, str(v),
                     aad=f"{get_tenant().id}:{self.model._meta.db_table}:{self.column}:{self.instance_pk}"))
    def from_db_value(self, v, *a):
        return None if v is None else aesgcm_decrypt(get_tenant().dek, b64d(v), aad=...)
```
(For a smaller diff, `django-encrypted-model-fields` exists — [PyPI](https://pypi.org/project/django-encrypted-model-fields/) — but write the AAD-aware version yourself if you want per-row binding; the library's fields do not bind tenant/row context.)

Secrets layout on the host:
```
/etc/paroll/secrets/db_kek            # 32B, root:root 0400
/etc/paroll/secrets/paystack_sk       # live secret key
/etc/paroll/secrets/audit_hmac_key
/etc/paroll/keys/<tenant_id>.age.key  # per-tenant backup identity, 0400
/backup/logical/<tenant_id>/*.dump.age
```
`docker-compose.yml`:
```yaml
services:
  web:
    secrets: [db_kek, paystack_sk]
    environment:
      PAROLL_SECRETS_DIR: /run/secrets
    read_only: true
    tmpfs: ["/tmp"]
    security_opt: ["no-new-privileges:true"]
    cap_drop: ["ALL"]
secrets:
  db_kek:      { file: /etc/paroll/secrets/db_kek }
  paystack_sk: { file: /etc/paroll/secrets/paystack_sk }
```
Deploy: `sops exec-env secrets/prod.enc.env 'docker compose up -d'` (no plaintext `.env` on disk, no secrets in `docker inspect`).

Vault vs SOPS decision (for a 3-person team):
- Vault: dynamic DB creds and leasing are genuinely better, but a single-node Vault is a SPOF that must be unsealed after every reboot by a human with an unseal key; HA needs 3 nodes + raft; realistic ops cost 0.5–1 day/month plus a new failure mode. **Not worth it at <10 tenants/day.**
- SOPS+age: git-diffable, one key file to protect, zero runtime dependency, works with `docker compose` and CI. **Choose this.**
- Upgrade path if a customer demands HSM/KMS: put the KEK in a cloud KMS (`age` plugin or `sops` KMS recipient) so the key is never on the VPS; keep the same envelope design.

### Inferences
- The honest answer to "can your engineers read our salaries?" is "yes, root on the host can, unless we encrypt those columns with a key the host does not hold at rest". LUKS does not change that (the key is in RAM after boot). Only app-layer encryption with a KEK held outside the box (or a separate unlock secret) changes it — and that costs unattended-reboot capability. Recommend: encrypt BVN/NIN/bank at app level, state the residual host-root risk in the DPA/whitepaper, and offer LUKS where the provider allows a reinstall.
- Encrypting salary is a trap: it breaks the exact features payroll buyers care about (PAYE schedule totals, pensionable pay, variance reports, arrears). Do not do it.
- Per-tenant `age` recipients mean a compromised *backup host* yields nothing without the identity keys, which live on the app host. If the app host is fully compromised, backups are readable — mitigate by keeping the age identity for each tenant also in an offline copy (USB/1Password) so a host rebuild doesn't orphan backups.
- Crypto-shredding is the only erasure mechanism that works against backups; it also means "delete tenant" is irreversible at key-destruction time. Sequence it after the statutory retention window (see §7).

### Gaps
- No source found on Nigerian VPS providers' support for LUKS/reinstall or volume encryption; verify per provider before promising it.
- No published benchmark for AES-GCM field encryption overhead in Django ORM on 100k-row payslip exports; measure before enabling on salary-adjacent columns.

---

## 6. Auditability: who accessed which tenant, support access, tamper evidence

### Takeaway
Two audit streams, both append-only: a **tenant-scoped** business audit (who changed which payslip) that lives in the tenant DB, and a **platform** audit (who provisioned, suspended, restored, or entered a tenant) in the control DB with an HMAC hash chain anchored daily to offsite WORM storage. Support access is a time-boxed, customer-consented grant that shows up in both streams and in the customer's UI.

### Cited Findings
- OWASP: include server-verified tenant context and actor in audit events; distinguish tenant audit readers from platform auditors (tenant admin rights must not grant platform-wide audit access); enforce append-only via DB permissions or WORM, not app logic; use tamper-evidence because detection ≠ prevention; alert on isolation-control failures — [OWASP MT cheat sheet §8](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- Backup/restore operations must record "the source backup, target, reason, and outcome" and be authorized for the target tenant — [OWASP MT cheat sheet §7](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- OWASP Logging guidance: exclude secrets, minimise sensitive tenant data, mask fields that must be retained, define retention per audit class — [OWASP Logging Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)
- NDPA requires personal data to be kept only as long as necessary for the purpose (s.24(1)(d)), which constrains audit-log retention of PII even when security wants "forever" — [NDPA 2023 (PDF)](https://cert.gov.ng/ngcert/resources/Nigeria_Data_Protection_Act_2023.pdf)

### Implementation notes

Hash-chained audit table (tenant DB *and* control DB, same schema):
```sql
CREATE TABLE audit_event (
  id          bigserial PRIMARY KEY,
  tenant_id   uuid        NOT NULL,
  actor_id    uuid,
  actor_kind  text        NOT NULL,          -- user | support | system | webhook
  action      text        NOT NULL,          -- payslip.update, tenant.restore, support.grant
  object_type text,
  object_id   text,
  ip          inet,
  ua          text,
  request_id  uuid,
  payload     jsonb,                          -- redacted, no salary/BVN
  prev_hash   bytea NOT NULL,
  hash        bytea NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
REVOKE UPDATE, DELETE ON audit_event FROM r_<tenant>;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit_event
  FOR EACH ROW EXECUTE FUNCTION raise_immutable();
```
```python
def write_audit(**f):
    prev = AuditEvent.objects.order_by("-id").values_list("hash", flat=True).first() or GENESIS
    body = canonical_json({**f, "prev": prev.hex(), "ts": now_iso()})
    h = hmac.new(AUDIT_KEY, prev + body.encode(), "sha256").digest()
    AuditEvent.objects.create(**f, prev_hash=prev, hash=h)
```
Daily: compute a Merkle root of the day's events, append to `/var/log/paroll/anchors.log`, `age`-encrypt, `rclone copy` to Backblaze B2 with Object Lock (compliance mode, 6-year retention). Cost: B2 is ~$6/TB/month, and 100 tenants × 20k events/day × 400 B ≈ 0.8 GB/month.

Support access model:
```python
class SupportGrant(models.Model):     # control DB only
    tenant      = FK(Tenant)
    actor       = FK(StaffUser)
    reason      = TextField()          # free text, required
    consent_ref = CharField()          # customer approval id or ticket id
    expires_at  = DateTimeField()      # max now()+60min, hard-capped
    revoked_at  = DateTimeField(null=True)
```
Middleware: tenant URLs require `request.session["support_grant"]` whose `tenant_id` matches and `expires_at > now()`; every request during a grant writes `actor_kind="support"`. UI shows an un-dismissable banner: "Paroll support (A. Bello) is viewing this workspace until 14:32 — revoke". Customers get an email/Slack ping on grant creation. Direct `psql` as the tenant role is **not** a support path; it requires break-glass (two-person approval, hardware-key SSH, `sudo` log, session recording via `tlog`/`script`).

Query-level attribution: `log_connections=on`, `log_disconnections=on`, `log_line_prefix='%m [%p] %q%u@%d/%a '` and `log_min_duration_statement=1000`. Because roles are per tenant, every slow-query log line names the tenant (`r_7f3a9c2b14d0@t_7f3a9c2b14d0`). This is a free audit trail that a shared role cannot give you.

Retention: audit 6 years (aligned to CITA/FIRS), access logs 12 months, application debug logs 30 days, anchor files 6 years. Delete PII from `payload` at 12 months (or never store it).

### Inferences
- Because tenant roles are per tenant, the Postgres log is already tenant-attributed; shipping it to a central store with `tenant` parsed from `%u@%d` gives you "who accessed which tenant" for free, including `psql` sessions that bypass the app.
- A hash chain stored *on the same host* is tamper-*evident* only if the attacker doesn't also rewrite the anchors. Offsite Object Lock turns it into real evidence; without it, the chain is theatre.
- Customer-visible support consent is worth more in sales than in security: it converts "trust us" into "you will see us".

### Gaps
- No source found on Nigerian courts' evidentiary treatment of hash-chained logs; do not claim legal admissibility, only tamper-evidence.
- No confirmation found on NDPC guidance for audit-log retention specifically; the 6-year alignment is an inference from tax law.

---

## 7. Nigerian compliance: NDPA 2023 / GAID 2025, retention, payments, e-invoicing

### Takeaway
Paroll is a **data processor** for client employee data and a **data controller** for its own signup/billing data; it will be a "data controller/processor of major importance" and must register with NDPC, appoint a DPO, run an annual compliance audit, and file Compliance Audit Returns. Breach notification is 72 hours to NDPC. The retention-vs-erasure conflict resolves in favour of retention for payroll records (6 years tax, 3 years Labour Act) with erasure implemented as pseudonymisation + legal hold, and crypto-shred only after the window. Keeping infrastructure in Nigeria avoids the cross-border machinery entirely.

### Cited Findings

**Framework and status**
- NDPA 2023 established the Nigeria Data Protection Commission (NDPC); s.40 requires notification to NDPC within **72 hours** of becoming aware of a breach likely to risk rights and freedoms, plus notification of data subjects where the breach is likely to negatively impact them — [NDPA 2023 (PDF)](https://cert.gov.ng/ngcert/resources/Nigeria_Data_Protection_Act_2023.pdf), [Legal500 analysis](https://www.legal500.com/intelligence/nigeria/privacy/nigerias-48-hour-data-breach-notification-requirement-regulatory-implications-and-comparative-analysis), [Multilaw guide](https://www.multilaw.com/Multilaw/Multilaw/Data_Protection_Laws_Guide/DataProtection_Guide_Nigeria.aspx)
- **NDPR no longer applies.** The GAID (issued 20 March 2025, effective 19 September 2025 after a six-month transition) states the NDPR is no longer in effect; NDPR-Implementation Framework rules (e.g. the 3-year/6-year default retention table) lose their basis — [DLA Piper on GAID](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/)
- GAID compliance duties: register as controller/processor of major importance, conduct a compliance audit within **15 months** of commencing business and annually thereafter, prepare a compliance schedule, file **Compliance Audit Returns (CAR)** — only DCPMIs file CARs; **ultra-high and extra-high must file through a DPCO**; filing fees range **₦100,000–₦1,000,000** by data volume, starting with the 2026 audit cycle — [DLA Piper](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/), [TopRanked Legal](https://www.toprankedlegal.com/navigating-nigerias-gaid-2025/)
- Registration tiers and fees: **Ultra-High ₦250,000**, **Extra-High ₦100,000**, **Ordinary-High ₦10,000**; OHL is defined by processing data of "over Two-Hundred (200) data subjects but less than One-Thousand (1000)" within six months — [NDPC Updated Guidance Notice on Registration (PDF)](https://ndpc.gov.ng/wp-content/uploads/2025/07/Updated-Guidance-Notice-on-Registtration-2024.pdf)
- Registration must be annual ("register at least once annually") — [GAID (PDF)](https://ndpc.gov.ng/wp-content/uploads/2025/07/NDP-ACT-GAID-2025-MARCH-20TH.pdf)
- **DPO:** every data controller of major importance must designate a Data Protection Officer; GAID details the role, required resources, and credential assessment criteria — [GELIAS GAID Series II](https://www.gelias.com/images/GAID_Series_2.pdf), [DLA Piper](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/)
- **Penalties:** for a DCPMI, the higher of **₦10,000,000 or 2% of annual gross revenue** of the preceding financial year; for others, the higher of **₦2,000,000 or 2%** — [NDPA 2023 s.48 (PDF)](https://placng.org/i/wp-content/uploads/2023/06/Nigeria-Data-Protection-Act-2023.pdf), [GELIAS review](https://www.gelias.com/images/Newsletter/The_Nigerian_Data_Protection_Act_2023_-_A_Review.pdf)
- **Cross-border:** NDPA Part VIII creates a default prohibition; transfers only where adequacy exists (s.42) or one of the s.43 conditions is met; the GAID does **not** publish an approved-country list, and requires NDPC **approval** for transfer instruments such as SCCs and BCRs; other bases (consent, public interest) are valid only when tied to jural/fiduciary obligations — [NDPA 2023 (PDF)](https://placng.org/i/wp-content/uploads/2023/06/Nigeria-Data-Protection-Act-2023.pdf), [DLA Piper](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/), [inplp](https://www.inplp.com/publications/cross-border-data-transfer-navigating-compliance-under-the-nigerian-data-protection-act-2023)
- **Lawful bases and rights:** NDPA recognises consent, contract, legal obligation, vital interest, public interest and legitimate interest; data subject rights include access, rectification, erasure, portability, objection, and complaint to NDPC; GAID adds a legitimate-interest assessment (LIA) template and clarifies portability — [ICLG Nigeria 2026](https://iclg.com/practice-areas/data-protection-laws-and-regulations/nigeria/), [DLA Piper](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/)
- **DPIA:** GAID details when a DPIA is mandatory and provides a template — [DLA Piper](https://privacymatters.dlapiper.com/2025/06/nigeria-ndpc-issues-gaid-key-compliance-insights/)

**Retention law that fights erasure**
- NDPA s.24(1)(d): keep personal data only as long as necessary for the purpose — no fixed period — [SPA Ajibade via Legal500](https://www.legal500.com/intelligence/nigeria/privacy/record-retention-compliance-for-business-organisationssup1-sup)
- **Labour Act s.75(3):** records of wages and conditions of employment retained **3 years** after the time they refer to (penalty: fine not exceeding ₦200 — the law is ancient) — same source
- **CITA s.63:** books/records of account kept **at least 6 years** after the year of assessment; FIRS "Simplified Record Keeping" recommends 6 years — same source
- **CAMA s.864:** company records in soft copy **6 years** — same source
- Practical payroll guidance converges on **6 years** for payroll and tax records, employee files 6 years after exit — [Pryme](https://www.mypryme.com/blog/payroll-records-to-keep-nigeria), [CentelHR](https://www.centelhr.com/blog/payroll-records-retention-and-year-end-archiving/)
- **Cybercrimes Act 2015 s.38:** telecoms providers retain traffic data and subscriber information **2 years** (not directly applicable to Paroll; relevant to log-retention floors if you ever host comms) — [SPA Ajibade via Legal500](https://www.legal500.com/intelligence/nigeria/privacy/record-retention-compliance-for-business-organisationssup1-sup)
- **PENCOM:** the Commission publishes contributor/employer FAQs but I did not verify a statutory employer record-retention period from a primary source — [PenCom FAQ (PDF)](https://www.pencom.gov.ng/wp-content/uploads/2018/04/FAQ-CPS-reviewed.-17-Apr.-2018.pdf)

**Tax / e-invoicing**
- FIRS e-invoicing: mandate rolled out to large taxpayers from **1 August 2025**, second wave **1 July 2026**, small enterprises **July 2027**; applies to VAT-registered suppliers across B2B/B2G/B2C — [NRS/FIRS reminder (via search)](https://www.facebook.com/OfficialNRSNigeria/posts/-all-large-taxpayers-are-reminded-that-the-deadline-for-compliance-with-the-impl/1462409479256651/), [EY](https://www.ey.com/en_gl/technical/tax-alerts/nigerias-federal-inland-revenue-service-rolls-out-e-invoicing-platform), [VATCalc](https://www.vatcalc.com/nigeria/nigeria-automated-tax-administration-system-april-2021/), [VATit](https://vatit.com/e-invoicing-guide/nigeria/)

### Implementation notes

**Role mapping (put this table in the DPA and the trust page):**

| Data | Paroll role | Client role | Lawful basis |
|---|---|---|---|
| Employee salary, BVN, bank account, deductions | Processor | Controller | Contract + legal obligation (PAYE, pension, Labour Act) — **not consent** (employment power imbalance) |
| Payslips, leave, attendance | Processor | Controller | Contract |
| Client admin name/email, billing | Controller | — | Contract |
| Marketing site visitor | Controller | — | Consent / legitimate interest (LIA on file) |
| Support access logs | Controller (accountability) | — | Legal obligation (accountability) |

**Registration checklist for Paroll (one-off + annual):**
1. Register on NDPC portal as data controller **and** processor of major importance (annual renewal). Budget EHL ₦100,000 once >1,000 data subjects; UHL ₦250,000 above that. ([NDPC portal](https://ndpc.gov.ng/))
2. Appoint a DPO (can be a named internal person with the GAID credential criteria, or outsourced); publish `dpo@paroll.ng` and a postal address.
3. Write the Record of Processing Activities (RoPA) per tenant class, the retention schedule (below), and the DPIA for payroll processing (GAID template).
4. Commission the compliance audit within 15 months; file CAR through a DPCO if EHL/UHL; pay the ₦100k–₦1m filing fee (from the 2026 cycle).
5. Publish the privacy notice with the six lawful bases, rights, DPO contact, and cross-border position.

**Retention schedule to implement as code (per tenant, not global):**
```python
RETENTION = {
    "payroll.payslip":        "6y after end of tax year",   # CITA s.63
    "payroll.paye_schedule":  "6y after end of tax year",
    "payroll.pension_sched":  "6y after end of tax year",   # conservative; PenCom period unverified
    "hr.employee":            "6y after termination",
    "hr.employment_record":   "3y after last entry",        # Labour Act s.75(3) floor
    "hr.next_of_kin":         "delete 1y after termination",
    "audit.audit_event":      "6y",
    "auth.login_event":       "12m",
    "documents.id_document":  "delete 90d after verification",
}
```
Erasure request handling (the conflict, resolved):
```
1. Verify requester is the data subject (or the controller client instructs us).
2. Resolve tenant: the client (controller) routes the request inside their own workspace.
   Do NOT build a central email->tenant index; it is a cross-tenant PII honeypot.
3. Apply legal-hold check: if the record falls in a statutory retention window ->
   pseudonymise non-required fields (name, phone, address, NOK), keep the
   statutory minimum (salary, tax ids, dates) under a "retention_only" flag.
4. Log the decision in audit_event with the legal basis for refusal/partial erasure.
5. At end of window: hard-delete rows, then destroy the tenant's wrapped DEK
   only when no retained copy (including backups) is still inside its window.
```
Access/portability: ship a per-employee export (JSON + PDF payslips ZIP) generated inside the tenant DB, signed URL valid 15 min, audit-logged. Target response: 30 days (align with GDPR practice; NDPA/GAID do not state a fixed number in the sources read — see Gaps).

**Cross-border position (this is a sales asset):** host the DB and media on a Nigerian VPS (Lagos/Abuja) so employee data does not leave Nigeria, and the NDPA Part VIII machinery never triggers. Watch the leaks: transactional email (Postmark/SES), error tracking (Sentry), backups to Backblaze B2, and any US-based analytics all transfer personal data. Either (a) keep those payloads PII-free (Sentry `send_default_pii=False`, scrub, no employee names in email bodies except the recipient's own), or (b) use Nigerian/EU-region providers and document the transfer instrument + NDPC approval if SCCs are used. International transfers to a Nigerian-hosted service from a client's EU entity are the *client's* problem, but the DPA must allocate it.

**Payments:** subscription billing via Paystack/Flutterwave — Paroll never holds client funds, so no CBN licence is implicated; the PSP is the licensed entity and Paroll is a merchant. If Paroll later disburses salaries, it must not hold funds either: use a licensed PSP/bank API with the client as originator. Verify Paystack webhooks with HMAC-SHA512 over the raw body + replay window, and resolve the tenant from a server-side `reference` row — never from `metadata.tenant_id` supplied by the caller.

**FIRS e-invoicing:** Paroll's own subscription invoices fall under its own turnover tier (small: July 2027). For the accounting module, do not become the taxpayer — expose invoice data + a transmission adapter so the *client* (VAT-registered supplier) submits to the FIRS/NRS e-invoicing platform; store the IRN/QR payload returned.

### Inferences
- Paroll will cross the 1,000-data-subject line quickly (each client with 100 staff × 10 clients), so budget EHL (₦100,000 registration + ₦100k–₦1m CAR) rather than OHL. The DPO requirement applies regardless once you are a DCPMI.
- The "right to erasure" is largely illusory for payroll data inside the retention window; the commercially safe answer is "we pseudonymise and restrict, and delete at end of the statutory window", documented per field. Say this in the privacy notice before a data subject asks.
- Because GAID requires NDPC approval for SCCs/BCRs, a Nigeria-hosted VPS is cheaper than a compliant EU transfer. This is a genuine cost argument for staying on one Lagos VPS, not just a technical one.
- Per-tenant DBs make DSARs *easier* to scope but *harder* to find: you cannot answer "where is this person's data" without the controller telling you the tenant. Design the UX so the client initiates from their workspace.

### Gaps
- **Exact UHL/EHL data-subject thresholds** were not readable from the Guidance Notice snippet (only OHL's ">200 and <1,000 in six months" and the fee table). Verify before quoting a tier.
- **NDPA/GAID statutory response deadline** for data subject requests (30 days vs "without undue delay") was not confirmed from a primary text.
- **Pension Reform Act 2014 remittance deadline** (believed 7 working days from salary payment) and **PenCom employer record-retention period** were not confirmed from primary sources.
- **Cybercrimes Act 2024 amendment** (CNII designation, levy changes) was not reviewed; if Paroll is ever designated critical national infrastructure this section needs a rewrite.
- **CBN** rules for payroll disbursement (if Paroll ever moves money) were not researched — out of scope here, but a licensing question before that feature ships.
- One source headline says "48-hour" breach notification; that is the **Internet Code of Practice 2026** for Internet Access Service Providers, not the NDPA. NDPA s.40 remains 72 hours. Do not let a sales deck conflate them.

---

## 8. International expectations: GDPR, SOC 2, ISO 27001, and what to publish

### Takeaway
Nigerian mid-market buyers will ask for NDPA registration + a security whitepaper + a pen-test summary; EU/US-linked buyers will ask for GDPR Article 28 terms and either SOC 2 or ISO 27001. A SOC 2 Type I costs roughly $15–25k all-in in year one and Type II $17–35k; ISO 27001 is $15–50k. For a 1–5 person team in 2026 the rational sequence is: NDPA + DPA + whitepaper + annual pen test now; SOC 2 Type I only when a signed deal requires it; ISO 27001 only for EU enterprise.

### Cited Findings
- **SOC 2 cost, 2026:** Drata publishes **$12,000–$20,000** for a Type 2 audit at SMB scale; Vanta's own estimate is **$10k–$50k** audit and **$10k–$80k+** for a first SOC 2; Secureframe quotes **$10k–$150k** to prepare and complete — [Drata](https://drata.com/learn/soc-2/cost), [Vanta vs Drata 2026 (Justin McKelvey)](https://justinmckelvey.com/blog/vanta-vs-drata)
- Worked year-one example: 15-person company, Type II audit **$10,000**, pen test **from $2,500**, platform **$5,000** → **from $17,500** plus platform — [getagency.com SOC 2 cost 2026](https://getagency.com/soc-2-cost)
- GRC platforms: Vanta and Drata both start around **$7,500–$15,000/yr** for SOC 2 at small-company scale; Drata charges **$1.5k–$7.5k per additional framework**, Vanta ~**$5k** — [Tailored Compliance](https://www.tailoredcompliancesolutions.com/blog/how-to-choose-soc-2-compliance-software-for-a-saas-startup-vanta-vs-drata), [RiskWatch](https://www.riskwatch.com/drata-alternatives/); community reports of **$5k–$7k/yr** for Drata — [r/soc2](https://www.reddit.com/r/soc2/comments/1mp6x5u/how_much_are_you_paying_for_vantadratasecureframe/)
- **ISO 27001 cost, 2025–2026:** Stage 1 + Stage 2 audits **$14,000–$16,000** for a small startup, plus recertification **$7,000–$8,000** — [OneTrust](https://www.onetrust.com/blog/iso-27001-certification/); small business (<50 users) first-year all-in **$15,000–$50,000** — [Consilien](https://consilien.com/news/iso-27001-certification-cost-timeline); certification audit alone **$8k–$17k**, internal audit **$3k–$10k** — [Patotski 2026](https://patotski.com/blog/iso-27001-certification-cost/); Stage 1 **$10k–$15k**, Stage 2 **$10k–$50k**, surveillance **$5k–$15k/yr** — [EasyAudit](https://www.easyaudit.ai/blog/iso-27001-cost)
- ISO 27001 timeline: **3–6 months** for small businesses, up to 12 months for larger orgs — [Tracynar 2025 guide](https://tracynar.com/iso-27001-certification-guide/)
- GDPR: processor obligations in **Article 28** (written DPA, sub-processor authorization, assistance with data subject rights, breach notification to controller, deletion/return at end), breach notification to supervisory authority within **72 hours** under **Article 33**, transfers only under **Chapter V** (Arts 44–49) — [Art 28](https://gdpr-info.eu/art-28-gdpr/), [Art 33](https://gdpr-info.eu/art-33-gdpr/), [Art 44](https://gdpr-info.eu/art-44-gdpr/)
- Nigeria has **no EU adequacy decision** (no source found listing Nigeria as adequate); transfers from an EU client to a Nigerian-hosted service therefore require SCCs (2021/914) plus a transfer impact assessment — this is a legal inference, see Gaps.

### Implementation notes

**Sequenced compliance roadmap (cost-realistic):**

| Stage | What | Cost (2026) | When |
|---|---|---|---|
| 0 | NDPA registration + DPO + RoPA + retention schedule + privacy notice + DPIA | ₦10k–₦250k registration + CAR ₦100k–₦1m + DPO time | Before first paying tenant |
| 1 | DPA template (processor terms), sub-processor list, security whitepaper, trust page, status page | ~0 cash, 2–3 days | Before first enterprise deal |
| 2 | External pen test (tenant isolation scoped) + remediation | $2,500–$8,000 | Annually, from ~20 tenants |
| 3 | SOC 2 Type I (point-in-time) via Drata/Vanta + auditor | $7.5k–$15k audit + $5k–$15k platform | When a US/EU deal blocks on it |
| 4 | SOC 2 Type II (3–12 month observation window) | $12k–$20k audit + platform | 6–12 months after Type I |
| 5 | ISO 27001 | $15k–$50k year one, $5k–$15k/yr surveillance | Only if EU enterprise demands it |

**What "instead of SOC 2" means concretely** — a `paroll.ng/trust` page with:
1. Architecture statement: "one Postgres database and one database role per client; no shared payroll tables; per-tenant encryption keys for backups" (this is stronger than most SOC 2 SaaS can say — lead with it).
2. Data location: city + provider + country (Nigeria), plus backup region.
3. NDPA: registration number, DPO name/email, licence/audit status, last CAR filing date.
4. Security controls table mapped to a public framework (OWASP ASVS 5.0 L2 / ISO 27001 Annex A) with "implemented / partial / roadmap".
5. Sub-processors: Paystack, email provider, backup provider, error tracking — with purpose, data categories, location, and a 30-day objection right.
6. Pen-test summary letter (scope, dates, counts by severity, remediation status) — not the full report.
7. Backup/DR: RPO ≤ 5 min, RTO ≤ 1 h per tenant, last successful restore drill date.
8. Incident history / status page link.
9. Downloadable: DPA, security whitepaper (PDF), data processing addendum, DPA sub-processor list, vulnerability disclosure policy + `security@paroll.ng`.
10. Access: "support access requires your in-app approval, is time-boxed to 60 minutes, and is logged and visible to you" — this is the single most persuasive line for a payroll buyer.

**Sales answers (write these down; buyers ask exactly these):**
- *"Can your staff see our salaries?"* → "Only with a time-boxed grant your admin approves in-app; it's logged in your audit trail and visible to you. At rest, BVN/NIN/bank details are encrypted with a key we hold outside the database; salary columns are protected by per-client database isolation and disk encryption." (Do not claim engineers can never see salary — see §5 inference.)
- *"What happens if Client B's data ends up in our reports?"* → describe the DB-per-tenant boundary, per-tenant DB roles, forced RLS, canary tenants and the cross-tenant test suite that runs on every deploy.
- *"Where is our data?"* → Lagos, Nigeria; backups in `X`; no transfer outside Nigeria for employee data.
- *"What if we leave?"* → full export (JSON + documents) within 5 business days; DB retained 30 days then dropped; backups age out at 90 days; encryption key destroyed after the retention window.
- *"Have you had a breach?"* → factual history + 72-hour NDPC notification commitment + 24-hour contractual notice to the client.
- *"Are you GDPR compliant?"* → "We act as your processor under Article 28; our DPA includes SCCs (2021/914) and a transfer impact assessment for any EU data; employee data of your EU staff can alternatively be kept in an EU region (roadmap)."
- *"SOC 2?"* → "Not yet; here is our ASVS-mapped control matrix and last pen-test summary; we will complete Type I within 90 days of a contract requiring it."

### Inferences
- The NDPC CAR audit and a SOC 2 are not substitutes and buyers will not accept one for the other; but for Nigerian buyers, NDPA registration + pen test is what actually gets asked in procurement.
- SOC 2 Type I is mostly a documentation exercise over controls you already need for tenant isolation; the expensive part is the annual pen test + the observation window for Type II. Budget the pen test regardless of SOC 2.
- Vanta/Drata are worth it only if you will do 2+ frameworks; for a single SOC 2, a spreadsheet + a cheap auditor is $10k+ cheaper.
- Publishing the isolation architecture is a competitive advantage in Nigeria, where most competitors run a shared schema with a `company_id` filter and cannot truthfully claim database isolation.

### Gaps
- No authoritative list confirming Nigeria's adequacy status under GDPR was found; the "no adequacy" position is widely assumed but should be verified with counsel before putting it in a DPA.
- No 2026 pricing found specific to Nigerian auditors/DPCOs for NDPA compliance audits; the ₦100k–₦1m figures are NDPC filing fees only, not DPCO professional fees.
- No source found for SOC 2 auditor availability/pricing in Nigeria; most likely route is a US/UK audit firm remotely, which changes the cost basis.

---

## 9. Backup and DR security

### Takeaway
Run **two** backup systems with different blast radii: a physical whole-cluster backup (pgBackRest) for host-loss recovery, and per-tenant logical dumps encrypted to per-tenant `age` keys for tenant-level restore, crypto-shred, and the "prove tenant A's restore cannot contain tenant B" test. Restores are code: `--target-tenant` mandatory, HMAC-signed manifest, audit row before and after, and a weekly automated drill.

### Cited Findings
- OWASP: a shared backup can contain several tenants' data; restore into a separate resource and selectively recover the target tenant; authorize the operator, record source backup/target/reason/outcome; check ownership before copying into a live tenant; reapply current access and retention (backups contain stale memberships) — [OWASP MT cheat sheet §7](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)
- pgBackRest supports per-stanza repositories, AES-256 encryption of the repository (`repo-cipher-type`), retention policies (`retention-full`, `retention-diff`), and delta restore — [pgBackRest user guide](https://pgbackrest.org/user-guide.html)
- `pg_dump -Fc` custom format supports selective `pg_restore`, `--no-owner`, `--no-acl`, and per-table restore — the right primitive for per-tenant restores out of a shared cluster — [pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html), [pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html)
- `archive_timeout` bounds WAL lag, and therefore RPO, for physical backups/PITR — [PostgreSQL WAL configuration](https://www.postgresql.org/docs/16/runtime-config-wal.html)
- NDPA requires deletion when the purpose is exhausted (s.24(1)(d)), which means backup retention must be bounded and documented, not "keep forever just in case" — [NDPA 2023](https://cert.gov.ng/ngcert/resources/Nigeria_Data_Protection_Act_2023.pdf)

### Implementation notes

Two tiers:

```ini
# /etc/pgbackrest/pgbackrest.conf  (physical, cluster-wide DR)
[global]
repo1-path=/backup/pgbackrest
repo1-cipher-type=aes-256-cbc
repo1-cipher-pass=<from /run/secrets via env, not this file>
repo1-retention-full=2
repo1-retention-diff=6
start-fast=y
archive-async=y

[paroll]
pg1-path=/var/lib/postgresql/data
```
```ini
# postgresql.conf
archive_mode = on
archive_command = 'pgbackrest --stanza=paroll archive-push %p'
archive_timeout = 300          # RPO <= 5 min
wal_level = replica
max_wal_senders = 3
```
```bash
# per-tenant logical (tenant-level restore + crypto-shred + isolation proof)
T=t_7f3a9c2b14d0
pg_dump -Fc --no-owner --no-acl -d "$T" -f - \
  | age -r "$(cat /etc/paroll/keys/${T}.age.pub)" \
  -o "/backup/logical/${T}/$(date -u +%FT%H%M).dump.age"
printf '{"tenant":"%s","file":"%s","sha256":"%s","at":"%s"}' \
  "$T" "$f" "$(sha256sum "$f" | cut -d' ' -f1)" "$(date -u +%FT%TZ)" \
  | openssl dgst -sha256 -hmac "$MANIFEST_KEY" > "${f}.hmac"
```
Restore (this is the guard that prevents disaster #2):
```bash
#!/usr/bin/env bash
set -euo pipefail
TENANT="$1"; FILE="$2"
[[ "$TENANT" =~ ^t_[0-9a-f]{12}$ ]] || { echo "bad tenant id"; exit 2; }
openssl dgst -sha256 -hmac "$MANIFEST_KEY" -verify <(manifest) || exit 3   # verify HMAC first
python manage.py tenant_assert "$TENANT" --active || exit 4                # control DB says active
TARGET="restore_${TENANT}"
psql -c "DROP DATABASE IF EXISTS ${TARGET}" postgres
psql -c "CREATE DATABASE ${TARGET}"       postgres
age -d -i "/etc/paroll/keys/${TENANT}.age.key" "$FILE" | pg_restore -d "$TARGET" --no-owner --no-acl
python manage.py audit_restore --tenant "$TENANT" --file "$FILE" --target "$TARGET" --actor "$OPERATOR"
```
Then the verification query, which is the actual test of isolation:
```sql
SELECT count(*) FROM payroll_payslip WHERE company_id <> :tenant_uuid;   -- must be 0
SELECT count(*) FROM payroll_payslip WHERE employee_name = 'CANARY-…';    -- must be 0
```

Restore drill (weekly, automated, 15 min):
1. Pick a random active tenant; restore its latest dump into `restore_<id>`.
2. Assert zero rows with `company_id <> tenant`, zero canary tokens from the canary tenant, row counts within ±1% of production (excluding the last hour).
3. Run `django check` + a smoke query through the app with a scoped grant.
4. `DROP DATABASE restore_<id>`; write `drill_result` row with duration and diff; alert on failure.

Custody and retention:
- `age` **identity** keys (`*.age.key`) live on the app host *and* in an offline copy (password manager + printed QR in a safe). Losing them = losing every backup; that is the single biggest DR risk in this design.
- `MANIFEST_KEY` and `repo1-cipher-pass` in SOPS; rotate annually and re-encrypt manifests.
- Retention: daily logical 35 days, monthly 12 months, yearly 6 years (tax retention), full physical 2, diff 6. B2 Object Lock on the yearly tier so ransomware cannot delete it.
- RPO target: 5 min (WAL) / 24 h (logical). RTO: 1 h for one tenant (logical restore of ~50–200 MB is ~1–3 min; the hour covers detection + verification), 4–8 h for whole-host rebuild.
- Cost: 100 tenants × 60 MB average DB = 6 GB per full logical set; B2 at ~$6/TB/month makes a 6-year retained archive (with dedup via restic/borg for the logical tier) under $5/month.

Ransomware/compromise path: backups must not be mounted writable by the app container (`/backup` mounted `ro` in web/celery; only a dedicated `backup` container has `rw`), and B2 credentials must be append-only/local-lock scoped.

### Inferences
- Per-tenant logical dumps are the only practical way to do a single-tenant restore out of a shared cluster; a whole-cluster physical backup would restore *everyone*, which is itself a cross-tenant exposure event during an incident.
- The manifest HMAC matters more than the encryption: encryption prevents reading, the manifest prevents *mis-targeting*. Mis-targeting is the likelier failure.
- Weekly drills are affordable at this size and turn "we have backups" into "we have restores". Do them on a schedule, not when needed.
- Crypto-shredding conflicts with the 6-year tax retention: implement deletion of the DEK as the *last* step after the retention clock, and record the key-destruction date per tenant.

### Gaps
- No benchmark found for pgBackRest restore throughput on a 2-vCPU VPS with network-attached storage; the 1–3 minute estimate for a 60 MB logical restore is a local-disk assumption.
- Nigerian providers' object-lock/WORM support was not verified; Backblaze B2 Object Lock is the fallback (non-Nigerian, so it must not carry unencrypted PII — it won't, since dumps are `age`-encrypted).

---

## Cross-cutting: how to honestly say "Client A can never see Client B's payroll data"

Use a claim ladder, and make each rung testable:
1. **No shared payroll tables** — separate database per client (structural).
2. **Separate database role per client**, pinned by `pg_hba` and `CONNECT` grants, no superuser, no `BYPASSRLS` (credential scope).
3. **Forced RLS** on every tenant table with a fail-closed `current_setting` (second layer, catches wrong-DB and wrong-company).
4. **Per-tenant Redis ACL + key namespace**, per-tenant media prefix with authorized serving, per-tenant job queue.
5. **Per-tenant backup encryption keys** and a signed-manifest restore path (protects the backup/restore failure mode).
6. **Canary tenants + cross-tenant test suite on every deploy** and a schema-derived RLS coverage gate (proves it, repeatedly).
7. **Time-boxed, customer-consented, logged support access** (protects the human path).
8. **Independent pen test annually** + published summary (third-party evidence).

Then state the residual risk explicitly, because a buyer's security team will find it anyway: *"root on the host, or our VPS provider, could read data at rest unless a column is app-encrypted with a key not on the host — which is why BVN/NIN/bank details are encrypted at the application layer and salary is protected by database isolation, disk encryption and access control rather than by cryptography alone."* That sentence is worth more in a procurement conversation than the word "never".
