from pathlib import Path

import environ

from skeleton.conf.mailers import mailer_from_url
from skeleton.conf.paths import project_root
from skeleton.instance.resolve import instance_env, instance_mode

BASE_DIR = project_root()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)
# Catalog keys resolve environment > instance SQLite > default (#143); other names read the environment.
env = instance_env(BASE_DIR)
# standalone (default) or cluster (#673): in cluster the configuration is the environment only.
SKELETON_INSTANCE_MODE = instance_mode()
SECRET_KEY = env("DJANGO_SECRET_KEY", default="development-only-not-for-deployment")
DEBUG = False
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1", "testserver"])
INSTALLED_APPS = [
    # Technical dependency only: LogEntry and the historical migrations that grant on
    # django_admin_log. No admin site, autodiscovery or route exists; platform
    # administration lives in skeleton.web.platform (/platform/).
    "django.contrib.admin.apps.SimpleAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.mfa",
    # OIDC provider for native clients (#603): off until a signing key exists (IDP_OIDC_PRIVATE_KEY*).
    "allauth.idp.oidc",
    "allauth.socialaccount.providers.openid_connect",
    "allauth.socialaccount.providers.github",
    "allauth.socialaccount.providers.saml",
    "rest_framework",
    "crispy_forms",
    "skeleton.accounts.apps.AccountsConfig",
    "skeleton.tenancy.apps.TenancyConfig",
    "skeleton.system.apps.SystemConfig",
    "skeleton.access.apps.AccessConfig",
    "skeleton.audit.apps.AuditConfig",
    "skeleton.jobs.apps.JobsConfig",
    "skeleton.events.apps.EventsConfig",
    "skeleton.notifications.apps.NotificationsConfig",
    "skeleton.files.apps.FilesConfig",
    "skeleton.integrations.apps.IntegrationsConfig",
    "skeleton.sequences.apps.SequencesConfig",
    "skeleton.transfer.apps.TransferConfig",
    "skeleton.flows.apps.FlowsConfig",
    "skeleton.comments.apps.CommentsConfig",
    "skeleton.documents.apps.DocumentsConfig",
    "skeleton.billing.apps.BillingConfig",
    "skeleton.insights.apps.InsightsConfig",
    "skeleton.support.apps.SupportConfig",
    "skeleton.appearance.apps.AppearanceConfig",
    "skeleton.instance.apps.InstanceConfig",
    "skeleton.observability.apps.ObservabilityConfig",
    "skeleton.web",
    "skeleton.api",
]
CRISPY_TEMPLATE_PACK = "skeleton_crud"
CRISPY_ALLOWED_TEMPLATE_PACKS = ("skeleton_crud",)
CRISPY_FAIL_SILENTLY = False
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "skeleton.common.http_logging.RequestCompletionMiddleware",
    # Server-Timing header of each stage (#1014); removes itself while SKELETON_SERVER_TIMING is off.
    "skeleton.observability.server_timing.ServerTimingMiddleware",
    # Serves /metrics before session, auth and tenant; removes itself without SKELETON_METRICS_TOKEN (#175).
    "skeleton.observability.metrics.MetricsMiddleware",
    "skeleton.common.health.HealthProbeMiddleware",
    "skeleton.deployment.MaintenanceMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # <slug>.<base domain>: binds the site scope, rewrites clean URLs and refuses the rest (#482).
    "skeleton.tenancy.site_middleware.OrganizationSiteMiddleware",
    # Session cookie shared by the hosts under SKELETON_ORGANIZATION_BASE_DOMAIN (#481).
    "skeleton.tenancy.site_middleware.SiteSessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "skeleton.accounts.middleware.AuthVersionMiddleware",
    "skeleton.integrations.tokens.middleware.ApiTokenMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "skeleton.tenancy.middleware.TenantContextMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    # After CSRF and allauth: an action confirmed by MFA or password is sent again by its page (#1116).
    "skeleton.accounts.reauthentication.ResumeAfterReauthenticationMiddleware",
    # After the tenant context: reads the organization defaults under RLS (#170).
    "skeleton.common.locale.LocaleMiddleware",
    # Light, dark or the system's: request.color_scheme and the mirror cookie (#665, #666).
    "skeleton.web.color_scheme.ColorSchemeMiddleware",
    # Inside the tenant context: while MFA is demanded and missing, only the MFA pages answer (#740).
    "skeleton.accounts.mfa_middleware.MFAEnrollmentMiddleware",
    # Last: marks when the handler (resolution, view, template) starts and ends (#1014).
    "skeleton.common.request_timing.ViewTimingMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates", Path(__file__).resolve().parents[1] / "web" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "skeleton.accounts.reauthentication.reauthentication_resume",
                "skeleton.system.applications.application_navigation",
                "skeleton.web.navigation.organization_shell",
                "skeleton.accounts.platform.platform_admin_context",
                "skeleton.web.platform.context.platform_update_notice",
                "skeleton.web.platform.context.platform_search",
                "skeleton.web.platform.context.platform_notifications",
                "skeleton.web.platform.context.platform_app_screens",
            ]
        },
    }
]


