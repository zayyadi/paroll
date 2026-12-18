# Self-Serve Signup & Automated Tenant Provisioning (Paroll, single VPS, Django 5.1 + Celery + PG16)

Scope note: this file answers the eight research questions assigned. Facts carry inline links; anything labelled **Proposed design (inference)** is engineering judgement built on those facts, not a cited claim. Explicitly unresolved items are in each section's **Gaps**.

---

## 1. Reference flows: how Supabase, Neon, Vercel, Render, Railway, PlanetScale, Sentry, Stripe, Shopify and Linear handle signup + provisioning

### Takeaway
Best-in-class platforms split signup into a **synchronous "account exists" step (<1s)** and an **asynchronous "environment exists" step (seconds→minutes)**, and they show a per-resource checklist with live status rather than a spinner. For Paroll's workload (empty DB clone + seed) the honest target is **15–45s p50, <3 min p95**, which is 3–8× faster than a general-purpose PaaS because no compute/network/storage layer is being built.

### Cited Findings
- Supabase: project creation is explicitly asynchronous and size-dependent — "The length of time for a new project to provision will depend on the size of the source dataset" ([Supabase blog: restore to a new project](https://supabase.com/blog/restore-to-a-new-project)).
- Supabase: creation "can take up to 2 minutes", and the documented client behaviour is *retry* on timeout, i.e. provisioning is an idempotent, retryable operation on their side ([Doable docs, Supabase guide](https://docs.doable.me/user-guide/supabase)).
- Supabase advertises ~60–90s for a new project in practice ([Doable docs](https://docs.doable.me/user-guide/supabase)); their own status history shows multi-hour degradations in provisioning ("Customers may experience longer than expected provisioning times after creating new projects") ([Supabase status incident](https://status.supabase.com/incidents/01KWFC7QTE5FHKBS1DD0ZFD2CS)) and user reports of projects stuck 12h–1.5 days ([GitHub discussion #30633](https://github.com/orgs/supabase/discussions/30633), [AnswerOverflow thread](https://www.answeroverflow.com/m/1423315431258722516)). Lesson: even the best-funded team ships a provisioning queue that can wedge, and therefore must ship reconciliation + manual repair.
- Supabase branching (much closer to Paroll's actual operation) is "ready in about 20 seconds at the median, down from about a minute and a half" ([Supabase Branching feature page](https://supabase.com/features/branching)).
- Neon: branch creation "takes ~1 second, regardless of the size of your database" because of copy-on-write storage ([Neon docs: workflow primer](https://neon.com/docs/get-started/workflow-primer), [Neon blog: instantly copy TB-size datasets](https://neon.com/blog/instantly-copy-tb-size-datasets-the-magic-of-copy-on-write)). Neon also supports self-expiring branches, i.e. TTL is a first-class property of a provisioned environment ([Neon FAQ](https://neon.com/faqs/managed-postgres-services-feature-branch-database-copies)).
- Vercel: project creation is immediate; the build is queued, and the dashboard explicitly invites the user to configure settings "while your project is deploying" ([Vercel llms-full docs](https://vercel.com/docs/llms-full.txt)) — i.e. the waiting screen is an *onboarding surface*, not a dead end.
- Railway: the "Create project" button shows a non-clickable loading state while the project is being created, and canvas actions remain available while the project is "running or provisioning" ([AnswerOverflow on Railway template deploy](https://answeroverflow.com/m/1021208140617891891), [Selfhost.dev create-a-project docs](https://docs.selfhost.dev/docs/projects/create-a-project)) — same pattern: optimistic UI, provisioning state as a first-class resource state.
- Cloudflare for SaaS bills per custom hostname: first 100 included on Free/Pro/Business, **$0.10/hostname/month after, 50,000 max**, wildcard custom hostnames + apex proxying are **Enterprise-only** ([Cloudflare for SaaS plans](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans), [domain-sdk summary](https://domain-sdk.dev/blog/cloudflare-for-saas)). Pending hostnames are billed too until deleted ([domain-sdk](https://domain-sdk.dev/blog/cloudflare-for-saas)).
- Caddy on-demand TLS: issues a certificate during the *first handshake* for an unknown SNI, "The delay is usually only a few seconds, and only that initial handshake is slow", and requires an `ask` endpoint so you can authorise per-domain issuance by querying your own DB ([Caddy Automatic HTTPS docs](https://caddyserver.com/docs/automatic-https)).
- Paystack: attaching a `plan_code` to `POST /transaction/initialize` turns the charge into a subscription; amount is ignored when a plan is attached ([Paystack Subscriptions docs](https://paystack.com/docs/payments/subscriptions/), [gopaystack client notes](https://github.com/calvin-kimani/gopaystack)). Webhooks carry an HMAC-SHA512 signature over the raw body (older header name `X-Paystack-Signature`, current docs `Paystack-Signature`) that must be verified before trusting the event ([Paystack Webhooks docs](https://paystack.com/docs/payments/webhooks/), [Paystack events reference](https://docs-v1.paystack.com/docs/events), [Hookdeck Paystack guide](https://hookdeck.com/webhooks/paystack)).

### Inferences
**Proposed design (inference) — the flow shape to copy.** Every one of the above separates four concerns Paroll must also separate:

1. **Identity** (email verified, account row created) — synchronous, <300ms, no expensive resources touched.
2. **Entitlement** (payment or trial granted) — synchronous-ish (webhook or trial grant), recorded as its own immutable event.
3. **Environment** (DB, role, storage prefix, Redis namespace, subdomain) — asynchronous, idempotent, retryable, resumable.
4. **Access** (first login) — must not depend on step 3 having finished; issue the magic link *before* provisioning and let it resolve once state is `ready`.

**Time-to-first-value targets for Paroll** (derived from Supabase branch = 20s median, Neon = 1s, Supabase full project = 60–90s):

| Stage | p50 target | p95 budget | Notes |
|---|---|---|---|
| Form submit → verification email delivered | 2s | 10s | transactional API, not SMTP relay |
| Email click → account + trial created | 300ms | 1s | pure row inserts |
| Payment redirect / webhook confirm | 2s | 30s | Paystack webhook latency is not yours to control |
| Provisioning (DB clone + migrate no-op + seed + admin user) | 15–25s | 90s | dominated by seed data volume |
| Redirect → workspace usable | +1s | +3s | wildcard TLS, so no cert wait |
| **Signup → usable workspace** | **30–45s** | **≤3 min** | |

**What the user sees** (copied from Vercel/Railway/Supabase, all cited above): a **step checklist with per-step status and elapsed time**, not a spinner:

```
✓ Verifying email            0.4s
✓ Workspace reserved         paroll.ng/acme
✓ Database created           1.2s
● Applying payroll schema    (running, 8s)
○ Loading 2026 PAYE bands & chart of accounts
○ Creating your admin login
○ Sending welcome email
```
Implement with HTMX polling `GET /onboarding/{token}/status` every 1.5s (or SSE via existing Daphne/Channels — the stack already has Channels, so SSE costs nothing new). Emit a monotonically increasing `step_index`; never let the bar go backwards on retry (clamp to `max(seen_step)`).

**Single-VPS reality check that the reference platforms hide:** Supabase/Neon/Vercel provision *compute + network + storage + DB*. Paroll provisions *one database on an existing Postgres and one directory prefix*. That is 2–3 orders of magnitude cheaper, so the honest promise is "**your workspace is ready in under a minute**" — and that promise is achievable with `CREATE DATABASE ... TEMPLATE`.

### Gaps
- No primary-source teardown found for Render, Railway, PlanetScale, Sentry, Stripe or Linear's internal provisioning state machine; the publicly documented surface is only the UI ("while your project is deploying"). Stripe's idempotency-key semantics are documented in their API reference but I did not fetch it in this pass — do not quote Stripe idempotency numbers without that fetch.
- No public data on Shopify's store-provisioning latency; Shopify is not a useful model here anyway (single shared DB, tenant = shop_id).
- No source found quantifying "abandonment vs. provisioning wait time" for B2B SaaS; the <60s target is derived from platform medians, not from churn data.

---

## 2. Provisioning state machine, where state lives, double-provision prevention, retries, compensation, repair tooling

### Takeaway
State lives in a **control-plane database that is never a tenant database** (Paroll's existing shared DB becomes the control plane). The state machine is a **small explicit enum with guarded transitions enforced in SQL/ORM**, every tenant-scoped side effect is keyed by a UUID `provisioning_id`, and every step is **re-entrant** ("check then act", never "act then hope"). Compensation is `DROP DATABASE ... WITH (FORCE)` + `DROP ROLE`, and repair is Django admin actions, not SSH.

### Cited Findings
- Postgres `CREATE DATABASE` **cannot run inside a transaction block** — so the "create DB" step can never be part of an atomic all-or-nothing unit and *must* be idempotent by existence check ([PostgreSQL 16 CREATE DATABASE](https://www.postgresql.org/docs/16/sql-createdatabase.html)).
- `CREATE DATABASE ... TEMPLATE x` **fails if any other session is connected to the template**, and locks out new connections during the copy ([PostgreSQL 16 docs](https://www.postgresql.org/docs/16/sql-createdatabase.html)). This is the single hardest concurrency constraint in the whole design.
- "Database-level configuration parameters … and database-level permissions … are **not** copied from the template database" ([PostgreSQL 16 docs](https://www.postgresql.org/docs/16/sql-createdatabase.html)) — so `GRANT`s and `ALTER DATABASE SET` (e.g. `timezone`, `statement_timeout`) must be re-applied per tenant, and a template clone does **not** carry its ACLs.
- Default strategy is `WAL_LOG` (block-by-block, most efficient for a small template), while `FILE_COPY` "forces the system to perform a checkpoint both before and after" ([PostgreSQL 16 docs](https://www.postgresql.org/docs/16/sql-createdatabase.html)). For a ~50–200MB template, `WAL_LOG` is the right default; do not "optimise" to `FILE_COPY`.
- Caddy retries certificate issuance with exponential backoff up to 1 day between attempts for 30 days, and falls back across issuers ([Caddy docs](https://caddyserver.com/docs/automatic-https)) — a good model for your own retry policy: bounded attempts, exponential backoff, then a terminal `failed` state that is *recoverable by an operator*, not by the queue.

### Inferences
**Proposed design (inference) — schema (control-plane DB).**

```python
# control/models.py  (lives in the existing shared DB = control plane)
class Tenant(models.Model):
    class State(models.TextChoices):
        REQUESTED      = "requested"        # row created at email verification
        VALIDATING     = "validating"       # slug/domain/reserved-word checks, abuse scoring
        PAYMENT_PENDING= "payment_pending"  # awaiting Paystack webhook or trial grant
        PROVISIONING   = "provisioning"     # DB/role/storage being created
        MIGRATING      = "migrating"        # schema applied / verified
        SEEDING        = "seeding"          # statutory + CoA + first admin
        READY          = "ready"
        FAILED         = "failed"           # terminal but repairable
        SUSPENDED      = "suspended"        # non-payment; DB frozen read-only
        DELETED        = "deleted"          # soft delete, hard purge after 30d

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)   # == provisioning_id
    slug = models.SlugField(unique=True)                           # subdomain label
    company_name = models.TextField()
    admin_email = models.EmailField(db_index=True)
    state = models.CharField(max_length=20, choices=State.choices, default=State.REQUESTED)
    step_index = models.PositiveSmallIntegerField(default=0)       # for UI monotonic bar
    attempts = models.PositiveSmallIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, db_index=True)
    db_name = models.CharField(max_length=63, unique=True)         # paroll_t_<12 hex>
    db_role = models.CharField(max_length=63, unique=True)         # paroll_r_<12 hex>
    db_password_enc = models.BinaryField()                         # Fernet ciphertext
    failed_step = models.CharField(max_length=40, blank=True)
    last_error = models.TextField(blank=True)
    template_version = models.CharField(max_length=40)             # git sha of migrations
    ready_at = models.DateTimeField(null=True)
    created_at / updated_at

class ProvisioningEvent(models.Model):    # append-only audit log, never updated
    tenant = FK(Tenant, related_name="events")
    at, actor ("system"|"celery"|"admin:email"), from_state, to_state, step, detail(JSONB)
```

**Guarded transitions** (single function, the only writer of `state`):

```python
ALLOWED = {
 "requested": {"validating","failed"},
 "validating": {"payment_pending","failed"},
 "payment_pending": {"provisioning","failed","deleted"},
 "provisioning": {"migrating","failed"},
 "migrating": {"seeding","failed"},
 "seeding": {"ready","failed"},
 "ready": {"suspended","deleted"},
 "failed": {"provisioning","deleted"},        # operator-triggered repair
 "suspended": {"ready","deleted"},
}

@transaction.atomic
def transition(tenant_id, to_state, *, actor, step=None, detail=None):
    t = Tenant.objects.select_for_update().get(pk=tenant_id)   # row lock = the mutex
    if to_state not in ALLOWED[t.state]:
        raise InvalidTransition(f"{t.state} -> {to_state}")
    ProvisioningEvent.objects.create(tenant=t, **{...})
    t.state = to_state; t.save(update_fields=["state","step_index","updated_at"])
```

**Double-provision prevention — three independent layers:**

1. **Row lock**: `select_for_update()` on the `Tenant` row inside the transition, so two workers cannot both move `payment_pending → provisioning`.
2. **Postgres advisory lock, session-scoped, keyed by tenant**: `SELECT pg_try_advisory_lock(hashtext('provision:'||%s))`. If it returns false, another worker owns it → exit quietly (not an error). Use `pg_advisory_xact_lock` if PgBouncer runs in `transaction` mode, because session-level advisory locks are unsafe under transaction pooling.
3. **Physical existence checks in every step** (the real safety net, because the DB is outside the transaction):

```sql
-- create_db step, idempotent
SELECT 1 FROM pg_database WHERE datname = :db_name;      -- if exists -> skip to GRANT
CREATE DATABASE "paroll_t_9f2c1a" OWNER "paroll_r_9f2c1a" TEMPLATE tenant_template
  ENCODING 'UTF8' STRATEGY = WAL_LOG;
ALTER DATABASE "paroll_t_9f2c1a" SET timezone = 'Africa/Lagos';
ALTER DATABASE "paroll_t_9f2c1a" SET statement_timeout = '15s';
ALTER DATABASE "paroll_t_9f2c1a" SET idle_in_transaction_session_timeout = '30s';
REVOKE ALL ON DATABASE "paroll_t_9f2c1a" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE "paroll_t_9f2c1a" TO "paroll_r_9f2c1a";
```
(Remember: ACLs and `ALTER DATABASE SET` are *not* inherited from the template — re-apply them every time, per the PG docs above.)

**Celery task shape (resumable, at-most-once per step):**

```python
@celery_app.task(bind=True, acks_late=True, reject_on_worker_lost=True,
                 max_retries=4, soft_time_limit=240, time_limit=300,
                 queue="provision")
def provision_tenant(self, tenant_id: str, resume_from: str | None = None):
    if not acquire_advisory_lock(f"provision:{tenant_id}"):
        return "locked-elsewhere"                      # another worker owns it
    try:
        t = Tenant.objects.get(pk=tenant_id)
        for step in STEPS:                             # ordered list of callables
            if step.done(t):                           # idempotency: skip completed
                continue
            transition(t.id, step.to_state, actor="celery", step=step.name)
            step.run(t)                                # raises -> handled below
            step.mark_done(t)                          # writes ProvisioningEvent
        transition(t.id, "ready", actor="celery")
        send_welcome_email.delay(tenant_id)            # separate queue, non-blocking
        return "ready"
    except SoftTimeLimitExceeded:
        raise self.retry(countdown=30)
    except Exception as exc:
        t.refresh_from_db(); t.attempts += 1
        t.failed_step, t.last_error = current_step, traceback.format_exc()[-4000:]
        if t.attempts >= 4:
            t.state = "failed"; t.save(); alert_ops(t)   # Sentry + ops email
            return "failed"
        t.next_retry_at = now() + timedelta(seconds=2 ** t.attempts * 15)  # 30s,60s,120s
        t.save()
        raise self.retry(exc=exc, countdown=2 ** t.attempts * 15)
    finally:
        release_advisory_lock(f"provision:{tenant_id}")
```

**Reconciler (the thing that saves you at 2am).** A `django-celery-beat` task every 60s:

```python
# find rows that claim to be provisioning but haven't moved in 10 minutes
stuck = Tenant.objects.filter(state__in=["provisioning","migrating","seeding"],
                              updated_at__lt=now()-timedelta(minutes=10))
for t in stuck:
    provision_tenant.delay(str(t.id))     # re-enqueue; advisory lock prevents doubles
```
This is exactly the failure mode Supabase hit publicly (projects stuck in provisioning for hours/days) — the difference between a 20-minute incident and a 2-day one is this loop plus an admin button.

**Compensation / rollback.** Provisioning is not a transaction, so compensate explicitly, in reverse order, and make each compensation idempotent:

```python
def compensate(t):
    drop_database(t.db_name)          # DROP DATABASE IF EXISTS x WITH (FORCE)  (PG13+)
    drop_role(t.db_role)              # DROP ROLE IF EXISTS x  (after REASSIGN OWNED if needed)
    delete_storage_prefix(t.slug)     # S3/MinIO prefix or local dir
    delete_redis_keys(f"t:{t.id}:*")  # SCAN + UNLINK, never KEYS
    transition(t.id, "failed", actor="system")
```
Policy decision (inference): **do not auto-drop on first failure.** Keep the half-built DB, set `ALLOW_CONNECTIONS false` (`ALTER DATABASE x ALLOW_CONNECTIONS false`), and let a beat task hard-delete `failed` tenants older than 72h. Rationale: a dropped DB destroys the forensic evidence you need to fix the bug that caused the failure, and disk is cheap relative to a repeated outage.

**Manual repair tooling (Django admin), all audit-logged:**

| Admin action | What it does | Guard |
|---|---|---|
| `Retry provisioning` | `transition failed → provisioning`, reset `attempts`, enqueue | requires `state=failed` |
| `Force mark ready` | sets `ready`, sets `ready_at`, emails admin | superuser only, requires `db exists` check |
| `Rotate DB password` | generate, `ALTER ROLE ... PASSWORD`, re-encrypt, restart pool | superuser, logs old key id |
| `Drop tenant database` | `DROP DATABASE ... WITH (FORCE)` | requires typing the slug |
| `Suspend` / `Restore` | `ALTER DATABASE ... ALLOW_CONNECTIONS false/true` + session revoke | billing or abuse only |
| `Re-send welcome email` | re-enqueues magic link | rate-limited 1/5min |
| `Rebuild from template` | drop + recreate + reseed (data loss) | requires typing slug + checkbox |
| `View provisioning timeline` | read-only `ProvisioningEvent` inline | — |

Add a **fleet dashboard** in admin: counts by state, oldest `payment_pending`, p50/p95 `ready_at - created_at` (compute nightly into a table; do not COUNT(*) over events per request). Colour rows by state so a wall monitor works.

### Gaps
- No public source for what Supabase/Neon's internal step list or retry counts are; the step decomposition above is my design.
- Postgres `DROP DATABASE ... WITH (FORCE)` availability: PG13+, and PG16 docs cover it under DROP DATABASE, which I did not fetch this pass — verify the exact syntax before shipping.
- I found no authoritative source on safe `max_connections` headroom for N tenant databases on one 8–16GB VPS; the PgBouncer sizing in §4 is inferred from connection-math, not measured.

---

## 3. Concrete implementation: CREATE DATABASE template, per-tenant role + secret storage, per-tenant migrate, seeding, first admin, welcome email

### Takeaway
**Do not run `migrate` per tenant at signup.** Build a `tenant_template` database once per release (`migrate` + static reference data), then per signup do `CREATE DATABASE ... TEMPLATE tenant_template` (1–3s) + a *verification* pass, then seed only the tenant-specific rows. Secrets: **Fernet-encrypted column, master key from a Docker secret file, `MultiFernet` for rotation** — Vault is the wrong tool for one VPS.

### Cited Findings
- `CREATE DATABASE` cannot run in a transaction; template must have zero connections; ACLs/`ALTER DATABASE SET` are not inherited; `WAL_LOG` is the default and best for a small template ([PostgreSQL 16 CREATE DATABASE](https://www.postgresql.org/docs/16/sql-createdatabase.html)).
- Django's `migrate` "operates on one database at a time, so you call it once per tenant with the database option"; the safe shape is a management command that loops over tenant aliases ([Zyneto: database-per-tenant vs shared schema](https://zyneto.com/blog/database-per-tenant-vs-shared-schema)).
- `django-isolated-tenants` exists as a packaged solution for "database-per-tenant routing and fleet migrations for Django" ([PyPI](https://pypi.org/project/django-isolated-tenants/)) — i.e. you can buy the fleet-migration loop instead of writing it.
- Runtime routing by hostname (`<tenant>.example.com` → tenant DB) is the standard production pattern for Django DB-per-tenant ([Pedro Mansan: database-per-tenant in Django](https://mansan.dev/writing/multi-db-router)).
- Connection management is repeatedly named as the cost of DB-per-tenant ("The price is connection management, runtime…") ([Medium: one database per tenant](https://medium.com/swastikgorai/one-codebase-n-databases-multi-tenancy-in-django-with-one-database-per-tenant-c6ef43114778)).

### Inferences
**3.1 Template strategy (the single biggest latency decision).**

| Approach | Per-signup time | Risk | Verdict |
|---|---|---|---|
| `migrate` in a Celery worker per tenant (`call_command('migrate', database=alias)`) | 20–90s for a real payroll schema (hundreds of migrations), and *grows every release* | each new migration slows signup; a broken migration breaks *new signups only* | fallback only |
| `subprocess: manage.py migrate --database=x` | +1.5–3s Python startup per invocation | worse memory (two interpreters), harder error capture | no |
| **`CREATE DATABASE ... TEMPLATE tenant_template`** | **1–3s** (≈100–300MB template, `WAL_LOG`) | template must be quiescent; serialized by the template lock | **yes** |
| `pg_dump \| psql` | 10–60s | piping, partial failure, no atomicity | no |

Build the template on every deploy (a `release` step in the web container's entrypoint, before gunicorn starts):

```bash
# scripts/build_tenant_template.sh — runs once per release, ~60s
psql -v ON_ERROR_STOP=1 "$CONTROL_DSN" <<'SQL'
DROP DATABASE IF EXISTS tenant_template WITH (FORCE);
CREATE DATABASE tenant_template TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C.UTF-8' LC_CTYPE 'C.UTF-8';
SQL
DATABASE_URL="$TEMPLATE_DSN" python manage.py migrate --noinput
DATABASE_URL="$TEMPLATE_DSN" python manage.py loaddata statutory/nga_2026_paye.json statutory/nga_pension.json \
                                                      coa/nga_sme_chart.json currencies.json
psql "$TEMPLATE_DSN" -c "VACUUM (ANALYZE);"
psql -v ON_ERROR_STOP=1 "$CONTROL_DSN" -c "UPDATE control_release SET template_version='$GIT_SHA', built_at=now();"
```

Critical detail: **`template0`, not `template1`**, as the base — `template0` is pristine and lets you pin encoding/locale ([PG docs](https://www.postgresql.org/docs/16/sql-createdatabase.html)); more importantly, never let anything connect to `tenant_template` except the build job and `CREATE DATABASE`, or clones will fail with "source database is being accessed by other users".

**Serialize clones.** Because a clone locks the template, concurrent signups serialize there. That is *fine* at 1–3s each, but make it explicit with a global advisory lock so you get queueing, not errors:

```python
with advisory_lock("template:tenant_template", timeout=120):   # blocks, FIFO-ish
    conn.cursor().execute(f'CREATE DATABASE "{db_name}" OWNER "{role}" TEMPLATE tenant_template')
```
Throughput ceiling: ~20–30 clones/minute on one VPS with NVMe. Beyond that, add a second template (`tenant_template_b`) and alternate — cheap, and the only horizontal trick that doesn't need new hardware.

**Drift safety.** Record `template_version` on the Tenant. A nightly beat task compares each tenant's `django_migrations` max(applied) against the template's and enqueues `migrate_tenant` for laggards — that's the fleet-migration path for releases (see §4), and it means signup never depends on migration correctness.

**3.2 Per-tenant role + password.**

```sql
CREATE ROLE "paroll_r_9f2c1a" LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
ALTER ROLE "paroll_r_9f2c1a" SET default_transaction_isolation = 'read committed';
-- revoke the public schema default in PG15+: the role should not own the schema
```
Password: `secrets.token_urlsafe(32)` (43 chars, URL-safe, no shell-quoting pain). Never log it; never put it in `Tenant.__str__`; redact in Sentry (`before_send`).

**Secret storage comparison (one VPS, small team):**

| Option | Ops cost | Rotation | Verdict |
|---|---|---|---|
| **Fernet column (`cryptography.fernet`, key in Docker secret file)** | ~0 (20 lines) | `MultiFernet([new, old])`, re-encrypt lazily on read | **recommended** |
| SOPS + age | needs a key file + `sops exec-env`; great for *config*, awkward for per-row runtime secrets | manual | use for `.env`/compose secrets, not for 500 DB passwords |
| Docker secrets | file at `/run/secrets/*`, immutable per service, no API, no rotation | redeploy | use for the **master key only** |
| HashiCorp Vault | +300–500MB RAM, unseal ceremony, another failure domain, another backup | good | **no** on one VPS |

```python
# control/crypto.py
from cryptography.fernet import Fernet, MultiFernet
keys = [open(p).read().strip() for p in os.environ["FERNET_KEY_FILES"].split(":")]  # newest first
_f = MultiFernet([Fernet(k) for k in keys])

def seal(pw: str) -> bytes:  return _f.encrypt(pw.encode())
def open_(ct: bytes) -> str: return _f.decrypt(bytes(ct)).decode()
```
Key material: `docker secret` → `/run/secrets/fernet_key`; back it up **off-box** (a lost key means every tenant DB password is unrecoverable — though recoverable by `ALTER ROLE` since you're the superuser, so the blast radius is bounded; say that in the runbook).

Store the DSN parts, not a URL, so the password never appears in a log line: `db_name`, `db_role`, `db_password_enc`, `db_host` (the `db` service name), and build the alias at runtime.

**3.3 Django database routing for N tenants.** Static `DATABASES` cannot hold 500 entries. Use runtime aliases with an LRU cap:

```python
# tenant/db.py
_aliases: OrderedDict[str, str] = OrderedDict()   # alias -> db_name
MAX_LIVE_ALIASES = 24

def alias_for(tenant) -> str:
    alias = f"t_{tenant.id.hex[:12]}"
    if alias not in settings.DATABASES:
        if len(_aliases) >= MAX_LIVE_ALIASES:
            old, _ = _aliases.popitem(last=False)
            connections[old].close(); del settings.DATABASES[old]
        settings.DATABASES[alias] = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": tenant.db_name, "USER": tenant.db_role,
            "PASSWORD": open_(bytes(tenant.db_password_enc)),
            "HOST": "pgbouncer", "PORT": 6432,
            "CONN_MAX_AGE": 60, "OPTIONS": {"options": "-c statement_timeout=15000"},
            "ATOMIC_REQUESTS": False,
        }
        _aliases[alias] = tenant.db_name
    return alias

class TenantRouter:
    def db_for_read(self, model, **h):  return getattr(g, "tenant_alias", None)
    def db_for_write(self, model, **h): return getattr(g, "tenant_alias", None)
    def allow_migrate(self, db, app_label, **h): return db == "default" or db.startswith("t_")
```
Set `g.tenant_alias` in `ActiveCompanyMiddleware`'s replacement (subdomain → Tenant cache lookup in Redis, 60s TTL). **Never** let a control-plane model be read from a tenant alias: put control-plane apps in a router `allow_relation`/`allow_migrate` allowlist, and add a test that asserts `Tenant.objects.using(tenant_alias)` raises.

**PgBouncer is mandatory, not optional.** Django opens one connection per (process × alias). 4 gunicorn workers × 24 aliases = 96 connections *per web container*, plus Celery. Put PgBouncer in `transaction` mode in front of Postgres:

```ini
[pgbouncer]
pool_mode = transaction
max_client_conn = 1000
default_pool_size = 25
reserve_pool_size = 5
server_idle_timeout = 60
```
Consequence to design around: **transaction pooling breaks session state** — no `SET search_path`, no session-level advisory locks, no `LISTEN/NOTIFY` (Channels already uses Redis, so this is fine), no prepared statements unless `max_prepared_statements=200`. Use `pg_advisory_xact_lock`/`pg_try_advisory_xact_lock` everywhere instead of session locks.

**3.4 Seeding.** Split into (a) *reference/statutory data already in the template* (PAYE bands, pension rates, chart of accounts, currencies, leave types) and (b) *per-tenant bootstrap rows* (the Company row, default warehouse/location, admin User, numbering sequences, feature flags, subscription row). (b) is small — 20–200 rows — and should be one transaction on the tenant alias:

```python
@transaction.atomic(using=alias)
def seed_tenant(t, form_data):
    Company.objects.using(alias).create(name=form_data["company_name"], slug=t.slug,
                                        tin=form_data.get("tin"), state=form_data["state"],
                                        fiscal_year_start=1, currency="NGN")
    u = User.objects.using(alias).create(email=t.admin_email, is_staff=True, is_superuser=True,
                                          must_set_password=True)
    ...
```
Statutory data belongs in the template, not in seed, because it changes on a *release* cadence (Finance Act 2026 bands), not a *signup* cadence — otherwise 500 tenants drift and you need a fan-out update job every January. Keep the JSON fixtures in git, versioned, and record `statutory_version` per tenant.

**3.5 First admin login without a password round-trip.** Do not email a password. Issue a single-use, signed, tenant-scoped token *at account creation* (before provisioning finishes) and resolve it after `ready`:

```python
token = signing.dumps({"t": str(tenant.id), "u": str(user_id), "p": "setpw"}, salt="first-login")
# URL: https://acme.paroll.ng/first-login/<token>/   (7-day expiry, single use via nonce table)
```
On GET: if `tenant.state != ready`, show the same provisioning checklist (the link becomes a status page — this is how you avoid dead links when provisioning is slow); if `ready`, set a short-lived signed cookie on the tenant subdomain, force password set (≥12 chars, zxcvbn ≥3), then TOTP enrolment prompt, then land on the dashboard with a 5-item setup wizard (add employees → import CSV → set pay day → run a test payroll → invite a colleague).

**Cross-subdomain session note:** cookies for `*.paroll.ng` can be scoped `Domain=.paroll.ng`, but do **not** do that for tenant sessions — a compromised tenant app would then be able to fixate sessions on another tenant. Keep session cookies host-only per subdomain and use the one-time token for the hop from marketing site → tenant.

**3.6 Media/storage isolation.** Three options, in order of preference:
1. **MinIO container** (S3 API, ~80–150MB RSS) with one bucket per tenant `paroll-t-<id>` and per-bucket policy; `django-storages` S3 backend, presigned URLs. Gives you a migration path to Cloudflare R2/S3 later with zero code change. Recommended.
2. Local dir `/srv/paroll/media/t_<id>/` with a custom `FileSystemStorage(location=...)` — simplest, but path traversal and `collectstatic` confusion are real, and backups must remember every dir.
3. Shared bucket + key prefix `t/<id>/` — cheapest isolation, weakest guarantee (one buggy `delete_prefix` wipes everyone).

Whatever you pick: the storage credential must be tenant-scoped or the storage layer must enforce prefixes; "we'll be careful in code" is not isolation.

**3.7 Redis isolation.** Do **not** use Redis logical DBs (`SELECT n`): capped at 16 by default, and Celery/caches get cross-contaminated. Use **one Redis, key prefixes** (`t:<uuid>:cache:*`, `t:<uuid>:lock:*`, `t:<uuid>:chan:*`) and, if you want blast-radius reduction, a **second Redis instance** for Celery broker vs cache (2 containers, ~20MB each). For "isolated background jobs", the practical pattern is per-tenant *rate limits* and *queue routing*, not per-tenant brokers:

```python
CELERY_TASK_ROUTES = {"provisioning.*": {"queue": "provision"},
                      "payroll.run.*":  {"queue": "payroll"},   # heavy, concurrency 2
                      "email.*":        {"queue": "email"}}
# per-tenant throttle inside the task, not via routing
if not redis.set(f"t:{tid}:payroll:lock", 1, nx=True, ex=1800): raise AlreadyRunning
```

### Gaps
- No measured benchmark found for `CREATE DATABASE ... TEMPLATE` latency at 100–300MB on a VPS; the 1–3s figure is an estimate. **Measure it on the target VPS before promising a number in marketing copy.**
- No source on Django 5.1 specifics for runtime `DATABASES` mutation; the LRU-alias pattern is widely used but not officially documented — verify `connections.close_all()` behaviour under Channels/Daphne before relying on alias eviction in the ASGI process.
- NDPA/NDPR storage-location rules for tenant backups (local disk vs object storage vs cross-border) were not researched here — see §8 gaps.

---

## 4. Provisioning under load: queue design, concurrency, memory, worker death, timeouts, p95

### Takeaway
Use **four small queues** (`provision`, `migrate`, `email`, `payroll`) with `provision` at concurrency 2 and `worker_prefetch_multiplier=1`, **`acks_late=True` + `reject_on_worker_lost=True`** so a dying worker re-delivers the task, and rely on the idempotent step checks from §2 for safety. Budget: **p50 20s / p95 90s**; the only stage that can blow the budget is seeding large fixtures.

### Cited Findings
- Celery's `acks_late` + `reject_on_worker_lost` combination is the documented way to avoid losing a task when a worker process is killed mid-execution ([Celery docs: tasks — `acks_late`, `reject_on_worker_lost`](https://docs.celeryq.dev/en/stable/userguide/tasks.html)).
- Celery retries with `countdown` and exponential backoff are supported directly on the task (`self.retry(countdown=...)`) and `max_retries` bounds it ([Celery docs: task retries](https://docs.celeryq.dev/en/stable/userguide/tasks.html#retrying)).
- Caddy's certificate pipeline is a concrete example of the right backoff shape: retry with exponential backoff to a 1-day ceiling for 30 days, then stop and surface an error ([Caddy docs](https://caddyserver.com/docs/automatic-https)).
- Redis-backed Celery has a documented visibility-timeout hazard: a task acked late must finish before `visibility_timeout` or it is redelivered — the default is 1 hour, so long tasks must either raise it or stay under it ([Celery docs: Redis broker notes](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html)).

### Inferences
**Proposed design (inference) — docker-compose worker topology** (fits a single 8–16GB / 4–8 vCPU VPS):

```yaml
  pgbouncer:
    image: edoburu/pgbouncer:1.23.1
    environment: { DB_HOST: db, POOL_MODE: transaction, MAX_CLIENT_CONN: "1000", DEFAULT_POOL_SIZE: "25" }
    ports: ["6432"]

  worker-provision:                  # CPU-light, IO-light, latency-critical
    command: celery -A paroll worker -Q provision -c 2 --max-memory-per-child=200000
             --prefetch-multiplier=1 -Ofair -n provision@%h
    deploy: { resources: { limits: { memory: 512M } } }

  worker-default:                    # app + payroll + email
    command: celery -A paroll worker -Q celery,payroll,email -c 4 --max-memory-per-child=350000
             -Ofair -n default@%h
    deploy: { resources: { limits: { memory: 1G } } }

  worker-migrate:                    # fleet migrations only, one at a time
    command: celery -A paroll worker -Q migrate -c 1 --max-memory-per-child=300000 -n migrate@%h
    profiles: ["ops"]                # start on demand during a release
```
`-Ofair` matters: with the default prefetch, a worker will hoard messages and a slow task blocks the fast ones. `--max-memory-per-child` recycles interpreters — Django+Celery workers leak ~1–3MB/task in the wild, and a recycled child is much cheaper than an OOM-killed container at 3am.

**Numbers to size against** (single VPS, NVMe, PG16 with `shared_buffers=2GB`):

| Operation | CPU | Wall time | Concurrency limit | Blocker |
|---|---|---|---|---|
| `CREATE DATABASE ... TEMPLATE` (150MB) | 1 core burst | 1–3s | 1 (template lock) | template exclusivity |
| `GRANT`/`ALTER DATABASE` | ~0 | <50ms | unlimited | — |
| seed tenant rows (~150 inserts) | ~0 | 0.2–0.8s | unlimited | — |
| bcrypt/argon2 password hash ×2 | 200ms | 200ms | — | CPU |
| welcome email API call | 0 | 0.3–1s | provider rate limit | network |
| **total** | | **3–6s compute + queue wait** | | |

So the p95 driver is **queue wait, not work**. At 2 provision workers × 5s/task = 24 signups/min theoretical; realistically 8–12/min. A launch spike of 200 signups/hour is 3.3/min — comfortably inside budget. If you ever exceed it, the answer is a second `worker-provision` container (they coordinate via the advisory lock), not a bigger machine.

**Timeouts, in layers:**

| Layer | Setting | Why |
|---|---|---|
| Task soft/hard | `soft_time_limit=240`, `time_limit=300` | a hung `CREATE DATABASE` (disk full, lock) must die before visibility timeout |
| Broker | `visibility_timeout=1800`, `broker_transport_options={"visibility_timeout": 1800}` | must exceed `time_limit`, else duplicate delivery |
| DB statement | `statement_timeout=15s` per tenant alias; `lock_timeout=5s` for DDL | a table-lock wait must not eat the task budget |
| Postgres lock wait | `SELECT ... FOR UPDATE` with `NOWAIT` on the Tenant row | fail fast instead of queueing behind a stuck transaction |
| HTTP | Paystack/email calls `timeout=(3.05, 10)` | requests' default of "forever" is how workers die |
| Template clone | `SET lock_timeout='120s'` before `CREATE DATABASE` | bounded wait for the template lock |

**Worker dies mid-provision — exactly what happens.** Task was `acks_late=True`, so Redis redelivers after `visibility_timeout` (or immediately on `reject_on_worker_lost`). New worker takes the advisory lock (the old one's session lock died with its connection — this is why *session*-level locks are correct here and why PgBouncer transaction mode forces you to use xact locks instead; see §3.3) and resumes at the first step whose `done()` check fails. Consequences: no duplicate DB (existence check), no duplicate role (`CREATE ROLE` guarded by `pg_roles` lookup), no duplicate admin user (get-or-create on email), possibly a duplicate welcome email → mitigate with an idempotency key on the email send (`Idempotency-Key: welcome:{tenant_id}`), which most transactional providers honour, and a `welcome_sent_at` column checked first.

**Fleet migrations (the other half of "provisioning").** Never run tenant migrations inside signup. Instead:

```python
@celery_app.task(queue="migrate")
def migrate_one(tenant_id):
    with advisory_lock(f"migrate:{tenant_id}", timeout=1):   # try-lock, skip if busy
        call_command("migrate", database=alias_for(t), interactive=False, verbosity=0)
        check_schema_version(t)     # assert django_migrations count == template count

# release step: canary then fan out
migrate_one.delay(canary_tenant_id)
# beat task every 2 min drains a "migrate_candidates" table: 10 tenants per tick,
# with pause_on_failure=True — first failure halts the fan-out and pages you.
```
Constraints: `migrate` on a tenant DB takes 5–120s depending on the migration; at 1 migrate worker you get ~30–60 tenants/hour. For 500 tenants that is a 10-hour rolling release — acceptable if migrations are additive, **not** acceptable if you need same-day DDL. Mitigation for big changes: run the migration in the *template build*, then for tenants run only the delta, or use `CREATE INDEX CONCURRENTLY`-friendly migrations and accept a two-release expand/contract.

**Memory of migrate processes:** a Django `migrate` peaks ~120–200MB RSS for a large app; with `call_command` in an existing worker it's *your* worker's memory, so put `migrate` on its own queue with `--max-memory-per-child=300000` and `concurrency=1`. Do not use `subprocess` — it doubles peak RSS (parent + child) and loses the exception traceback you need for the failed-migration admin view.

**Keeping p95 under a few minutes — the checklist:**
1. Template clone, not migrate (§3.1).
2. Wildcard DNS + wildcard TLS so subdomain creation is *zero* API calls (§5).
3. Do **not** call Paystack synchronously in the request path; page the provisioning screen immediately and let the webhook drive the state.
4. Verify email *before* provisioning (cheap rejection) — a bad email is the #1 wasted provision.
5. Pre-warm the tenant DB connection pool for the new alias before redirecting, so the first page render isn't 1.5s of TCP+TLS.
6. Monitor `ready_at - created_at` per day as a histogram, alert if p95 > 180s for 10 min.

### Gaps
- No hard data on Celery+Redis redelivery latency after `reject_on_worker_lost`; the "immediate" claim is documented behaviour but worth verifying with a kill-test in staging.
- No benchmark found for concurrent `CREATE DATABASE ... TEMPLATE` throughput on a single Postgres 16 instance; the 20–30/min figure is arithmetic, not measurement.
- `-Ofair` + `prefetch_multiplier=1` interaction with priority queues is documented as "roughly", not exactly, fair; verify behaviour if you later add task priorities.

---

## 5. Subdomains, TLS at signup, email deliverability, and the first-login experience

### Takeaway
**Wildcard DNS + wildcard certificate, one pair, done at deploy time.** Per-tenant ACME issuance is the wrong default: Let's Encrypt caps you at 50 certificates per registered domain per 7 days and 5 per identical identifier set, so a growth spike can hard-block new customer signups for a week. Use Caddy's on-demand TLS *only* for customer-owned custom domains (with an `ask` endpoint). Email: one authenticated sending domain, SPF+DKIM+DMARC, and a provider with a Nigerian-friendly API (Paystack-adjacent or Resend/Postmark); first login is a one-time signed link, never a password email.

### Cited Findings
- Let's Encrypt limits: **50 certificates per registered domain per 7 days** (global across accounts), **5 per exact set of identifiers per 7 days**, **300 new orders per account per 3 hours**, **5 authorization failures per identifier per hour**; revoking certificates does not reset limits ([Let's Encrypt Rate Limits, updated 2026-08-05](https://letsencrypt.org/docs/rate-limits/)).
- Let's Encrypt recommends large integrators "use one account for many customers" and notes account creation is limited to 10 per IP per 3 hours ([Let's Encrypt Rate Limits](https://letsencrypt.org/docs/rate-limits/)).
- Wildcard certificates require the **DNS-01** challenge at Let's Encrypt ([Caddy Automatic HTTPS — wildcard section](https://caddyserver.com/docs/automatic-https); [LE challenge types](https://letsencrypt.org/docs/challenge-types/)).
- Caddy can serve `*.example.com` from a single wildcard cert, and as of Caddy 2.10 will reuse the wildcard for individual subdomains "unless explicitly configured" with `force_automate` ([Caddy docs](https://caddyserver.com/docs/automatic-https)).
- Caddy on-demand TLS must be "both enabled and restricted"; the restriction is an `ask` endpoint it calls to decide whether to issue for an SNI, typically backed by your accounts table ([Caddy docs](https://caddyserver.com/docs/automatic-https)).
- Caddy rate-limits itself to 10 attempts per ACME account per 10 seconds ([Caddy docs](https://caddyserver.com/docs/automatic-https)).
- Cloudflare for SaaS: 100 custom hostnames included, then $0.10/hostname/month; wildcard custom hostnames are Enterprise-only ([Cloudflare plans](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans)).
- Gmail and Yahoo have enforced bulk-sender authentication (SPF/DKIM/DMARC + one-click unsubscribe) since February 2024, and Outlook.com since May 2025; senders must authenticate or be rejected/spam-foldered ([devya.dev field notes, 2025](https://devya.dev/blogs/transactional-email-spf-dkim-dmarc-react-email-resend-nextjs-field-notes); [smtpcompared guide](https://smtpcompared.com/guides/transactional-email-deliverability)).
- Gmail requires SPF or DKIM from every sender and all three from anyone sending more than 5,000 messages a day to Gmail ([smtpcompared](https://smtpcompared.com/guides/transactional-email-deliverability)) — a threshold Paroll will not hit soon, so `p=none` → `p=quarantine` can be gradual.
- ESPs commonly rewrite the envelope `MAIL FROM` to a bounce domain they control, so SPF aligns with *their* domain and DKIM carries your alignment — meaning **DKIM with a custom selector is the load-bearing record** ([DMARC analyzer: ESP selector conventions](https://dmarc-online-analyzer.com/help/en/dmarc-transactional-email-setup.html), [Bouncewise SPF/DKIM/DMARC guide](https://bouncewise.app/guides/spf-dkim-dmarc-transactional-email)).
- Postmark positions deliverability as its primary differentiator ([captaindns Postmark technical guide](https://www.captaindns.com/en/blog/postmark-transactional-email-technical-guide)); Postmark publishes DMARC/deliverability guides ([Postmark guides](https://postmarkapp.com/guides)); Resend publishes a "why emails go to spam" checklist with `dns.email` verification ([Resend guide](https://resend.com/guides/email/deliverability/why-emails-go-to-spam)).

### Inferences
**Proposed design (inference) — DNS/TLS topology.** Three hostnames, all wildcard, all resolved at deploy:

| Purpose | Record | Cert |
|---|---|---|
| Marketing | `paroll.ng` (A → VPS) | single-name cert, auto |
| Tenant workspaces | `*.paroll.ng` (A → VPS, wildcard DNS) | **one wildcard cert, DNS-01, issued at deploy** |
| Customer custom domains (later) | CNAME → `tenants.paroll.ng` | on-demand TLS + `ask` |

Wildcard DNS means **subdomain creation at signup is a database insert, 0ms**. This is the single highest-leverage decision in this section: it removes DNS API latency, DNS propagation, and ACME from the signup critical path entirely.

Wildcard cert issuance needs DNS-01, so build Caddy with the Cloudflare (or your registrar's) DNS module:

```
# Caddyfile
{
  email ops@paroll.ng
  # DNS provider token from env, not inline
}

paroll.ng {
  root * /srv/paroll/marketing
  encode zstd gzip
  file_server
  try_files {path} {path}.html /index.html
}

*.paroll.ng {
  tls {
    dns cloudflare {env.CF_DNS_API_TOKEN}
    resolvers 1.1.1.1 8.8.8.8
  }
  reverse_proxy web:8000 {
    header_up X-Real-IP {remote_host}
    header_up X-Forwarded-Proto https
  }
}

# custom domains only — restricted on-demand
{
  on_demand_tls {
    ask http://web:8000/internal/tls/ask
    interval 2m
    burst 5
  }
}
```
```python
# the ask endpoint Caddy calls — must be fast and must not leak tenant existence
def tls_ask(request):
    domain = request.GET["domain"]
    ok = Tenant.objects.filter(custom_domain=domain, state__in=["ready","suspended"]).exists()
    return HttpResponse(status=200 if ok else 403)
```

Rate-limit math for the fallback (per-host certs) to justify not doing it: 50 certs/registered-domain/week means **the 51st new customer in a week cannot get HTTPS**, and because the limit is global across accounts ([LE](https://letsencrypt.org/docs/rate-limits/)) you cannot dodge it with a second ACME account. Wildcard certs are exempt from that pressure (one cert, renewed via ARI which is rate-limit-exempt per LE docs). Also note `*.paroll.ng` in Certificate Transparency logs does **not** leak customer names — a real privacy benefit over per-tenant certs.

nginx alternative if you don't want Caddy: `ssl_certificate *.pem` + `server_name ~^(?<slug>[a-z0-9-]+)\.paroll\.ng$;` and a `map` to upstream. But you then own certbot renewal and DNS-01 hooks, and you lose on-demand TLS for custom domains. **Caddy wins on one VPS.**

**Cloudflare in front or not?** If you proxy `*.paroll.ng` through Cloudflare, you get free DDoS/WAF and the wildcard DNS record, but: (a) proxied wildcards on non-Enterprise require the record to be DNS-only *or* you buy Cloudflare for SaaS at $0.10/hostname/mo for custom hostnames ([CF plans](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans)); (b) you must set `X-Forwarded-For` trust correctly in Django (`SECURE_PROXY_SSL_HEADER`, `USE_X_FORWARDED_HOST`) or password-reset links break. Recommendation: **Cloudflare proxy ON for `paroll.ng` marketing** (cheap WAF), **DNS-only for `*.paroll.ng`** initially (origin Caddy terminates TLS), revisit if you get attacked. Do not put payroll behind a proxy you can't debug: the 5-minute "why is login slow" investigation is much harder with a CDN in the path.

**Email deliverability — concrete setup.**

```
paroll.ng.                     TXT  "v=spf1 include:spf.<esp>.net -all"        # hard fail, not ~all
resend._domainkey.paroll.ng.   TXT  "v=DKIM1; k=rsa; p=MIGf..."                  # provider selector
_dmarc.paroll.ng.              TXT  "v=DMARC1; p=none; rua=mailto:dmarc@paroll.ng; fo=1; adkim=s; aspf=s"
bounce.paroll.ng.              CNAME <esp bounce domain>                          # envelope domain
mail.paroll.ng.                A     <VPS or ESP>                                  # only if you send yourself
```
Rollout: `p=none` for 2 weeks while reading `rua` reports → `p=quarantine; pct=25` → `p=quarantine; pct=100`. Keep the DMARC record separate from SPF (one SPF record only; multiple SPF records is a silent misconfiguration).

Provider choice, Nigeria-first reality:
- **Resend** — best DX (Django: plain `requests.post` to `https://api.resend.com/emails`), good docs, cheap; watch region latency from a Lagos VPS to their EU/US endpoints (adds ~150–250ms, irrelevant for async email).
- **Postmark** — best deliverability reputation and separate transactional/broadcast streams (protects password-reset deliverability from marketing blasts) ([captaindns](https://www.captaindns.com/en/blog/postmark-transactional-email-technical-guide)).
- **Amazon SES** — cheapest at volume, but new-account sandbox + a shared-IP reputation you don't control; requires a support ticket to leave sandbox.
- **Local Nigerian providers / SMTP relays** — I found **no** reliable source comparing Nigerian ESP deliverability; do not assume a local relay improves Gmail inboxing (it usually doesn't; reputation follows the sending domain and IP, not geography).
- **Never send from the VPS's own IP.** A fresh VPS IP has zero sending reputation and most Lagos ISPs/VPS providers have rDNS you can't set; you'll land in spam. Use an ESP over HTTPS API. Also: **use a subdomain for product mail** (`notify.paroll.ng`) so marketing blasts can't poison transactional reputation.

Critical: **verification and welcome mail must be queued, not sent in the request.** `send_welcome_email.delay()` on the `email` queue with retry, and store `email_events` (sent/delivered/bounced/complained webhooks) so you can suppress hard-bounced addresses — Paystack/ESP webhooks both matter here.

**First login: magic link vs OTP vs password.** For Nigerian B2B payroll buyers: password + email verification at signup (they expect it, and NDPA-wise it's the least surprising), then **TOTP 2FA mandatory for the admin** because payroll data is high-value. Magic link is great for the *first* hop (no password to invent during a provisioning wait), but bad as the primary factor for payroll (email account compromise = payroll compromise, and shared finance inboxes are common). Concretely:
1. Signup: email + password (zxcvbn ≥3) — password set *before* provisioning, so the wait isn't blocking.
2. Verify email → account row.
3. Provisioning screen → on ready, redirect to `https://{slug}.paroll.ng/auth/handoff/?t=<signed 60s token>` which sets a host-only session cookie.
4. Inside: force TOTP enrolment (`django-otp` + `qrcode`), recovery codes download, then setup wizard.
5. Password reset: always via emailed token; **never** SMS OTP (Nigerian SMS delivery is unreliable and SIM-swap is a known fraud vector — flag as an inference, no source fetched).

Avoid: sending the DB password or initial credentials by email; embedding the tenant subdomain in a link that 404s during provisioning (use the status page).

### Gaps
- No source found on Nigerian transactional-email deliverability benchmarks or on whether Gmail/Yahoo treat `.ng` sending domains differently; treat "local provider = better inboxing" as unverified.
- Paystack's exact webhook retry schedule and timeout were not retrievable (paystack.com/docs returned HTTP 403 to the fetcher this pass); **assume at-least-once delivery with retries and design idempotency accordingly** — verify in the Paystack dashboard's webhook logs before launch.
- No authoritative figure for NDPC registration thresholds / cross-border transfer rules for a payroll SaaS; needs a Nigerian lawyer, not a web search (see §8).
- Whether Cloudflare's free plan allows proxying a wildcard `*.paroll.ng` record (vs DNS-only) needs verification on the account, not from docs.

---

## 6. Anti-abuse at signup: verification, disposable email, rate limits, CAPTCHA, honeypots, trial abuse

### Takeaway
Abuse control is **layered cheap→expensive**: Turnstile + honeypot (free, blocks bots) → email verification (blocks 80%+ of junk, costs one email) → per-IP/per-domain rate limits (blocks scripted floods) → trial entitlement rules keyed to *verified email domain + phone + card fingerprint* (blocks repeat trials). **Nothing expensive (DB creation) happens before email verification** — that ordering is the whole defence.

### Cited Findings
- Cloudflare Turnstile is free, runs on any site without routing traffic through Cloudflare, and offers Managed / Non-interactive / Invisible modes ([Cloudflare Turnstile product page](https://www.cloudflare.com/products/turnstile/), [Turnstile docs](https://developers.cloudflare.com/turnstile/), [Ninja Forms: three modes](https://ninjaforms.com/cloudflare-turnstile-captcha-alternative-guide/)).
- Turnstile requires **server-side validation** of the returned token against `siteverify`; client-side-only integration is bypassable ([pycvala integration guide](https://pycvala.de/blog/cloudflare/cloudflare-turnstile-captcha-alternative-guide/), [Basin docs](https://docs.usebasin.com/spam-protection/turnstile/)).
- Putting a price/limit on an API "stopped [abuse] dead" — Troy Hunt's account of adding rate limits to a free API ([Troy Hunt: Fighting API bots with invisible Turnstile](https://www.troyhunt.com/fighting-api-bots-with-cloudflares-invisible-turnstile/)).
- Let's Encrypt's own signup-abuse control is a token bucket with burst + refill (e.g. 10 registrations/IP/3h, refilling 1 per 18 min), which is a good template for per-IP signup limits ([LE rate limits](https://letsencrypt.org/docs/rate-limits/)).

### Inferences
**Proposed design (inference) — the funnel with costs attached.**

| Gate | Cost to attacker | Cost to you | Where |
|---|---|---|---|
| Honeypot field (`company_website_confirm`, CSS-hidden) + submit-time <2s check | ~0 | 0 | form |
| Turnstile (invisible) server-verified | ~$0.001/solve | free | form POST |
| Per-IP rate limit: 3 signups/hour, 10/day | proxy pool | nginx | `limit_req zone=signup burst=5 nodelay` |
| Per-email-domain limit: 2 pending signups/domain/24h | new domain | free | Redis counter |
| Email verification (24h token) | working inbox | 1 email | before provisioning |
| Disposable-domain blocklist | ~0 | free | vendored list |
| MX + optional SMTP RCPT probe | low | ~1s | before provisioning |
| Trial entitlement: 1 per verified domain + 1 per phone (E.164 normalised) | real company | free | DB unique constraint |
| Card fingerprint (`authorization.authorization_code`) reuse across tenants | stolen card | free | Paystack payload |
| Manual review queue for `employees > 200` self-serve claims | human | your time | admin |

**Implementation details that matter:**

```python
# nginx
limit_req_zone $binary_remote_addr zone=signup:10m rate=3r/h;
limit_req_zone $binary_remote_addr zone=verify:10m rate=10r/m;
server { location = /signup { limit_req zone=signup burst=5 nodelay; proxy_pass http://web:8000; } }
```
Behind Cloudflare, `$binary_remote_addr` is the CF edge IP — you must use `real_ip_header CF-Connecting-IP` + `set_real_ip_from` Cloudflare ranges, or your rate limit becomes one global bucket (an easy self-DoS).

```python
DISPOSABLE = set(load_lines("data/disposable_email_blocklist.conf"))  # e.g. github.com/disposable-email-domains
FREE = {"gmail.com","yahoo.com","outlook.com","hotmail.com","icloud.com","proton.me"}

def validate_signup(form, request):
    if form.cleaned_data["website_confirm"]:            # honeypot
        raise SilentReject()
    if not turnstile_ok(request.POST["cf-turnstile-response"], request.META["REMOTE_ADDR"]):
        raise ValidationError("Verification failed, try again.")
    domain = form.cleaned_data["email"].rsplit("@", 1)[1].lower()
    if domain in DISPOSABLE: raise ValidationError("Please use your work email.")
    if not has_mx(domain):   raise ValidationError("That email domain can't receive mail.")
    if ratelimit_exceeded(f"signup:dom:{domain}", 2, 86400): raise ValidationError("Too many signups for this domain.")
```
Note on free-email domains: **warn, don't block.** A 12-person Lagos company may genuinely use Gmail; blocking it costs real revenue. Instead: flag `is_free_email=True`, route those to a 7-day trial instead of 14, and require a phone number.

**Trial abuse — the actual leak.** The expensive resource is the DB + your onboarding attention, not CPU. Rules (inference):
- Trial length 14 days, **no card** (Nigerian card penetration + trust: card-up-front kills conversion; benchmarks show card-required trials convert ~30–50% but at far lower signup volume — [First Page Sage via Octoagency](https://octoagency.io/blog/b2b-saas-website-conversion-rate-statistics), [1capture 2026 survey](https://www.1capture.io/blog/free-trial-conversion-benchmarks-2025)).
- One trial per **verified email domain** and per **normalised phone** (`+234...`), enforced by a unique partial index.
- On first payment, store `paystack_customer_code` and `authorization_code`; if the same `authorization_code` appears on ≥3 tenants, flag for review (card testing / serial trialist).
- Cap trial resources: 25 employees, 1 payroll run, no bank-file export. **Caps discourage abuse more than they discourage honest buyers** because honest buyers of a 50-person company self-select to a paid plan anyway.
- Post-trial: `SUSPENDED` = `ALTER DATABASE ... ALLOW_CONNECTIONS false` + a "reactivate" banner, **never** a deleted DB. Deleting on day 15 destroys the strongest conversion lever you have (their data) and is the #1 self-inflicted churn cause in this model. Hard-delete after 90 days with 3 warning emails, and expose an export-before-delete.

**Ordering rule (restate, because it is the whole design):** `form → Turnstile → email sent → email verified → trial entitlement check → payment_pending → provisioning`. A bot that never verifies email never causes a `CREATE DATABASE`. At 1000 junk signups/day that is 1000 emails/day of ESP cost (~$1) and zero DBs.

**Fraud checks that are NOT worth it at this stage:** IP-intelligence vendors, device fingerprinting SDKs, phone-number lookups (cost per call, poor NG coverage), ML scoring. Add them only if you observe actual card-testing chargebacks.

### Gaps
- No reliable Nigerian-specific data on disposable-email prevalence or trial-abuse rates in payroll SaaS; the thresholds above are judgement calls.
- No source quantifying Turnstile's bot-block rate vs reCAPTCHA; I found vendor pages only, no independent benchmark.
- Whether Paystack exposes a stable card fingerprint field across all channels (card vs transfer vs USSD) needs verification against their API reference — the `authorization` object is documented for card charges, less clear for transfers.
- NDPA implications of storing phone numbers / device data for fraud checks (lawful basis, retention) not researched here.

---

## 7. The marketing homepage and pricing page for Nigerian B2B HR/payroll

### Takeaway
Nigerian payroll buyers convert on **compliance specifics and trust**, not on generic "all-in-one HR" copy: name PAYE, pension (PENCOM), NHF, NSITF, ITF, TIN/FIRS e-invoicing, and show a real payslip. Offer **self-serve trial as the primary CTA** and "book a demo" as the secondary for ≥100 employees, with WhatsApp as a first-class channel. Benchmarks: visitor→trial 4–10% typical / 12–18% best-in-class; trial→paid median ~17–19%, top quartile 35–45%.

### Cited Findings
- Visitor→self-serve trial: typical **4%–10%**, best-in-class **12%–18%**; visitor→demo request: typical **1.5%–4%**, best **5%–7%** ([PocketSquare pricing-page benchmarks 2026](https://pocketsquare.io/blog/how-to-optimize-a-pricing-page)).
- By traffic source (paid), conversion by ask: freemium 15.9%, trial-no-card 7.1%, trial-with-card ~2.5% ([First Page Sage data via Octoagency 2026](https://octoagency.io/blog/b2b-saas-website-conversion-rate-statistics), [Unoptimised summary](https://unoptimised.com/blog/b2b-saas-paid-landing-page-conversion-rate)).
- Trial→paid: median **~18.5%**, top performers **35–45%** ([Flint: 29 free-trial conversion statistics](https://www.flint.com/articles/b2b-saas-free-trial-conversion-rate-statistics)); a separate 2026 survey of 200 products reports median **8%**, rising to **~30% when a card is required** ([1Capture](https://www.1capture.io/blog/free-trial-conversion-benchmarks-2025)). **These conflict** — the difference is sample and definition (opt-in trial vs card-required vs freemium); cite the range, not one number.
- Pricing page visitors → trial signups: **5.8%** median for $1M–$10M ARR SaaS ([SEO Autopilot benchmark summary](https://the-seo-autopilot.com/en/stats/saas-pricing-page-conversion-benchmarks)).
- Demo-request pages convert 1.5–4% typical with "qualification copy; social proof" as the lever ([CompetitorScan landing-page benchmarks](https://blog.competitorscan.io/landing-page-conversion-benchmarks-saas-funnel)); retargeted visitors convert demo requests at 8.1% vs 2.4% cold ([same](https://blog.competitorscan.io/landing-page-conversion-benchmarks-saas-funnel)).
- Trial-vs-demo framing: median trial→paid ~19% product-led vs ~12% sales-assisted ([ProGeek 2026](https://progeektech.com/post/should-my-saas-offer-a-free-trial-or-a-demo-2026)); freemium can beat trial because a trial "costs the customer time and effort" ([YouTube: hidden costs of free trials](https://www.youtube.com/watch?v=1wElP5N6QgY)) — opinion, treat as such.

### Inferences
**Proposed design (inference) — homepage skeleton, in order, with the job each section does:**

1. **Hero** — outcome headline, not category: *"Run payroll for 50 staff in Lagos in 11 minutes. PAYE, pension, NHF and payslips, done."* Sub: "Built for Nigerian companies. NDPR-compliant. Your data in its own database." CTA: `Start free 14-day trial →` (primary, no card) + `Book a 20-min demo` (secondary). Right side: **a real, unedited product screenshot** (payroll run screen with a progress state), not an illustration.
2. **Trust strip** — "Trusted by N companies processing ₦X billion in payroll" + 5–6 logos (or, pre-logo, "CAC-registered • NDPC-registered • data hosted in Nigeria/Lagos").
3. **The Nigerian compliance table** — the section that actually sells: PAYE (6 bands, Consolidated Relief Allowance), Pension 8%/10%, NHF 2.5%, NSITF 1%, ITF 1%, NHIA, leave allowance, 13th month, terminal benefits, FIRS TIN validation, e-Invoice/e-receipt. Each row: "Paroll computes it, files it, and gives you the schedule." This is the differentiator vs. global tools.
4. **How it works in 3 steps** — import staff (Excel/CSV or Google Sheets) → review the pre-run variance check ("12 staff changed, 3 new, ₦2.4m delta") → approve & pay (Paystack/Flutterwave/bank file). Screenshots per step.
5. **Proof of correctness** — sample payslip PDF preview + a "reconcile to the kobo" note. Payroll buyers fear *wrong money* more than they fear downtime.
6. **Security & compliance block** — dedicated database per customer, encryption at rest, audit log, role-based access, daily backups with restore test, NDPR/NDPA 2023 alignment, 99.9% uptime target, status page link, sub-processor list, DPA download. Put the **sub-processor + DPA** links here; enterprise buyers click them.
7. **Pricing** (see below).
8. **Testimonials with specifics** — "cut month-end from 3 days to 4 hours", company size + sector + city. Vague praise underperforms.
9. **FAQ** — data ownership ("can I export everything?"), migration from Excel/Sage/QuickBooks, what happens after trial, payment methods (card, transfer, USSD), multi-entity/multi-currency, who owns the data if we leave.
10. **Final CTA + WhatsApp float** — `wa.me/234...` with a pre-filled message. In Nigerian B2B, WhatsApp is the real sales channel; a form-only funnel loses deals.
11. **Footer** — CAC RC number, registered address, NDPC registration number, privacy/terms/DPA, security.txt.

**Pricing page patterns that fit NGN payroll:**
- **Per-employee-per-month, NGN, monthly + annual (2 months free)**, 3 tiers max + "Enterprise/Custom". Nigerian buyers compare to the cost of one payroll clerk (~₦150–250k/month); anchor against that, not against Zoho.
- Show the **price for a 25-person company** under each tier ("₦12,500/month for 25 staff") — abstract per-seat math kills conversion.
- **No "Contact us" as the only option on the middle tier** — that's the tier you want self-serve.
- Payment methods: **card, bank transfer, USSD** via Paystack; show the badges. Many SMEs pay by transfer, and a "pay by transfer" flow needs a *pending* state in your state machine (`payment_pending` with a 24–72h expiry, provision on webhook `charge.success` only).
- Add a **free tier calculator**: "PAYE calculator" / "severance calculator" as SEO lead magnets, each with `Start trial` inline.
- Annual prepay: offer it; it's your cash-flow engine in a market where card failure rates are high (inference: retry dunning at day 3/5/7, then `SUSPENDED`).

**SEO plan for "payroll software Nigeria" (inference, no ranking data fetched):**
- Money pages: `/payroll-software-nigeria`, `/hr-software-nigeria`, `/paye-calculator`, `/payslip-template-nigeria`, `/pension-calculator-nigeria`, `/staff-loan-calculator`, `/payroll-software-lagos`, `/payroll-software-abuja`, `/accounting-software-nigeria`, `/inventory-software-nigeria`.
- Programmatic long-tail: `payroll software for {industry} in {city}` (schools, hospitals, restaurants, logistics, NGOs) — 40–80 pages, each with real sector content, not spun text.
- Free tools beat blog posts for links in this niche: PAYE calculator with 2026 bands, terminal-benefit calculator, NHF calculator. Each is a page that ranks and converts.
- Technical: server-rendered marketing pages (Django templates or a static export) with `hreflang=en-NG`, Organization + SoftwareApplication + FAQPage schema, `<1.5s` LCP, OG images per page. Keep marketing off the tenant app domain so a tenant outage doesn't take SEO down.
- Don't gate the pricing page; don't autoplay video; don't use stock photos of white people in offices (Nigerian buyers notice instantly — inference).

**The self-serve vs demo decision:** primary CTA = trial, but gate *demo* behind company size ("20+ employees? book a walkthrough") because payroll migration for 200+ staff always needs a human, and a self-serve signup that dies in onboarding is worse than a booked call. Track `trial → first payroll run` as the real activation metric, not `trial → login`.

### Gaps
- No Nigerian-specific SaaS conversion benchmarks found (all figures above are global/US samples); treat ranges as directional.
- No keyword-volume data for "payroll software Nigeria" (would need Ahrefs/Semrush/GKP); the SEO page list is pattern-based, not volume-validated.
- No source on NDPC registration requirements/thresholds to substantiate the "NDPC-registered" trust claim — **do not print a registration number you don't have**; either register or say "NDPA 2023-aligned".
- I found no reliable data on Paystack vs Flutterwave conversion/failure rates for Nigerian SaaS subscriptions; the "retry dunning" advice is inference.

---

## 8. Build vs buy for the control plane (Django admin vs separate service; Terraform vs plain SQL; Ansible)

### Takeaway
**Build the control plane inside the existing Django project** as a `control` app with a `Tenant` model, Django admin actions, and 3 Celery queues. **Do not** adopt Terraform, Kubernetes, or a separate provisioning microservice at this scale — you'd be managing state files and network boundaries for what is 200 lines of SQL. Buy only: the ESP, the payment provider, Turnstile, and (optionally) `django-isolated-tenants` for fleet migrations.

### Cited Findings
- Django's `migrate` is per-database by design, so fleet migration is a loop you must own ([Zyneto](https://zyneto.com/blog/database-per-tenant-vs-shared-schema)); `django-isolated-tenants` packages "database-per-tenant routing and fleet migrations" ([PyPI](https://pypi.org/project/django-isolated-tenants/)) — a legitimate buy.
- `django-tenants` (the popular alternative) is schema-per-tenant, a different isolation model; the tradeoffs are documented as "schema-per-tenant vs row-level isolation" with routing and data-safety consequences ([DjangoZen comparison](https://djangozen.com/tutorials/multi-tenant-django-schema-per-tenant-vs-row-level-isolation-routing-and-data-safety)) — choosing silo/DB-per-tenant means you are *not* buying `django-tenants`.
- DB-per-tenant is described as "the strongest isolation and the operational ceiling most teams don't need until an enterprise contract specifically [requires it]" ([taikha.dev](https://www.taikha.dev/blog/saas-architecture-with-django)) — i.e. it is a sales enabler with an ops tax; the tax should be paid in tooling, not headcount.
- Supabase's public incidents show that even a specialised team's provisioning pipeline wedges and requires manual intervention ([status](https://status.supabase.com/incidents/01KWFC7QTE5FHKBS1DD0ZFD2CS), [discussion](https://github.com/orgs/supabase/discussions/30633)) — so the manual-repair surface (admin) is not optional tooling, it is part of the product's availability.

### Inferences
**Proposed design (inference) — decision table.**

| Concern | Build | Buy | Why |
|---|---|---|---|
| Tenant registry, state machine | ✅ Django `control` app | — | 10 models, needs to join to billing/users |
| Provisioning execution | ✅ Celery tasks + psql DDL | — | 200 lines, no scheduler needed |
| Operator UI | ✅ Django admin + actions | — | free, already deployed, auth included |
| Fleet migrations | ⚠️ own loop | ✅ `django-isolated-tenants` if it fits | saves ~300 lines of edge cases |
| Secrets | ✅ Fernet column + Docker secret key | ❌ Vault | Vault = +1 failure domain, +500MB |
| IaC | ❌ Terraform | ✅ plain SQL in a Python module | Terraform state for identical DBs is pure overhead; `psql` is idempotent and diffable |
| VPS bootstrap | — | ✅ Ansible (one playbook) or a 40-line `bootstrap.sh` | only run at rebuild time |
| Reverse proxy/TLS | — | ✅ Caddy | on-demand TLS + wildcard, zero config |
| Connection pooling | — | ✅ PgBouncer | mandatory (see §3.3) |
| Object storage | — | ✅ MinIO container (or R2 later) | S3 API, per-bucket isolation |
| Payments | — | ✅ Paystack | NGN, transfers/USSD, subscriptions |
| Email | — | ✅ Resend or Postmark | deliverability + webhooks |
| Bot defence | — | ✅ Turnstile | free, invisible |
| Error tracking | — | ✅ Sentry (self-hosted or SaaS) | you need `failed_step` context |
| Uptime/status | — | ✅ Better Stack / Uptime Kuma | trust signal on the homepage too |

**Why not a separate provisioning service:** a second deployable means a second auth model, a second DB connection story, and an API contract to version — for a workload of ~10 signups/day. The separation only pays when provisioning needs different scaling or a different language (it doesn't) or when you have multiple products sharing it (you don't yet). Revisit at ~50 signups/day or when a second product appears.

**Why not Terraform:** Terraform shines when resources are heterogeneous, cloud-API-bound, and expensive to recreate (VPCs, load balancers, IAM). Here every resource is one of three identical SQL statements. You'd spend more time on state locking and drift than on the feature. What you actually want from IaC — *reproducibility* and *review* — you get from (a) the SQL living in git, (b) a `tenant_template` built by the same deploy pipeline, (c) an idempotent `ensure_*` function per resource.

**Control-plane code layout (concrete):**

```
paroll/
  control/                     # NOT in any tenant DB
    models.py                  # Tenant, ProvisioningEvent, Plan, Subscription, TrialClaim
    state.py                   # ALLOWED transitions + transition()
    provisioning/
      steps.py                 # CreateRole, CreateDatabase, GrantPrivileges, VerifySchema,
                               # SeedTenant, CreateAdmin, IssueFirstLogin, NotifyOps
      locks.py                 # advisory_lock / try_lock helpers
      templates.py             # build_tenant_template(), rotate_template()
    tasks.py                   # provision_tenant, migrate_one, reconcile_stuck, purge_failed
    admin.py                   # TenantAdmin + actions + timeline inline + fleet dashboard
    views/
      signup.py                # form -> Turnstile -> email verify
      status.py                # HTMX status endpoint (polled)
      webhooks.py              # paystack_webhook (HMAC verify, idempotent)
      tls.py                   # /internal/tls/ask for Caddy
  tenant/
    db.py                      # alias_for(), TenantRouter, LRU alias eviction
    storage.py                 # per-tenant Storage
    middleware.py              # subdomain -> Tenant -> g.tenant_alias
```
**Rules that keep this maintainable:**
1. `control` models may never be imported by tenant-app models (enforce with an import-linter contract in CI: `control` may import `tenant`, never the reverse).
2. Only `control.state.transition()` writes `Tenant.state` — grep-test in CI that nothing else assigns it.
3. Every provisioning step is a class with `name`, `done(t)`, `run(t)`, `compensate(t)` — so the reconciler, the retry path and the admin "retry from step" all use the same code.
4. Every admin action is a method on the model + `@admin.action`, never raw SQL in a shell; all write a `ProvisioningEvent`.
5. Feature-flag the whole flow (`SELF_SERVE_SIGNUP=1`) so you can turn off public signup in one env change during an incident — the single most useful operational switch you will build.

**Deployment shape (final):**

```yaml
services: db, pgbouncer, redis, web(gunicorn), daphne, celery-worker(default), celery-beat,
          worker-provision, worker-migrate(profile: ops), caddy, minio, minio-init
volumes: pgdata, redisdata, caddydata, miniodata, media
```
~11 containers, ~4–6GB RAM with 8GB recommended for headroom. Backups: `pg_dump -Fc` of the **control DB** every 6h (small, critical) + per-tenant `pg_dump` staggered across the night (4 tenants/minute → 500 tenants in ~2h) to a separate disk/object store, plus WAL archiving if you want PITR (`wal-g` or `pgBackRest` to R2/S3 — worth it before your first enterprise customer, since payroll disputes are date-specific).

**What to build first (order of work, inference):**
1. `control` models + state machine + admin (no automation yet, manual provisioning button).
2. `tenant_template` build in the deploy pipeline.
3. Subdomain routing + wildcard DNS/TLS (so `acme.paroll.ng` works before any signup flow exists).
4. Marketing page + Turnstile + email verification.
5. Paystack plans + webhook + trial entitlement.
6. `provision_tenant` Celery task + status page.
7. Reconciler + repair actions + Sentry alerts.
8. Dunning/suspension.

### Gaps
- No source comparing Django-admin-based control planes to dedicated provisioning services at this scale; the tradeoff analysis is mine.
- Cost figures for MinIO/Sentry self-hosted RAM on a VPS were not sourced; size them empirically.
- WAL archiving/PITR tooling choice (`pgBackRest` vs `wal-g` vs `Barman`) not researched here — flag for a follow-up.
- NDPA 2023 obligations for backups and cross-border transfer (does a Lagos-hosted VPS with S3 backups in EU satisfy it?) need legal input; **no source found** and this is a compliance blocker for enterprise payroll deals.

---

## Cross-cutting numbers worth carrying into the report

| Claim | Value | Source |
|---|---|---|
| Supabase project provision | ~60–90s typical, up to 2 min, can wedge for hours | [Doable](https://docs.doable.me/user-guide/supabase), [status](https://status.supabase.com/incidents/01KWFC7QTE5FHKBS1DD0ZFD2CS) |
| Supabase branch provision | ~20s median (was ~90s) | [Supabase](https://supabase.com/features/branching) |
| Neon branch provision | ~1s regardless of size | [Neon](https://neon.com/docs/get-started/workflow-primer) |
| LE certs / registered domain / 7d | 50 | [LE](https://letsencrypt.org/docs/rate-limits/) |
| LE certs / identical identifier set / 7d | 5 | [LE](https://letsencrypt.org/docs/rate-limits/) |
| LE new orders / account / 3h | 300 | [LE](https://letsencrypt.org/docs/rate-limits/) |
| Cloudflare for SaaS hostnames | 100 included, then $0.10/mo, 50k cap, wildcard=Enterprise | [CF](https://developers.cloudflare.com/cloudflare-for-platforms/cloudflare-for-saas/plans) |
| Caddy on-demand TLS delay | "a few seconds" first handshake only; 10 attempts/account/10s | [Caddy](https://caddyserver.com/docs/automatic-https) |
| Visitor → self-serve trial | 4–10% typical, 12–18% best | [PocketSquare](https://pocketsquare.io/blog/how-to-optimize-a-pricing-page) |
| Visitor → demo request | 1.5–4% typical, 5–7% best | [PocketSquare](https://pocketsquare.io/blog/how-to-optimize-a-pricing-page), [CompetitorScan](https://blog.competitorscan.io/landing-page-conversion-benchmarks-saas-funnel) |
| Trial → paid (no card) | ~8–19% median (sources conflict) | [1Capture](https://www.1capture.io/blog/free-trial-conversion-benchmarks-2025), [Flint](https://www.flint.com/articles/b2b-saas-free-trial-conversion-rate-statistics) |
| Trial → paid (card required) | ~30–50% | [1Capture](https://www.1capture.io/blog/free-trial-conversion-benchmarks-2025), [Octoagency/FirstPageSage](https://octoagency.io/blog/b2b-saas-website-conversion-rate-statistics) |
| Gmail/Yahoo bulk-sender auth enforcement | Feb 2024 (Outlook May 2025) | [devya.dev](https://devya.dev/blogs/transactional-email-spf-dkim-dmarc-react-email-resend-nextjs-field-notes) |
| Paroll target signup→ready | 30–45s p50, ≤3min p95 **(design target, not measured)** | inference |
