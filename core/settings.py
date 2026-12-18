import os
import sys
from datetime import timedelta
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def env_bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in {"1", "true", "yes", "on"}


DEBUG = env_bool("DEBUG", False)

SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "django-insecure-local-development-only"
    else:
        raise ImproperlyConfigured("SECRET_KEY must be set when DEBUG is false.")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "tailwind",
    # "adminlte3_theme",
    "jazzmin",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    "crispy_forms",
    "crispy_tailwind",
    "api",
    "rest_framework",
    "drf_spectacular",
    "users",
    "users.email_backend",
    "payroll",
    "theme",
    "django_browser_reload",
    "widget_tweaks",
    "mathfilters",
    "django.contrib.humanize",
    "monthyear",
    "import_export",
    "social_django",
    "accounting",
    "company",
    "control",
    "standup",
    "marketing",
    "compliance",
    # Channels for real-time notifications
    "channels",
    "channels_redis",
    # Celery Beat for scheduled tasks
    "django_celery_beat",
]

SITE_ID = 1

INTERNAL_IPS = [
    "127.0.0.1",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "core.middleware.DevNoCacheMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "control.middleware.TenantHostMiddleware",
    "company.middleware.ActiveCompanyMiddleware",
    "accounting.middleware.AuditTrailMiddleware",
    "accounting.middleware.SystemUserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "social_django.middleware.SocialAuthExceptionMiddleware",
]

ROOT_URLCONF = "core.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
                "company.context_processors.tenant_context",
                "core.context_processors.branding",
                "core.context_processors.user_roles",
            ],
        },
    },
]

WSGI_APPLICATION = "core.wsgi.application"

# ASGI application for WebSocket support
ASGI_APPLICATION = "core.asgi.application"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql_psycopg2",
        "NAME": os.environ.get("DB_NAME", "payroll"),
        "USER": os.environ.get(
            "DB_USER",
        ),
        "PASSWORD": os.environ.get(
            "DB_PASSWORD",
        ),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    },
    # The per-tenant alias is not declared here on purpose. control.db adds it
    # at runtime, pointed at the client's database, only while a tenant is
    # bound. An alias that does not exist cannot be queried by accident.
}

# Business tables route to the tenant alias while a tenant is bound. With
# TENANCY_MODE=shared (the default) the router has no opinion and the
# application behaves exactly as before.
DATABASE_ROUTERS = ["control.routers.TenantRouter"]

DISABLE_REDIS_CACHE = env_bool("DISABLE_REDIS_CACHE", False)

if DISABLE_REDIS_CACHE:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "KEY_FUNCTION": "control.cache.tenant_key_function",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": os.environ.get("REDIS_LOCATION", "redis://127.0.0.1:6379/1"),
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
            },
            "KEY_PREFIX": "payroll",
            "KEY_FUNCTION": "control.cache.tenant_key_function",
            "TIMEOUT": 300,  # 5 minutes default
        }
    }

AUTHENTICATION_BACKENDS = (
    "django.contrib.auth.backends.ModelBackend",
    "social_core.backends.google.GoogleOAuth2",
    "social_core.backends.github.GithubOAuth2",
    "social_core.backends.twitter.TwitterOAuth",
    "social_core.backends.facebook.FacebookOAuth2",
)

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
]

MEDIA_URL = "/media/"

SITE_TITLE = os.getenv("SITE_TITLE", "PAYROLL")
APP_NAME = os.getenv("APP_NAME", "PayNest")
APP_TAGLINE = os.getenv("APP_TAGLINE", "Employee Management System")
APP_LOGO_URL = os.getenv("APP_LOGO_URL", f"{MEDIA_URL}branding/paynest-logo.svg")
APP_LOGO_PATH = os.getenv("APP_LOGO_PATH", "images/logo.png")

CACHE_TTL = 60 * 15

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": (
                "%(asctime)s [%(process)d] [%(levelname)s] "
                + "pathname=%(pathname)s lineno=%(lineno)s "
                + "funcname=%(funcName)s %(message)s"
            ),
            "datefmt": "%Y-%m-%d %H:%M:%S",
        },
        "simple": {"format": "%(levelname)s %(message)s"},
    },
    "handlers": {
        "null": {
            "level": "DEBUG",
            "class": "logging.NullHandler",
        },
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        "testlogger": {
            "handlers": ["console"],
            "level": "INFO",
        }
    },
}