def database_config(env, variable, *, conn_max_age=None, pooler=None):
    """``DATABASES`` entry of a PostgreSQL URL; empty when the variable is unset (setup, #146).

    The data layer is PostgreSQL only (#144): another engine stays in the config only so that
    check ``skeleton.E025`` can refuse it with a clear message. SQLite is never a fallback.
    Behind a transaction pooler (``DATABASE_TRANSACTION_POOLER``, #676) the startup ``options``
    are not sent (PgBouncer refuses them; the role's own ``search_path`` applies) and the
    server-side cursors are off. A DSN may list several hosts for failover (``h1,h2`` with
    ``target_session_attrs=read-write``).
    """
    if not env.str(variable, default=""):
        return None
    if conn_max_age is None:
        conn_max_age = env.int("DATABASE_CONN_MAX_AGE", default=60)
    if pooler is None:
        pooler = env.bool("DATABASE_TRANSACTION_POOLER", default=False)
    config = env.db(variable)
    config["ATOMIC_REQUESTS"] = False
    if config["ENGINE"] == "django.db.backends.postgresql":
        if pooler:
            config["DISABLE_SERVER_SIDE_CURSORS"] = True
        else:
            options = config.setdefault("OPTIONS", {})
            existing = str(options.get("options") or "").strip()
            search_path = "-c search_path=skeleton,public"
            if not existing:
                options["options"] = search_path
            elif existing != search_path:
                options["options"] = f"{existing} {search_path}"
        config["CONN_MAX_AGE"] = conn_max_age
        # A persistent connection may have been closed by the server: probe it before reuse (#333).
        config["CONN_HEALTH_CHECKS"] = conn_max_age != 0
    return config


_database = database_config(env, "DATABASE_URL")
DATABASES = {"default": _database} if _database else {}
# Options of Django's cache settings that django-environ returns in lower case from the URL query
# (?key_prefix=...): Django reads only the upper-case names, so they would be lost in silence (#675).
CACHE_URL_OPTIONS = ("key_prefix", "timeout", "version", "key_function")


def cache_config(env, *, default=None):
    """``CACHES["default"]`` from ``CACHE_URL`` with the URL options promoted and the instance prefix."""
    from django.core.exceptions import ImproperlyConfigured

    config = env.cache("CACHE_URL", default=default) if default is not None else env.cache("CACHE_URL")
    for name in CACHE_URL_OPTIONS:
        if name in config:
            value = config.pop(name)
            config[name.upper()] = int(value) if name in ("timeout", "version") and str(value).isdigit() else value
    prefix = env("SKELETON_CACHE_KEY_PREFIX", default="")
    if prefix:
        if config.get("KEY_PREFIX"):
            raise ImproperlyConfigured(
                "Defina o prefixo do cache em um lugar só: CACHE_URL ou SKELETON_CACHE_KEY_PREFIX."
            )
        config["KEY_PREFIX"] = prefix
    ca_certs = env("SKELETON_CACHE_SSL_CA_CERTS", default="")
    if ca_certs:
        options = config.setdefault("OPTIONS", {})
        if options.get("ssl_ca_certs") and options["ssl_ca_certs"] != ca_certs:
            raise ImproperlyConfigured(
                "Defina o certificado CA do cache em um lugar só: CACHE_URL ou SKELETON_CACHE_SSL_CA_CERTS."
            )
        options["ssl_ca_certs"] = ca_certs
    return config


CACHES = {"default": cache_config(env, default="locmemcache://skeleton")}
# EMAIL_URL stays the operation interface; it becomes MAILERS["default"] (#127), never the
# per-connection EMAIL_* settings Django 6.1 deprecated. EMAIL_TIMEOUT (seconds an SMTP
# connection may block, so the notification jobs never hang on a mute server, #297) is read
# from the environment into the SMTP OPTIONS.
MAILERS = {
    "default": mailer_from_url(env("EMAIL_URL", default="consolemail://"), timeout=env.int("EMAIL_TIMEOUT", default=30))
}
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="skeleton@localhost")
AUTH_USER_MODEL = "sk_accounts.User"
AUTHENTICATION_BACKENDS = ["skeleton.accounts.backends.SkeletonAuthenticationBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
# The core ships pt-BR only (msgids are pt-BR); derived projects add languages with their
# catalogs in LOCALE_PATHS (#85). Defaults apply to people and organizations without a choice.
SKELETON_DEFAULT_LANGUAGE = env("SKELETON_DEFAULT_LANGUAGE", default="pt-br")
SKELETON_DEFAULT_TIMEZONE = env("SKELETON_DEFAULT_TIMEZONE", default="UTC")
LANGUAGE_CODE = SKELETON_DEFAULT_LANGUAGE
LANGUAGES = [("pt-br", "Português")]
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
# Short numeric dates in pt-BR (DD/MM/AAAA HH:mm); a derived project may prepend its own module (#468).
FORMAT_MODULE_PATH = ["skeleton.conf.formats"]
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"


def private_files_storage(env, base_dir):
    """STORAGES["skeleton_files"]: local (default) or S3 with the optional extra ``[s3]``; never public."""
    if env("SKELETON_FILES_BACKEND", default="local") == "s3":
        return {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": env("SKELETON_FILES_S3_BUCKET"),
                "region_name": env("SKELETON_FILES_S3_REGION", default=None),
                "endpoint_url": env("SKELETON_FILES_S3_ENDPOINT", default=None),
                "default_acl": "private",
                "querystring_auth": True,
                "querystring_expire": 60,
                "file_overwrite": False,
            },
        }
    return {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": env("SKELETON_FILES_ROOT", default=str(base_dir / "var" / "files")), "base_url": None},
    }


STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    "skeleton_files": private_files_storage(env, BASE_DIR),
}
SKELETON_UPLOAD_MAX_BYTES = env.int("SKELETON_UPLOAD_MAX_BYTES", default=10 * 1024 * 1024)
# The bounded handler comes first: no multipart body passes SKELETON_UPLOAD_MAX_BYTES into memory
# or the temporary directory (#242); the package upload swaps it for its own larger bound.
FILE_UPLOAD_HANDLERS = [
    "skeleton.common.uploads.BoundedUploadHandler",
    "django.core.files.uploadhandler.MemoryFileUploadHandler",
    "django.core.files.uploadhandler.TemporaryFileUploadHandler",
]
# Default quota of live attachment bytes per organization (empty: unlimited); the platform overrides it.
# SKELETON_FILES_ROOT is a volume shared by every node (NFS, EFS, CephFS); checked in cluster mode (#673).
SKELETON_FILES_SHARED = env.bool("SKELETON_FILES_SHARED", default=False)
SKELETON_FILES_ORG_QUOTA_BYTES = env.int("SKELETON_FILES_ORG_QUOTA_BYTES", default=0) or None
# Secrets of the platform's storage locations (#704): Fernet keys, the first encrypts.
FILES_STORAGE_ENCRYPTION_KEYS = env.list("FILES_STORAGE_ENCRYPTION_KEYS", default=[])
# Root of the ``filesystem`` storage locations; only the development and test profiles allow them (#704).
SKELETON_FILES_DIRECTORY_LOCATIONS = False
SKELETON_FILES_LOCATIONS_ROOT = env("SKELETON_FILES_LOCATIONS_ROOT", default=str(BASE_DIR / "var" / "file-locations"))
# Default member limit of every organization (empty or 0: no default, unlimited); apps, the plan and
# the platform add to it (#695, docs/organization-limits.md).
SKELETON_ORGANIZATION_MEMBER_LIMIT = env.int("SKELETON_ORGANIZATION_MEMBER_LIMIT", default=0) or None
# Deleted attachments keep their bytes this long, then files.purge removes them (#192).
SKELETON_FILES_DELETED_RETENTION_DAYS = env.int("SKELETON_FILES_DELETED_RETENTION_DAYS", default=90)
# Images of formatted text (#1372): a larger image is refused before it is stored (a decompression
# bomb declares a huge size in a small file), and one sent while its record is being created
# waits this long for the record to be saved before the orphans job removes it.
SKELETON_INLINE_IMAGE_MAX_PIXELS = env.int("SKELETON_INLINE_IMAGE_MAX_PIXELS", default=40_000_000)
SKELETON_INLINE_IMAGE_DRAFT_HOURS = env.int("SKELETON_INLINE_IMAGE_DRAFT_HOURS", default=24)
# The editor reduces images in the browser before sending them (#1375): the longest side up to this
# many pixels and the file up to this many bytes. The server still decides its own limits.
SKELETON_MARKDOWN_IMAGE_MAX_SIDE = env.int("SKELETON_MARKDOWN_IMAGE_MAX_SIDE", default=2048)
SKELETON_MARKDOWN_IMAGE_TARGET_BYTES = env.int("SKELETON_MARKDOWN_IMAGE_TARGET_BYTES", default=1_500_000)
# Form data of closed flow instances is emptied after this many days; 0 keeps it (#422).
SKELETON_FLOWS_FORM_RETENTION_DAYS = env.int("SKELETON_FLOWS_FORM_RETENTION_DAYS", default=0)
# Antivirus (#62): "none" (files are available at once) or "clamav" (clamd INSTREAM).
SKELETON_FILES_SCANNER = env("SKELETON_FILES_SCANNER", default="none")
SKELETON_FILES_CLAMAV_ADDRESS = env("SKELETON_FILES_CLAMAV_ADDRESS", default="")
SKELETON_FILES_SCAN = SKELETON_FILES_SCANNER != "none"
# Operator opt-in (#903): an S3 storage location may point at a private, loopback or link-local address.
SKELETON_FILES_ALLOW_PRIVATE_ENDPOINTS = env.bool("SKELETON_FILES_ALLOW_PRIVATE_ENDPOINTS", default=False)
# Subscriptions and payments of the platform sold as SaaS (#394); off: every gate allows everything.
SKELETON_BILLING_ENABLED = env.bool("SKELETON_BILLING_ENABLED", default=False)
# Text before the year of invoice numbers ("ACME-" gives ACME-2026-000001).
SKELETON_BILLING_INVOICE_PREFIX = env("SKELETON_BILLING_INVOICE_PREFIX", default="")
# Currency of a new billing account, the days to pay an invoice and whether a trial needs a payment method (#396).
SKELETON_BILLING_DEFAULT_CURRENCY = env("SKELETON_BILLING_DEFAULT_CURRENCY", default="BRL")
SKELETON_BILLING_PAYMENT_TERMS_DAYS = env.int("SKELETON_BILLING_PAYMENT_TERMS_DAYS", default=7)
# Daily storage snapshots kept for the overage and the usage report (#398).
SKELETON_BILLING_USAGE_RETENTION_DAYS = env.int("SKELETON_BILLING_USAGE_RETENTION_DAYS", default=400)
# Dunning (#399): days overdue until read only, suspended and canceled; collection retries after the due date.
SKELETON_BILLING_GRACE_DAYS = env.int("SKELETON_BILLING_GRACE_DAYS", default=7)
SKELETON_BILLING_SUSPEND_AFTER_DAYS = env.int("SKELETON_BILLING_SUSPEND_AFTER_DAYS", default=30)
SKELETON_BILLING_CANCEL_AFTER_DAYS = env.int("SKELETON_BILLING_CANCEL_AFTER_DAYS", default=60)
SKELETON_BILLING_RETRY_SCHEDULE_DAYS = env("SKELETON_BILLING_RETRY_SCHEDULE_DAYS", default="1,3,5")
SKELETON_BILLING_PENDING_PAYMENT_HOLD_DAYS = env.int("SKELETON_BILLING_PENDING_PAYMENT_HOLD_DAYS", default=3)
SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD = env.bool(
    "SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD", default=False
)
# Months free at the start of an organization's first subscription, once per organization (0-12, #1034).
SKELETON_BILLING_FREE_MONTHS = env.int("SKELETON_BILLING_FREE_MONTHS", default=1)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/accounts/login/"
ACCOUNT_USER_MODEL_USERNAME_FIELD = None
ACCOUNT_USER_MODEL_EMAIL_FIELD = "email"
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
SOCIALACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_PREVENT_ENUMERATION = True
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
ACCOUNT_LOGOUT_ON_GET = False
ACCOUNT_CONFIRM_EMAIL_ON_GET = False
# Confirming in the browser that signed up finishes that pending login; elsewhere it only verifies (#1117).
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True
SOCIALACCOUNT_LOGIN_ON_GET = False
ACCOUNT_LOGIN_ON_PASSWORD_RESET = False
ACCOUNT_REAUTHENTICATION_REQUIRED = True
ACCOUNT_ADAPTER = "skeleton.accounts.adapters.AccountAdapter"
SOCIALACCOUNT_ADAPTER = "skeleton.accounts.adapters.SocialAccountAdapter"
ACCOUNT_FORMS = {
    "login": "skeleton.accounts.forms.GuidedLoginForm",
    "add_email": "skeleton.accounts.forms.GuidedAddEmailForm",
    "reauthenticate": "skeleton.accounts.forms.GuidedReauthenticateForm",
    "signup": "skeleton.accounts.forms.InvitationSignupForm",
    "reset_password": "skeleton.accounts.forms.PolicyResetPasswordForm",
    "reset_password_from_key": "skeleton.accounts.forms.PolicyResetPasswordKeyForm",
    "change_password": "skeleton.accounts.forms.PolicyChangePasswordForm",
    "set_password": "skeleton.accounts.forms.PolicySetPasswordForm",
}
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = False
SOCIALACCOUNT_STORE_TOKENS = False
# OIDC provider for native clients (#603). Public clients only, registered by the operator
# (manage.py native_client); PKCE S256, loopback redirects and the two grants are imposed by
# skeleton.accounts.idp. allauth stores only token hashes; DCR, CIMD and introspection stay off.
from skeleton.conf.oidc_provider import oidc_private_keys  # noqa: E402