DEBUG_PROPAGATE_EXCEPTIONS = env_bool("DEBUG_PROPAGATE_EXCEPTIONS", False)

LANGUAGE_CODE = "en-ng"

TIME_ZONE = "Africa/Lagos"

USE_THOUSAND_SEPARATOR = True

USE_L10N = True

USE_I18N = True

USE_TZ = True

TAILWIND_APP_NAME = "theme"

CRISPY_ALLOWED_TEMPLATE_PACKS = ["tailwind"]

CRISPY_TEMPLATE_PACK = "tailwind"

STATIC_URL = "/static/"
MEDIA_URL = "/media/"

MEDIA_ROOT = os.path.join(BASE_DIR, "media")

STATICFILES_DIRS = [os.path.join(BASE_DIR, "static")]

STATIC_ROOT = os.path.join(BASE_DIR, "staticfiles")

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        # CompressedStaticFilesStorage (not Manifest) so a missing .map
        # reference in vendored CSS never breaks collectstatic deploys.
        "BACKEND": "whitenoise.storage.CompressedStaticFilesStorage",
    },
}


SOCIAL_AUTH_JSONFIELD_ENABLED = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_REDIRECT_URL = "payroll:index"

LOGIN_URL = "users:login"

LOGOUT_URL = "users:logout"

# Failed social sign-ins land on the login page with the reason as a message.
SOCIAL_AUTH_LOGIN_ERROR_URL = "users:login"

SOCIAL_AUTH_LOGIN_REDIRECT_URL = "payroll:index"

SOCIAL_AUTH_RAISE_EXCEPTIONS = False

SOCIAL_AUTH_URL_NAMESPACE = "social"

# Behind the Nginx TLS proxy, build https:// callback URLs for providers.
SOCIAL_AUTH_REDIRECT_IS_HTTPS = env_bool("SOCIAL_AUTH_REDIRECT_IS_HTTPS", not DEBUG)

SOCIAL_AUTH_GITHUB_KEY = os.environ.get("client_id")

SOCIAL_AUTH_GITHUB_SECRET = os.environ.get("client_secret")

# Google SSO. Authorised redirect URI in Google Cloud Console:
#   https://<your-domain>/oauth/complete/google-oauth2/
SOCIAL_AUTH_GOOGLE_OAUTH2_KEY = os.environ.get("GOOGLE_OAUTH2_CLIENT_ID", "")

SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET = os.environ.get("GOOGLE_OAUTH2_CLIENT_SECRET", "")

# Optional comma-separated list (e.g. "acme.com,acme.ng"); empty allows any domain.
SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_DOMAINS = [
    domain.strip()
    for domain in os.environ.get("GOOGLE_OAUTH2_ALLOWED_DOMAINS", "").split(",")
    if domain.strip()
]

# Link accounts by Google's stable subject ID, not the (changeable) email.
SOCIAL_AUTH_GOOGLE_OAUTH2_USE_UNIQUE_USER_ID = True

SOCIAL_AUTH_GOOGLE_OAUTH2_AUTH_EXTRA_ARGUMENTS = {"prompt": "select_account"}

GOOGLE_SSO_ENABLED = bool(
    SOCIAL_AUTH_GOOGLE_OAUTH2_KEY and SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET
)

# Social sign-in only authenticates existing Users; it never creates one.
# See users/social_pipeline.py.
SOCIAL_AUTH_PIPELINE = (
    "social_core.pipeline.social_auth.social_details",
    "social_core.pipeline.social_auth.social_uid",
    "social_core.pipeline.social_auth.auth_allowed",
    "social_core.pipeline.social_auth.social_user",
    "users.social_pipeline.require_verified_email",
    "users.social_pipeline.associate_existing_user",
    "social_core.pipeline.social_auth.associate_user",
    "social_core.pipeline.social_auth.load_extra_data",
    "users.social_pipeline.assign_login_company",
)

SOCIAL_AUTH_ADMIN_USER_SEARCH_FIELDS = ["username", "first_name", "email"]

X_FRAME_OPTIONS = os.getenv("X_FRAME_OPTIONS", "DENY")

EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "users.email_backend.EmailBackend")

EMAIL_HOST = os.environ.get("EMAIL_HOST")

EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER")

EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD")

EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))

EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() == "true"

DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL")