IDP_OIDC_PRIVATE_KEY, IDP_OIDC_PRIVATE_KEYS = oidc_private_keys(env)
IDP_OIDC_ADAPTER = "skeleton.accounts.idp.adapter.SkeletonOIDCAdapter"
IDP_OIDC_AUTH_METHODS = ["none"]
IDP_OIDC_ACCESS_TOKEN_FORMAT = "opaque"  # noqa: S105 - a format name, not a secret
IDP_OIDC_ACCESS_TOKEN_EXPIRES_IN = env.int("IDP_OIDC_ACCESS_TOKEN_EXPIRES_IN", default=3600)
# Sliding: each rotation issues a new refresh token valid for this long (default 90 days).
IDP_OIDC_REFRESH_TOKEN_EXPIRES_IN = env.int("IDP_OIDC_REFRESH_TOKEN_EXPIRES_IN", default=90 * 24 * 3600)
IDP_OIDC_ROTATE_REFRESH_TOKEN = True
IDP_OIDC_DCR_ENABLED = False
IDP_OIDC_CIMD_ENABLED = False
IDP_OIDC_INTROSPECTION_ENABLED = False
# OIDC access tokens of native clients on /api/v1/ (#604); False is the rollback switch.
SKELETON_OIDC_API_TOKENS = env.bool("SKELETON_OIDC_API_TOKENS", default=True)
# Product name answered by the anonymous GET /api/v1/server/ (#605).
SKELETON_PRODUCT_NAME = env("SKELETON_PRODUCT_NAME", default="Skeleton")
from skeleton.api.proxy import proxy_settings