EMAIL_FILE_PATH = os.getenv("EMAIL_FILE_PATH", os.path.join(BASE_DIR, "test-emails"))

if not os.path.exists(EMAIL_FILE_PATH):
    os.makedirs(EMAIL_FILE_PATH)

MULTI_COMPANY_MEMBERSHIP_ENABLED = (
    os.getenv("MULTI_COMPANY_MEMBERSHIP_ENABLED", "False").lower() == "true"
)

SAAS_ENFORCE_ACTIVE_COMPANY = env_bool("SAAS_ENFORCE_ACTIVE_COMPANY", True)
ALLOW_DEFAULT_COMPANY_FALLBACK = env_bool("ALLOW_DEFAULT_COMPANY_FALLBACK", False)
# Fail-closed read scoping: when enabled, CompanyOwnedModel queries without a
# company context raise CompanyContextRequired instead of returning unscoped
# results. Flip together with ALLOW_DEFAULT_COMPANY_FALLBACK off once the
# tenant-scoping adoption is complete (see plans/TENANT_ISOLATION_ACCEPTANCE_MATRIX.md).
TENANT_SCOPING_ENFORCED = env_bool("TENANT_SCOPING_ENFORCED", False)

# ---------------------------------------------------------------------------
# Tenancy: database per client
# ---------------------------------------------------------------------------
# "shared" keeps the legacy shared-schema behaviour (one database, Company FK).
# "isolated" binds each <slug>.<TENANT_BASE_DOMAIN> request to that client's
# own database. New signups always get a dedicated database; this flag decides
# whether requests are routed to it.
TENANCY_MODE = os.getenv("TENANCY_MODE", "isolated")

TENANT_BASE_DOMAIN = os.getenv("TENANT_BASE_DOMAIN", "localhost")
# External port used in workspace links. Empty means the scheme default
# (80/443). Set it when the app is reached through a non-standard port, e.g.
# 8000 with runserver or 8085 with the container stack.
TENANT_PUBLIC_PORT = os.getenv("TENANT_PUBLIC_PORT", "")
TENANCY_USE_HTTPS = env_bool("TENANCY_USE_HTTPS", not DEBUG)
TENANCY_DEV_HEADER = env_bool("TENANCY_DEV_HEADER", False)
TENANCY_ALLOW_UNREADY_HOSTS = env_bool("TENANCY_ALLOW_UNREADY_HOSTS", False)
TENANCY_PROVISION_SYNC = env_bool("TENANCY_PROVISION_SYNC", False)
# After existing companies have moved off the shared schema, enable this so a
# business query with no tenant raises instead of reading the platform DB.
TENANCY_FAIL_CLOSED = env_bool("TENANCY_FAIL_CLOSED", False)
TENANCY_SEND_WELCOME_EMAIL = env_bool("TENANCY_SEND_WELCOME_EMAIL", True)
TENANCY_VERIFY_ROLE_ISOLATION = env_bool("TENANCY_VERIFY_ROLE_ISOLATION", False)
TENANT_SEED_CHART_OF_ACCOUNTS = env_bool("TENANT_SEED_CHART_OF_ACCOUNTS", True)

TENANT_RESERVED_SLUGS = [
    slug.strip()
    for slug in os.getenv(
        "TENANT_RESERVED_SLUGS",
        "www,app,api,admin,static,media,docs,status,support,help,mail,smtp,start,signup,login",
    ).split(",")
    if slug.strip()
]

# Provisioning credentials. The role needs CREATEDB and CREATEROLE; keep it
# out of the application's runtime path.
TENANT_DB_HOST = os.getenv("TENANT_DB_HOST", os.getenv("DB_HOST", "127.0.0.1"))
TENANT_DB_PORT = int(os.getenv("TENANT_DB_PORT", os.getenv("DB_PORT", "5432")))
TENANT_ADMIN_DB_HOST = os.getenv("TENANT_ADMIN_DB_HOST", TENANT_DB_HOST)
TENANT_ADMIN_DB_PORT = int(os.getenv("TENANT_ADMIN_DB_PORT", TENANT_DB_PORT))
TENANT_ADMIN_DB_USER = os.getenv("TENANT_ADMIN_DB_USER", "")
TENANT_ADMIN_DB_PASSWORD = os.getenv("TENANT_ADMIN_DB_PASSWORD", "")
TENANT_ADMIN_DB_NAME = os.getenv("TENANT_ADMIN_DB_NAME", "postgres")