globals().update(proxy_settings(env))
SKELETON_PUBLIC_SIGNUP = env.bool("SKELETON_PUBLIC_SIGNUP", default=False)
# A person creates her own organization at /organizations/new/ and picks a bundle (#715).
SKELETON_ORGANIZATION_SIGNUP_ENABLED = env.bool("SKELETON_ORGANIZATION_SIGNUP_ENABLED", default=False)
SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON = env.int("SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON", default=1)
SKELETON_EVENT_RETENTION_DAYS = env.int("SKELETON_EVENT_RETENTION_DAYS", default=30)
# CSV export and import (#182, #183).
SKELETON_EXPORT_MAX_ROWS = env.int("SKELETON_EXPORT_MAX_ROWS", default=100_000)
SKELETON_IMPORT_MAX_ROWS = env.int("SKELETON_IMPORT_MAX_ROWS", default=10_000)
SKELETON_TRANSFER_RETENTION_DAYS = env.int("SKELETON_TRANSFER_RETENTION_DAYS", default=7)
# Printable documents (#1184): a rendering above these limits fails with too_many_pages or too_large.
SKELETON_DOCUMENTS_MAX_PAGES = env.int("SKELETON_DOCUMENTS_MAX_PAGES", default=200)
SKELETON_DOCUMENTS_MAX_BYTES = env.int("SKELETON_DOCUMENTS_MAX_BYTES", default=20 * 1024 * 1024)
# The images of a document's body (#1391): above them it fails with too_many_images or images_too_large.
SKELETON_DOCUMENTS_MAX_IMAGES = env.int("SKELETON_DOCUMENTS_MAX_IMAGES", default=50)
SKELETON_DOCUMENTS_MAX_IMAGE_BYTES = env.int("SKELETON_DOCUMENTS_MAX_IMAGE_BYTES", default=20 * 1024 * 1024)
SKELETON_WEBHOOK_RETENTION_DAYS = env.int("SKELETON_WEBHOOK_RETENTION_DAYS", default=30)
# API tokens (#45): maximum validity in days of a newly issued token.
SKELETON_API_TOKEN_MAX_DAYS = env.int("SKELETON_API_TOKEN_MAX_DAYS", default=365)
# Live tokens per person or service account; expired ones count until revoked (#327).
SKELETON_API_TOKEN_MAX_PER_OWNER = env.int("SKELETON_API_TOKEN_MAX_PER_OWNER", default=50)
# Rate limits (#48): requests per token per minute and failed token authentications per IP per minute.
SKELETON_API_TOKEN_RATE_PER_MINUTE = env.int("SKELETON_API_TOKEN_RATE_PER_MINUTE", default=600)
SKELETON_API_TOKEN_FAILURES_PER_MINUTE = env.int("SKELETON_API_TOKEN_FAILURES_PER_MINUTE", default=20)
# Job retention (#40): finished and dead jobs are physically deleted after these windows.
SKELETON_JOB_SUCCEEDED_RETENTION_DAYS = env.int("SKELETON_JOB_SUCCEEDED_RETENTION_DAYS", default=7)
SKELETON_JOB_DEAD_RETENTION_DAYS = env.int("SKELETON_JOB_DEAD_RETENTION_DAYS", default=30)
# Origin of links in notification emails and pushes (https://app.example.com); jobs have no request.
SKELETON_PUBLIC_URL = env("SKELETON_PUBLIC_URL", default="")
# Organization addresses (#477): <slug>.<base domain>; empty keeps every organization under /o/<uuid>/.
SKELETON_ORGANIZATION_BASE_DOMAIN = env("SKELETON_ORGANIZATION_BASE_DOMAIN", default="").strip().strip(".").lower()
# Shared across the base domain: a new name, so a host-only cookie left in the browser never competes (#481).
SESSION_COOKIE_NAME = "skeleton_session" if SKELETON_ORGANIZATION_BASE_DOMAIN else "sessionid"
if SKELETON_ORGANIZATION_BASE_DOMAIN and "." + SKELETON_ORGANIZATION_BASE_DOMAIN not in ALLOWED_HOSTS:
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, "." + SKELETON_ORGANIZATION_BASE_DOMAIN]  # Last: the first is the health host.
# Custom domains of organizations, proven by DNS (#488, #489); only with the base domain.
SKELETON_ORGANIZATION_CUSTOM_DOMAINS = env.bool("SKELETON_ORGANIZATION_CUSTOM_DOMAINS", default=False)
# Global route prefixes a derived project opens on organization hosts (#482), such as ["/reports/"].
SKELETON_ORGANIZATION_SITE_EXTRA_PREFIXES = []
# Check skeleton.W056 (#1053): warn about contributions to slots no installed app declares. Off by
# default: contributing to the slot of an app that is not installed is legitimate (it stays inert).
SKELETON_SLOTS_STRICT = False

# Observability (#87): each piece stays off until its setting is present and its extra installed.
# Bearer token of /metrics (extra [metrics], #175); without it the endpoint does not exist.
SKELETON_METRICS_TOKEN = env("SKELETON_METRICS_TOKEN", default="")
# Seconds one process reuses the queue figures between scrapes; 0 reads the database on every scrape (#275).
SKELETON_METRICS_QUEUE_TTL_S = 15
# Sentry DSN (extra [sentry], #177); without it Sentry is never initialized. Tracing (#176) has no
# setting here: the SDK reads the standard OTEL_* variables from the environment.
SKELETON_SENTRY_DSN = env("SKELETON_SENTRY_DSN", default="")
# Server-Timing header with the time of each request stage (#1014): off, platform_admins or
# everyone (only with DEBUG). It exposes timing to the client, so it is off by default.
SKELETON_SERVER_TIMING = env("SKELETON_SERVER_TIMING", default="off")
# Time budget of a page on the server (#1170), in milliseconds: a page over it leaves an
# http.slow_request log line and counts in skeleton_http_slow_requests_total. Read as text so that
# an invalid value reaches skeleton.E062 instead of stopping the settings.
SKELETON_REQUEST_BUDGET_MS = env("SKELETON_REQUEST_BUDGET_MS", default="300")