TENANT_TEMPLATE_NAME = os.getenv("TENANT_TEMPLATE_NAME", "tenant_template")
TENANT_TEMPLATE_OWNER = os.getenv("TENANT_TEMPLATE_OWNER", "paroll_template_owner")
TENANT_TEMPLATE_OWNER_PASSWORD = os.getenv("TENANT_TEMPLATE_OWNER_PASSWORD", "")
TENANT_CLONE_STRATEGY = os.getenv("TENANT_CLONE_STRATEGY", "")
TENANT_DB_ENGINE = os.getenv("TENANT_DB_ENGINE", "django.db.backends.postgresql")

# Which apps carry tenant *business* data. ``control`` must never be in this
# set, and identity (``users``, ``company``) stays on the platform database.
TENANT_DB_APPS = [
    app.strip()
    for app in os.getenv(
        "TENANT_DB_APPS",
        "payroll,accounting,compliance,standup",
    ).split(",")
    if app.strip()
]

# Stored encrypted with Fernet; see control.crypto.
TENANT_SECRET_KEY = os.getenv("TENANT_SECRET_KEY", "")

# Billing. Without a secret key the checkout is skipped and workspaces run on
# their trial, which is exactly what local development needs.
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "")
PAYSTACK_PUBLIC_KEY = os.getenv("PAYSTACK_PUBLIC_KEY", "")
PAYSTACK_WEBHOOK_TOLERANCE_SECONDS = int(
    os.getenv("PAYSTACK_WEBHOOK_TOLERANCE_SECONDS", "300")
)

# ---------------------------------------------------------------------------
# Per-tenant backups
# ---------------------------------------------------------------------------
TENANT_BACKUP_DIR = os.getenv(
    "TENANT_BACKUP_DIR", os.path.join(BASE_DIR, "backups", "tenants")
)
TENANT_BACKUP_ENABLED = env_bool("TENANT_BACKUP_ENABLED", True)
TENANT_BACKUP_KEEP_DAYS = int(os.getenv("TENANT_BACKUP_KEEP_DAYS", "14"))
TENANT_BACKUP_TIMEOUT_SECONDS = int(os.getenv("TENANT_BACKUP_TIMEOUT_SECONDS", "1800"))
TENANT_RESTORE_TIMEOUT_SECONDS = int(os.getenv("TENANT_RESTORE_TIMEOUT_SECONDS", "1800"))
# Falls back to a key derived from SECRET_KEY; set this before the first
# production backup so SECRET_KEY rotation does not orphan old archives.
BACKUP_ENCRYPTION_KEY = os.getenv("BACKUP_ENCRYPTION_KEY", "")

REGISTRATION_OTP_TIMEOUT_SECONDS = int(
    os.getenv("REGISTRATION_OTP_TIMEOUT_SECONDS", "600")
)
REGISTRATION_RESEND_COOLDOWN_SECONDS = int(
    os.getenv("REGISTRATION_RESEND_COOLDOWN_SECONDS", "60")
)
REGISTRATION_RESEND_MAX_PER_HOUR = int(
    os.getenv("REGISTRATION_RESEND_MAX_PER_HOUR", "5")
)
OTP_MAX_ATTEMPTS = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
OTP_ATTEMPT_WINDOW_SECONDS = int(os.getenv("OTP_ATTEMPT_WINDOW_SECONDS", "600"))
OTP_LOCKOUT_SECONDS = int(os.getenv("OTP_LOCKOUT_SECONDS", "900"))

# Login brute-force protection
LOGIN_MAX_ATTEMPTS = int(os.getenv("LOGIN_MAX_ATTEMPTS", "5"))
LOGIN_ATTEMPT_WINDOW_SECONDS = int(os.getenv("LOGIN_ATTEMPT_WINDOW_SECONDS", "900"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "1800"))
MFA_STEP_UP_TIMEOUT = int(os.getenv("MFA_STEP_UP_TIMEOUT", "900"))
APPROVAL_ESCALATION_HOURS = int(os.getenv("APPROVAL_ESCALATION_HOURS", "48"))

# Accounting hardening
ACCOUNTING_SUPERUSER_ONLY_UNTIL_TENANT_SCOPED = env_bool(
    "ACCOUNTING_SUPERUSER_ONLY_UNTIL_TENANT_SCOPED",
    not DEBUG and "test" not in sys.argv,
)

SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", not DEBUG)
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", not DEBUG)
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not DEBUG and "test" not in sys.argv)
SECURE_HSTS_SECONDS = int(
    os.getenv("SECURE_HSTS_SECONDS", "0" if DEBUG else "31536000")
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool(
    "SECURE_HSTS_INCLUDE_SUBDOMAINS",
    not DEBUG,
)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", not DEBUG)
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if env_bool("USE_SECURE_PROXY_SSL_HEADER", False)
    else None
)
SECURE_REFERRER_POLICY = os.getenv("SECURE_REFERRER_POLICY", "same-origin")

# ============================================================================
# NOTIFICATION SYSTEM SETTINGS
# ============================================================================

# Notification retention and archiving
NOTIFICATION_RETENTION_DAYS = int(os.getenv("NOTIFICATION_RETENTION_DAYS", "90"))

NOTIFICATION_MAX_AGGREGATION_COUNT = int(
    os.getenv("NOTIFICATION_MAX_AGGREGATION_COUNT", "20")
)

NOTIFICATION_AGGREGATION_TIME_WINDOW = int(
    os.getenv("NOTIFICATION_AGGREGATION_TIME_WINDOW", "3600")
)

# Notification email settings
EMAIL_NOTIFICATION_FROM_EMAIL = os.getenv(
    "EMAIL_NOTIFICATION_FROM_EMAIL", DEFAULT_FROM_EMAIL
)

EMAIL_NOTIFICATION_REPLY_TO = os.getenv(
    "EMAIL_NOTIFICATION_REPLY_TO", DEFAULT_FROM_EMAIL
)

# ============================================================================
# CELERY CONFIGURATION
# ============================================================================

# Celery broker and backend (Redis)
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/2")

CELERY_RESULT_BACKEND = os.environ.get(
    "CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2"
)

# Celery timezone
CELERY_TIMEZONE = TIME_ZONE

CELERY_ENABLE_UTC = True

# Celery task settings
CELERY_TASK_SERIALIZER = "json"

CELERY_RESULT_SERIALIZER = "json"

CELERY_ACCEPT_CONTENT = ["json"]

CELERY_RESULT_EXPIRES = 3600  # 1 hour

# Celery task execution
CELERY_TASK_ACKS_LATE = True

CELERY_TASK_REJECT_ON_WORKER_LOST = True

CELERY_WORKER_PREFETCH_MULTIPLIER = 1

CELERY_WORKER_MAX_TASKS_PER_CHILD = 1000

# Celery retry settings
CELERY_TASK_DEFAULT_RETRY_DELAY = 60

CELERY_TASK_MAX_RETRIES = 3

CELERY_TASK_RETRY_BACKOFF = True

CELERY_TASK_RETRY_JITTER = True

# Celery task tracking
CELERY_TASK_TRACK_STARTED = True

CELERY_TASK_SEND_SENT_EVENT = True

# Publish resilience: routes publish via core.messaging.publish(), which
# already fails fast. These defaults make even direct apply_async() calls
# fail fast instead of stalling requests on broker reconnect loops.
# Worker-side reliability comes from task autoretry, not publish retries.
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_CONNECTION_TIMEOUT = int(os.getenv("CELERY_BROKER_CONNECTION_TIMEOUT", "5"))
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True

# Celery worker settings
CELERY_WORKER_CONCURRENCY = 4

# Celery task queues (priority-based)
CELERY_TASK_QUEUES = {
    "notifications_critical": {
        "exchange": "notifications",
        "routing_key": "notifications.critical",
        "delivery_mode": "persistent",
    },
    "notifications_high": {
        "exchange": "notifications",
        "routing_key": "notifications.high",
        "delivery_mode": "persistent",
    },
    "notifications_normal": {
        "exchange": "notifications",
        "routing_key": "notifications.normal",
        "delivery_mode": "persistent",
    },
    "notifications_low": {
        "exchange": "notifications",
        "routing_key": "notifications.low",
        "delivery_mode": "persistent",
    },
    "provisioning": {
        "exchange": "control",
        "routing_key": "control.provisioning",
        "delivery_mode": "persistent",
    },
    "billing": {
        "exchange": "control",
        "routing_key": "control.billing",
        "delivery_mode": "persistent",
    },
    "maintenance": {
        "exchange": "control",
        "routing_key": "control.maintenance",
        "delivery_mode": "persistent",
    },
}