# Notification retention (#57): read/archived rows, unread rows and finished deliveries.
SKELETON_NOTIFICATION_READ_RETENTION_DAYS = env.int("SKELETON_NOTIFICATION_READ_RETENTION_DAYS", default=90)
SKELETON_NOTIFICATION_UNREAD_RETENTION_DAYS = env.int("SKELETON_NOTIFICATION_UNREAD_RETENTION_DAYS", default=180)
SKELETON_NOTIFICATION_DELIVERY_RETENTION_DAYS = env.int("SKELETON_NOTIFICATION_DELIVERY_RETENTION_DAYS", default=30)
# Recent search accesses (#1384): operational rows holding only (organization, user, concept, ref, timestamps).
SKELETON_RECENT_ACCESS_RETENTION_DAYS = env.int("SKELETON_RECENT_ACCESS_RETENTION_DAYS", default=90)
# Notices of the platform to its administrators (#788): the watcher on or off, and the queue lag
# (seconds of the oldest due job) that counts as late.
SKELETON_PLATFORM_ALERTS_ENABLED = env.bool("SKELETON_PLATFORM_ALERTS_ENABLED", default=True)
SKELETON_PLATFORM_ALERT_QUEUE_LAG_S = env.int("SKELETON_PLATFORM_ALERT_QUEUE_LAG_S", default=900)
# Web push (#56): off until a P-256 key file (manage.py generate_vapid_keys) and a subject exist.
WEBPUSH_VAPID_PRIVATE_KEY_FILE = env("WEBPUSH_VAPID_PRIVATE_KEY_FILE", default="")
WEBPUSH_VAPID_SUBJECT = env("WEBPUSH_VAPID_SUBJECT", default="")
WEBPUSH_ALLOWED_HOSTS = env.list(
    "WEBPUSH_ALLOWED_HOSTS",
    default=[
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "*.notify.windows.com",
        "web.push.apple.com",
        "*.push.apple.com",
    ],
)
SKELETON_REQUIRE_ADMIN_MFA = env.bool("SKELETON_REQUIRE_ADMIN_MFA", default=False)
# Every person must enrol MFA (#740); organizations may also demand it of their members.
SKELETON_REQUIRE_MFA = env.bool("SKELETON_REQUIRE_MFA", default=False)
# The platform administrator always enrols MFA in production (#740): the production profile pins it
# to True. Off here only because development and tests may run without MFA keys.
SKELETON_REQUIRE_PLATFORM_ADMIN_MFA = env.bool("SKELETON_REQUIRE_PLATFORM_ADMIN_MFA", default=False)
MFA_ENCRYPTION_KEYS = env.list("MFA_ENCRYPTION_KEYS", default=[])
# Separate keyring for identity provider secrets (client secrets, SAML keys, LDAP passwords):
# the first key encrypts, all decrypt; never derived from SECRET_KEY.
IDENTITY_PROVIDER_ENCRYPTION_KEYS = env.list("IDENTITY_PROVIDER_ENCRYPTION_KEYS", default=[])
# Separate keyring for integration secrets (webhook signing secrets, #63); never derived from SECRET_KEY.
INTEGRATION_ENCRYPTION_KEYS = env.list("INTEGRATION_ENCRYPTION_KEYS", default=[])
# Separate keyring for payment provider secrets (#394, #400); never derived from SECRET_KEY.
BILLING_ENCRYPTION_KEYS = env.list("BILLING_ENCRYPTION_KEYS", default=[])
# The management figures of the instance (#710): hourly snapshots and daily metrics. Opt-in, for an
# instance that reports to a central one; read at start.
SKELETON_INSIGHTS_ENABLED = env.bool("SKELETON_INSIGHTS_ENABLED", default=False)
# Tokens of the connections of a central instance to remote ones (#712): Fernet keys, the first encrypts.
REMOTE_INSTANCE_ENCRYPTION_KEYS = env.list("REMOTE_INSTANCE_ENCRYPTION_KEYS", default=[])
# Secrets of apps per organization and the bodies of their inbound webhooks (#1202, #1203): Fernet
# keys, the first encrypts. Required when an installed app declares secrets or webhooks (E066).
APP_SECRET_ENCRYPTION_KEYS = env.list("APP_SECRET_ENCRYPTION_KEYS", default=[])
MFA_ADAPTER = "skeleton.accounts.adapters.EncryptedMFAAdapter"
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
# The code field on a numeric keypad, with an example (#956).
MFA_FORMS = {
    "authenticate": "skeleton.accounts.mfa_forms.GuidedAuthenticateForm",
    "reauthenticate": "skeleton.accounts.mfa_forms.GuidedReauthenticateForm",
    "activate_totp": "skeleton.accounts.mfa_forms.GuidedActivateTOTPForm",
}
MFA_ALLOW_UNVERIFIED_EMAIL = False
MFA_RECOVERY_CODES_SHOW_ONCE = True
MFA_TRUST_ENABLED = False
X_FRAME_OPTIONS = "DENY"
from django.utils.csp import CSP as _CSP  # noqa: E402  Underscore: the overlay's star import must not export it.

# Same-origin only (#266). No inline script exists in the core templates (json_script blocks
# are data); the only inline style is the organization's brand palette, allowed by nonce.
# No form-action: SSO starts with a POST to this origin that redirects to the identity
# provider, and Chromium applies form-action to the redirect target too.
SKELETON_CSP = {
    "default-src": [_CSP.SELF],
    "script-src": [_CSP.SELF],
    "style-src": [_CSP.SELF, _CSP.NONCE],
    "img-src": [_CSP.SELF, "data:"],  # allauth renders the TOTP QR code as a data: image.
    "font-src": [_CSP.SELF],
    "connect-src": [_CSP.SELF],
    "object-src": [_CSP.NONE],
    "base-uri": [_CSP.SELF],
    "frame-ancestors": [_CSP.NONE],
}
SECURE_CSP = SKELETON_CSP
SKELETON_JSON_MAX_BYTES = env.int("SKELETON_JSON_MAX_BYTES", default=1048576)
if SKELETON_JSON_MAX_BYTES < 1:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("SKELETON_JSON_MAX_BYTES must be positive.")
REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "skeleton.api.errors.exception_handler",
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # JSON only: the DRF browsable API (HTML) is never served (docs/api.md, #230).
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["skeleton.api.parsers.BoundedJSONParser"],
}
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "skeleton.common.logging.SecurityJSONFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "django": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
        # The PDF engine of documents (#1184) logs each step of every rendering at INFO.
        "weasyprint": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "fontTools": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

SOCIALACCOUNT_FORMS = {"signup": "skeleton.accounts.forms.InvitationSocialSignupForm"}
from skeleton.deployment import load_deployment_inventory