# Celery task routing
CELERY_TASK_ROUTES = {
    "control.provision_tenant": {
        "queue": "provisioning",
        "routing_key": "control.provisioning",
    },
    "control.deprovision_tenant": {
        "queue": "provisioning",
        "routing_key": "control.provisioning",
    },
    "control.reconcile_tenants": {
        "queue": "provisioning",
        "routing_key": "control.provisioning",
    },
    "control.charge_due_subscriptions": {
        "queue": "billing",
        "routing_key": "control.billing",
    },
    "control.backup_tenants": {
        "queue": "maintenance",
        "routing_key": "control.maintenance",
    },
    "control.restore_drill": {
        "queue": "maintenance",
        "routing_key": "control.maintenance",
    },
    "payroll.deliver_notification": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_in_app_notification": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_email_notification": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_payslips_for_payroll_run": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_single_payslip": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_leave_allowance_slip": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "users.send_custom_mail": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_push_notification": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.send_sms_notification": {
        "queue": "notifications_normal",
        "routing_key": "notifications.normal",
    },
    "payroll.archive_old_notifications": {
        "queue": "notifications_low",
        "routing_key": "notifications.low",
    },
    "payroll.send_daily_digest": {
        "queue": "notifications_low",
        "routing_key": "notifications.low",
    },
    "payroll.send_weekly_digest": {
        "queue": "notifications_low",
        "routing_key": "notifications.low",
    },
}

# Celery task rate limiting
CELERY_TASK_ANNOTATIONS = {
    "payroll.deliver_notification": {
        "rate_limit": "100/m",
    },
    "payroll.send_email_notification": {
        "rate_limit": "50/m",
    },
    "users.send_custom_mail": {
        "rate_limit": "50/m",
    },
    "payroll.send_sms_notification": {
        "rate_limit": "20/m",
    },
    "payroll.send_push_notification": {
        "rate_limit": "200/m",
    },
}

# Celery Beat schedule (scheduled tasks)
CELERY_BEAT_SCHEDULE = {
    "archive-old-notifications": {
        "task": "payroll.archive_old_notifications",
        "schedule": crontab(hour=2, minute=0),
    },
    "send-daily-digests": {
        "task": "payroll.send_daily_digest",
        "schedule": crontab(hour=8, minute=0),
    },
    "send-weekly-digests": {
        "task": "payroll.send_weekly_digest",
        "schedule": crontab(hour=8, minute=0, day_of_week=1),
    },
    "check-approval-escalations": {
        "task": "payroll.check_approval_escalations",
        "schedule": crontab(hour="*", minute=0),
    },
    "apply-hr-retention": {
        "task": "payroll.apply_hr_retention",
        "schedule": crontab(hour=2, minute=30),
    },
    "cleanup-draft-journals": {
        "task": "accounting.cleanup_draft_journals",
        "schedule": crontab(hour=3, minute=0, day_of_week=1),
    },
    "reconcile-tenants": {
        "task": "control.reconcile_tenants",
        "schedule": crontab(minute="*/5"),
    },
    "charge-due-subscriptions": {
        "task": "control.charge_due_subscriptions",
        "schedule": crontab(hour=6, minute=0),
    },
    "backup-tenants": {
        "task": "control.backup_tenants",
        "schedule": crontab(hour=2, minute=30),
    },
    "restore-drill": {
        "task": "control.restore_drill",
        "schedule": crontab(hour=4, minute=0, day_of_week=0),
    },
}

# Celery Beat scheduler
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"

# ============================================================================
# DJANGO CHANNELS CONFIGURATION
# ============================================================================

# Channel layers for WebSocket communication
if DISABLE_REDIS_CACHE:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels.layers.InMemoryChannelLayer",
        }
    }
    # Run Celery tasks synchronously when Redis is disabled so bare-dev
    # doesn't require a broker. Production MUST set CELERY_TASK_ALWAYS_EAGER
    # explicitly to False (or run with Redis): eager mode executes every
    # "background" task — SMTP, SMS, PDF rendering — inside the request
    # thread, which is exactly the blocking behaviour core/messaging exists
    # to prevent.
    if os.getenv("CELERY_TASK_ALWAYS_EAGER") is None:
        CELERY_TASK_ALWAYS_EAGER = DISABLE_REDIS_CACHE
    else:
        CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
    CELERY_TASK_EAGER_PROPAGATES = True
else:
    CHANNEL_LAYERS = {
        "default": {
            "BACKEND": "channels_redis.core.RedisChannelLayer",
            "CONFIG": {
                "hosts": [
                    "redis://{host}:{port}/{db}".format(
                        host=os.environ.get("REDIS_HOST", "127.0.0.1"),
                        port=int(os.environ.get("REDIS_PORT", "6379")),
                        db=int(os.environ.get("REDIS_DB", "3")),
                    )
                ],
            },
        },
    }

# ============================================================================
# PUSH NOTIFICATION CONFIGURATION (FCM)
# ============================================================================

FCM_DJANGO_SETTINGS = {
    "FCM_SERVER_KEY": os.environ.get("FCM_SERVER_KEY"),
    "ONE_DEVICE_PER_USER": False,
}

# ============================================================================
# SMS CONFIGURATION (Twilio)
# ============================================================================

TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID")

TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN")

TWILIO_PHONE_NUMBER = os.environ.get("TWILIO_PHONE_NUMBER")

TWILIO_DEFAULT_FROM = TWILIO_PHONE_NUMBER

# ============================================================================
# NOTIFICATION LOGGING
# ============================================================================

# Update logging configuration to include notifications
LOGGING["loggers"]["notifications"] = {
    "handlers": ["console"],
    "level": "INFO",
    "propagate": False,
}

LOGGING["loggers"]["celery"] = {
    "handlers": ["console"],
    "level": "INFO",
    "propagate": False,
}

LOGGING["loggers"]["channels"] = {
    "handlers": ["console"],
    "level": "INFO",
    "propagate": False,
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": int(os.getenv("API_PAGE_SIZE", "25")),
    "DEFAULT_FILTER_BACKENDS": [
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": os.getenv("DRF_THROTTLE_ANON", "60/min"),
        "user": os.getenv("DRF_THROTTLE_USER", "300/min"),
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Payroll SaaS API",
    "DESCRIPTION": "Multi-tenant payroll and employee management API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "PayrollLifecycleStatusEnum": (
            ("active", "ACTIVE"),
            ("pending", "PENDING"),
            ("suspended", "SUSPENDED"),
            ("terminated", "TERMINATED"),
        ),
        "LeaveRequestStatusEnum": (
            ("PENDING", "Pending"),
            ("APPROVED", "Approved"),
            ("REJECTED", "Rejected"),
        ),
        "IouStatusEnum": (
            ("PENDING", "Pending"),
            ("APPROVED", "Approved"),
            ("REJECTED", "Rejected"),
            ("PAID", "Paid"),
        ),
        "StandupCheckinStatusEnum": (
            ("DRAFT", "Draft"),
            ("SUBMITTED", "Submitted"),
            ("MISSED", "Missed"),
        ),
        "JournalStatusEnum": (
            ("DRAFT", "Draft"),
            ("PENDING_APPROVAL", "Pending Approval"),
            ("APPROVED", "Approved"),
            ("POSTED", "Posted"),
            ("CANCELLED", "Cancelled"),
            ("REVERSED", "Reversed"),
        ),
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=int(os.getenv("JWT_ACCESS_MINUTES", "30"))
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(os.getenv("JWT_REFRESH_DAYS", "7"))),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": False,
    "UPDATE_LAST_LOGIN": True,
}

MOBILE_API = {
    "API_VERSION": os.getenv("MOBILE_API_VERSION", "v1"),
    "MIN_SUPPORTED_APP_VERSION": os.getenv("MOBILE_MIN_SUPPORTED_APP_VERSION", "1.0.0"),
    "CURRENT_APP_VERSION": os.getenv("MOBILE_CURRENT_APP_VERSION", "1.0.0"),
    "SUPPORT_EMAIL": os.getenv(
        "MOBILE_SUPPORT_EMAIL", os.getenv("DEFAULT_FROM_EMAIL", "")
    ),
    "SUPPORT_URL": os.getenv("MOBILE_SUPPORT_URL", "/support/"),
    "PRIVACY_URL": os.getenv("MOBILE_PRIVACY_URL", "/legal/privacy/"),
    "TERMS_URL": os.getenv("MOBILE_TERMS_URL", "/legal/terms/"),
    "ENABLE_PAYROLL": env_bool("MOBILE_ENABLE_PAYROLL", True),
    "ENABLE_ACCOUNTING": env_bool("MOBILE_ENABLE_ACCOUNTING", True),
    "ENABLE_STANDUPS": env_bool("MOBILE_ENABLE_STANDUPS", True),
    "ENABLE_NOTIFICATIONS": env_bool("MOBILE_ENABLE_NOTIFICATIONS", True),
}