# Read before the inventory: a managed app may depend on an installed first-party app (#254).
SKELETON_BUNDLED_APPS = tuple(env.list("SKELETON_BUNDLED_APPS", default=[]))
SKELETON_DEPLOYMENT_INVENTORY = env("SKELETON_DEPLOYMENT_INVENTORY", default=None)
SKELETON_DEPLOYMENT_STATE = load_deployment_inventory(SKELETON_DEPLOYMENT_INVENTORY, bundled_apps=SKELETON_BUNDLED_APPS)
SKELETON_RETAINED_SCHEMA_PATHS = SKELETON_DEPLOYMENT_STATE.retained_schema_paths
SKELETON_MIGRATION_ARCHIVES = SKELETON_DEPLOYMENT_STATE.migration_archives
SKELETON_FROZEN_INFRASTRUCTURE = SKELETON_DEPLOYMENT_STATE.frozen_infrastructure
SKELETON_MAINTENANCE_MARKER = env("SKELETON_MAINTENANCE_MARKER", default=None)
# Written by the agent before it stops this node in a rolling update (#682): /health/ready/ answers
# 503 "draining" so the balancer takes the node out while it still serves the requests in flight.
SKELETON_DRAIN_MARKER = env("SKELETON_DRAIN_MARKER", default=None)
# The node's name in a cluster of agents (#681), reported by /health/release/.
SKELETON_NODE_ID = env("SKELETON_NODE_ID", default="")
SKELETON_DEPLOYMENT_SMOKE_TOKEN_FILE = env("SKELETON_DEPLOYMENT_SMOKE_TOKEN_FILE", default=None)
SKELETON_DEPLOYMENT_SMOKE_PATHS = tuple(env.list("SKELETON_DEPLOYMENT_SMOKE_PATHS", default=[]))
if any(not path.startswith("/") or "?" in path or "#" in path for path in SKELETON_DEPLOYMENT_SMOKE_PATHS):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("Deployment smoke paths must be exact URL paths.")
SKELETON_AGENT_SOCKET = env("SKELETON_AGENT_SOCKET", default=None)
SKELETON_AGENT_TOKEN_FILE = env("SKELETON_AGENT_TOKEN_FILE", default=None)
# Informative update notice of installations without agent (#502): opt-in, it reveals the IP to GitHub.
SKELETON_UPDATE_REPOSITORY = env("SKELETON_UPDATE_REPOSITORY", default="")
SKELETON_UPDATE_GITHUB_TOKEN_FILE = env("SKELETON_UPDATE_GITHUB_TOKEN_FILE", default=None)
SKELETON_UPDATE_CHECK_HOURS = max(1, env.int("SKELETON_UPDATE_CHECK_HOURS", default=24))
# Releases of native clients served by this server (#606): the operator's private JSON file
# (sources, channels, publisher, trust store); empty keeps the distribution off.
SKELETON_NATIVE_CLIENTS_CONFIG = env("SKELETON_NATIVE_CLIENTS_CONFIG", default="")
SKELETON_NATIVE_CLIENTS_SYNC_HOURS = max(1, env.int("SKELETON_NATIVE_CLIENTS_SYNC_HOURS", default=1))
SKELETON_NATIVE_CLIENT_MAX_FILE_BYTES = env.int("SKELETON_NATIVE_CLIENT_MAX_FILE_BYTES", default=1024 * 1024 * 1024)
SKELETON_PACKAGE_MAX_BYTES = env.int("SKELETON_PACKAGE_MAX_BYTES", default=128 * 1024 * 1024)
if SKELETON_PACKAGE_MAX_BYTES < 1:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("SKELETON_PACKAGE_MAX_BYTES must be positive.")
# Apps under development in their own checkout (#518): loaded only by development and test
# profiles (skeleton.conf.profiles._apply_dev_apps); every other profile refuses a non-empty value
# without ever registering a meta_path finder (#894).
SKELETON_DEV_APPS = tuple(env.list("SKELETON_DEV_APPS", default=[]))
# The suites of those checkouts (#1192), read from the suite.json above them by the same profiles.
SKELETON_DEV_SUITES = {}
# First-party apps of the core wheel (#66): opt-in by name from the fixed map, never by import path.
# They come before the managed apps: a managed app may depend on them, never the reverse (#254).
# A first-party library is installed without the opt-in when an installed app needs it (#793).
from skeleton.conf.bundled import bundled_app_configs, installed_bundled_names

SKELETON_BUNDLED_INSTALLED = installed_bundled_names(
    SKELETON_BUNDLED_APPS,
    SKELETON_DEPLOYMENT_STATE.required_libraries,
)
INSTALLED_APPS += bundled_app_configs(SKELETON_BUNDLED_INSTALLED)
INSTALLED_APPS += list(SKELETON_DEPLOYMENT_STATE.installed_apps)
# Opted out after migrating (#67): the tables stay, checked against the snapshot in the wheel.
from skeleton.conf.bundled import retained_snapshot_paths

# A library the agent installed for an app that is gone stays retained the same way (#793).
SKELETON_BUNDLED_RETAINED = installed_bundled_names(
    env.list("SKELETON_BUNDLED_RETAINED", default=[]),
    [name for name in SKELETON_DEPLOYMENT_STATE.retained_libraries if name not in SKELETON_BUNDLED_INSTALLED],
)
SKELETON_RETAINED_SCHEMA_PATHS = (
    *SKELETON_RETAINED_SCHEMA_PATHS,
    *retained_snapshot_paths(SKELETON_BUNDLED_RETAINED, installed=SKELETON_BUNDLED_INSTALLED),
)