try:
    import rest_framework_simplejwt  # noqa: F401

    REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"].insert(
        0, "rest_framework_simplejwt.authentication.JWTAuthentication"
    )
    SIMPLE_JWT_ENABLED = True
except ImportError:
    SIMPLE_JWT_ENABLED = False

AUTH_USER_MODEL = "users.CustomUser"

AUTH_USER_DEFAULT_GROUP = "payroll-members"

DEFAULT_EMAIL_DOMAIN = "example.com"

SITE_TAGLINE = os.getenv("SITE_TAGLINE", APP_TAGLINE)

SITE_DESCRIPTION = "SITE_DESCRIPTION"

SITE_LOGO = os.getenv("SITE_LOGO", APP_LOGO_URL)

def _admin_user_avatar(user):
    """Admin avatar: the user's employee photo, else Jazzmin's placeholder.

    Jazzmin only reads a plain attribute or calls a function, so the photo,
    which lives on the related EmployeeProfile, needs this lookup."""
    from django.templatetags.static import static

    try:
        photo = user.employee_user.photo
    except Exception:  # no EmployeeProfile for this user
        photo = None
    if photo and photo.name and photo.name != "default.png":
        try:
            return photo.url
        except ValueError:
            pass
    return static("vendor/adminlte/img/user2-160x160.jpg")


JAZZMIN_SETTINGS = {
    "site_title": f"{APP_NAME} Admin",
    "site_header": APP_NAME,
    "site_brand": APP_NAME,
    "site_logo": APP_LOGO_PATH,
    "login_logo": APP_LOGO_PATH,
    "login_logo_dark": APP_LOGO_PATH,
    "site_logo_classes": "img-circle",
    "site_icon": APP_LOGO_PATH,
    "welcome_sign": f"Welcome to {APP_NAME} Admin",
    "copyright": APP_NAME,
    "search_model": "users.CustomUser",
    "user_avatar": _admin_user_avatar,
    "topmenu_links": [
        {"name": "Home", "url": "admin:index", "permissions": ["users.view_customuser"]},
        {
            "name": "Support",
            "url": "https://github.com/farridav/django-jazzmin/issues",
            "new_window": True,
        },
        {"model": "users.CustomUser"},
    ],
    "usermenu_links": [
        {
            "name": "Support",
            "url": "https://github.com/farridav/django-jazzmin/issues",
            "new_window": True,
        },
        {"model": "users.CustomUser"},
    ],
    "show_sidebar": True,
    "navigation_expanded": True,
    "hide_apps": [],
    "hide_models": [],
    "order_with_respect_to": [
        "users",
        "auth",
        "payroll",
        "payroll.EmployeeProfile",
        "payroll.Payroll",
        "accounting",
        "accounting.Account",
        "accounting.Journal",
        "accounting.FiscalYear",
        "accounting.AccountingPeriod",
        "accounting.JournalEntry",
        "accounting.AccountingAuditTrail",
    ],
    "icons": {
        "auth": "fas fa-users-cog",
        "users.customuser": "fas fa-user",
        "auth.Group": "fas fa-users",
        "payroll.EmployeeProfile": "fas fa-user-tie",
        "payroll.Payroll": "fas fa-money-check-alt",
        "accounting": "fas fa-calculator",
        "accounting.Account": "fas fa-wallet",
        "accounting.Journal": "fas fa-book",
        "accounting.FiscalYear": "fas fa-calendar-alt",
        "accounting.AccountingPeriod": "fas fa-calendar-week",
        "accounting.JournalEntry": "fas fa-receipt",
        "accounting.AccountingAuditTrail": "fas fa-history",
    },
    "default_icon_parents": "fas fa-chevron-circle-right",
    "default_icon_children": "fas fa-circle",
    "related_modal_active": False,
    "custom_css": None,
    "custom_js": None,
    "use_google_fonts_cdn": True,
    "show_ui_builder": True,
    "changeform_format": "horizontal_tabs",
    "changeform_format_overrides": {
        "users.customuser": "collapsible",
        "auth.group": "vertical_tabs",
    },
}
