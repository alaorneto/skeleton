"""Apply environment profiles to a project overlay without copying defaults."""


def _apply_dev_apps(base):
    """Register SKELETON_DEV_APPS and their required bundled libraries (development and test profiles only, #894)."""
    dev_apps = tuple(base.get("SKELETON_DEV_APPS", ()))
    if not dev_apps:
        return {}
    from skeleton.conf.bundled import (
        bundled_app_configs,
        installed_bundled_names,
        libraries_required_by,
        retained_snapshot_paths,
    )
    from skeleton.conf.dev_apps import dev_app_configs, dev_app_manifests, dev_suite_records

    extra_libs = libraries_required_by(dev_app_manifests(dev_apps))
    bundled_installed = installed_bundled_names(base.get("SKELETON_BUNDLED_INSTALLED", ()), extra_libs)
    new_bundled = [name for name in bundled_installed if name not in set(base.get("SKELETON_BUNDLED_INSTALLED", ()))]
    dev_configs = dev_app_configs(dev_apps)
    installed_apps = list(base["INSTALLED_APPS"])
    managed = list(base["SKELETON_DEPLOYMENT_STATE"].installed_apps)
    insert_at = (
        len(installed_apps) - len(managed)
        if managed and installed_apps[-len(managed) :] == managed
        else len(installed_apps)
    )
    installed_apps[insert_at:insert_at] = [*bundled_app_configs(new_bundled), *dev_configs]
    retained_names = [name for name in base.get("SKELETON_BUNDLED_RETAINED", ()) if name not in set(bundled_installed)]
    retained_paths = (
        *tuple(base["SKELETON_DEPLOYMENT_STATE"].retained_schema_paths),
        *retained_snapshot_paths(retained_names, installed=bundled_installed),
    )
    return {
        "INSTALLED_APPS": installed_apps,
        "SKELETON_BUNDLED_INSTALLED": bundled_installed,
        "SKELETON_BUNDLED_RETAINED": retained_names,
        "SKELETON_RETAINED_SCHEMA_PATHS": retained_paths,
        "SKELETON_DEV_SUITES": dev_suite_records(dev_apps),
    }


def development_settings(base):
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = base["DEBUG"]
    DEBUG = True
    SKELETON_FILES_DIRECTORY_LOCATIONS = True  # Directory storage locations, never in production (#704).
    if base["SKELETON_ORGANIZATION_CUSTOM_DOMAINS"] and base["SKELETON_ORGANIZATION_BASE_DOMAIN"]:
        from skeleton.tenancy.site import SiteAllowedHosts

        ALLOWED_HOSTS = SiteAllowedHosts(base["ALLOWED_HOSTS"])  # Manual tests of custom domains (#489).
    from skeleton.accounts.providers import load_provider_config

    SKELETON_PROVIDER_CONFIGURATION = load_provider_config(env("SSO_PROVIDER_CONFIG_PATH", default=None), debug=DEBUG)
    SOCIALACCOUNT_PROVIDERS = SKELETON_PROVIDER_CONFIGURATION.settings
    result = {key: value for key, value in locals().items() if key.isupper()}
    result.update(_apply_dev_apps(base))
    return result


def production_settings(base):
    from skeleton.conf.dev_apps import refuse_dev_apps

    refuse_dev_apps(base)
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = base["DEBUG"]
    from django.core.exceptions import ImproperlyConfigured

    if base["SKELETON_INSTANCE_MODE"] in ("cluster", "replicated"):
        # These modes never enter the setup (#673, #1528): say what is missing, without values.
        from skeleton.instance.resolve import missing_for_setup

        missing = missing_for_setup(BASE_DIR)
        if missing:
            if base["SKELETON_INSTANCE_MODE"] == "replicated":
                raise ImproperlyConfigured(
                    "Modo replicated: este nó ainda não tem a configuração da instância (faltam "
                    + ", ".join(missing)
                    + "); o agente de deployment a grava quando o nó entra."
                )
            raise ImproperlyConfigured(
                "Modo cluster: faltam no ambiente as chaves " + ", ".join(missing) + " (o setup não roda em cluster)."
            )
    SECRET_KEY = env("DJANGO_SECRET_KEY")
    ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS")
    organization_base = base["SKELETON_ORGANIZATION_BASE_DOMAIN"]
    if organization_base and "." + organization_base not in ALLOWED_HOSTS:
        ALLOWED_HOSTS = [*ALLOWED_HOSTS, "." + organization_base]  # Organization addresses (#482).
    from skeleton.conf.base import database_config

    database = database_config(env, "DATABASE_URL")
    if database is None or database["ENGINE"] != "django.db.backends.postgresql":
        raise ImproperlyConfigured("Produção exige DATABASE_URL apontando para PostgreSQL.")
    DATABASES = {"default": database}
    from skeleton.conf.base import cache_config

    CACHES = {"default": cache_config(env)}
    if CACHES["default"]["BACKEND"] != "django.core.cache.backends.redis.RedisCache":
        raise ImproperlyConfigured("Produção exige Redis compartilhado.")
    from skeleton.conf.mailers import SMTP, mailer_from_url

    MAILERS = {"default": mailer_from_url(env("EMAIL_URL"), timeout=env.int("EMAIL_TIMEOUT", default=30))}
    if MAILERS["default"]["BACKEND"] != SMTP:
        raise ImproperlyConfigured("Produção exige SMTP configurado.")
    DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL")
    MFA_ENCRYPTION_KEYS = env.list("MFA_ENCRYPTION_KEYS")
    if not MFA_ENCRYPTION_KEYS or not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
        raise ImproperlyConfigured("Chaves MFA e hosts explícitos são obrigatórios.")
    # Required as soon as an identity provider stores a secret (check skeleton.E027 on the database).
    IDENTITY_PROVIDER_ENCRYPTION_KEYS = env.list("IDENTITY_PROVIDER_ENCRYPTION_KEYS", default=[])
    SKELETON_REQUIRE_ADMIN_MFA = env.bool("SKELETON_REQUIRE_ADMIN_MFA", default=True)
    # Pinned, never read from the environment or the instance store (#740).
    SKELETON_REQUIRE_PLATFORM_ADMIN_MFA = True
    SECURE_SSL_REDIRECT = True
    SECURE_REDIRECT_EXEMPT = [r"^health/(live|ready|release|site-host)/$"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])
    from django.http.request import validate_host

    SKELETON_HEALTH_HOST = env("DJANGO_HEALTH_HOST", default=ALLOWED_HOSTS[0].lstrip("."))
    if not validate_host(SKELETON_HEALTH_HOST, ALLOWED_HOSTS):
        raise ImproperlyConfigured("Health Host must be an explicitly allowed host.")
    if base["SKELETON_ORGANIZATION_CUSTOM_DOMAINS"] and base["SKELETON_ORGANIZATION_BASE_DOMAIN"]:
        from skeleton.tenancy.site import SiteAllowedHosts

        # Verified custom domains of organizations join at validation time (#489); never a wildcard.
        ALLOWED_HOSTS = SiteAllowedHosts(ALLOWED_HOSTS)
    from skeleton.conf.base import private_files_storage

    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
        "skeleton_files": private_files_storage(env, BASE_DIR),
    }
    if env.bool("DJANGO_TRUST_PROXY", default=False):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    from skeleton.accounts.providers import load_provider_config

    SKELETON_PROVIDER_CONFIGURATION = load_provider_config(env("SSO_PROVIDER_CONFIG_PATH", default=None), debug=DEBUG)
    SOCIALACCOUNT_PROVIDERS = SKELETON_PROVIDER_CONFIGURATION.settings
    return {key: value for key, value in locals().items() if key.isupper()}


def migrate_settings(base):
    from skeleton.conf.dev_apps import refuse_dev_apps

    refuse_dev_apps(base)
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = base["DEBUG"]
    from skeleton.conf.base import database_config

    # The owner credential is transient: environment only, never the instance store.
    database = database_config(env, "MIGRATION_DATABASE_URL", conn_max_age=0, pooler=False)  # Owner: always direct.
    DATABASES = {"default": database} if database else {}
    # Migrations do not authenticate or contact IdPs; runtime settings own provider configuration.
    SOCIALACCOUNT_PROVIDERS = {}

    from skeleton.deployment import migration_archive_configs

    archive_configs, archive_modules = migration_archive_configs(base["SKELETON_DEPLOYMENT_STATE"])
    MIGRATION_MODULES = {**base.get("MIGRATION_MODULES", {}), **archive_modules}
    INSTALLED_APPS = [*base["INSTALLED_APPS"], *archive_configs]
    result = {key: value for key, value in locals().items() if key.isupper()}
    return result


def test_settings(base):
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = base["DEBUG"]
    DEBUG = True
    SKELETON_FILES_DIRECTORY_LOCATIONS = True  # Directory storage locations, never in production (#704).
    from skeleton.conf.base import database_config

    # The suite runs on PostgreSQL with the runtime role (#145); tools/dev_postgres.py provides one.
    database = database_config(env, "TEST_DATABASE_URL", conn_max_age=0)
    DATABASES = {"default": database} if database else {}
    MAILERS = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}
    SKELETON_METRICS_QUEUE_TTL_S = 0  # The suite always reads the queue.
    import atexit
    import shutil
    import tempfile

    files_root = tempfile.mkdtemp(prefix="skeleton-files-")
    # One directory per process importing these settings (pytest, manage.py, mypy): removed on exit (#333).
    atexit.register(shutil.rmtree, files_root, ignore_errors=True)
    STORAGES = {
        **base["STORAGES"],
        "skeleton_files": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": files_root, "base_url": None},
        },
    }
    # Same algorithm and hash format as production with a token work factor: the production
    # iterations cost a third of a second per fixture password.
    PASSWORD_HASHERS = ["skeleton.testing.hashers.FastPBKDF2PasswordHasher"]
    from skeleton.accounts.providers import load_provider_config

    SKELETON_PROVIDER_CONFIGURATION = load_provider_config(env("SSO_PROVIDER_CONFIG_PATH", default=None), debug=DEBUG)
    SOCIALACCOUNT_PROVIDERS = SKELETON_PROVIDER_CONFIGURATION.settings
    result = {key: value for key, value in locals().items() if key.isupper()}
    result.update(_apply_dev_apps(base))
    return result


def build_settings(base):
    from skeleton.conf.dev_apps import refuse_dev_apps

    refuse_dev_apps(base)
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = base["DEBUG"]
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
        "skeleton_files": base["STORAGES"]["skeleton_files"],
    }
    SOCIALACCOUNT_PROVIDERS = {}
    # No database by design (static collection and the agent's static checks of a release, #652):
    # E025 accepts the missing DATABASE_URL here as it does in the setup.
    SKELETON_BUILD_PROFILE = True
    result = {key: value for key, value in locals().items() if key.isupper()}
    return result


def setup_settings(base):
    """First-access setup (#146): no database, signed-cookie session, only /setup/ and health.

    The session key is derived from the instance master key (stable across workers and
    restarts, never stored); the single-use token is issued here, at process start.
    """
    import hashlib
    import hmac

    from skeleton.conf.dev_apps import refuse_dev_apps
    from skeleton.instance import crypto
    from skeleton.instance.writer import open_store
    from skeleton.setup.tokens import issue_token

    refuse_dev_apps(base)
    env = base["env"]
    BASE_DIR = base["BASE_DIR"]
    DEBUG = env.bool("DJANGO_DEBUG", default=False)
    SKELETON_SETUP_MODE = True
    # The profile the setup replaces (set by select_settings_module). Every target but the
    # development and test profiles, or an unknown one, gets the production rules: shared Redis
    # cache and SMTP email, which production_settings refuses to start without (#457, #463).
    from skeleton.setup.mode import PRODUCTION_SETTINGS, SETUP_TARGET_ENV, target_is_strict

    SKELETON_SETUP_TARGET = env(SETUP_TARGET_ENV, default="") or PRODUCTION_SETTINGS
    SKELETON_SETUP_PRODUCTION = target_is_strict(SKELETON_SETUP_TARGET)
    store, key_path = open_store(BASE_DIR)
    crypto.load_key(key_path, create=True)
    SECRET_KEY = hmac.new(key_path.read_bytes().strip(), b"skeleton-setup-session", hashlib.sha256).hexdigest()
    issue_token(store)
    DATABASES = {}
    ALLOWED_HOSTS = env.list(
        "SKELETON_SETUP_ALLOWED_HOSTS", default=env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
    )
    ROOT_URLCONF = "skeleton.setup.urls"
    SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Strict"
    # Two hours of inactivity, renewed by every request: a long migration does not end the session (#466).
    SESSION_COOKIE_AGE = 2 * 3600
    SESSION_SAVE_EVERY_REQUEST = True
    SESSION_COOKIE_SECURE = env.bool("SKELETON_SETUP_SECURE_COOKIES", default=not DEBUG)
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
    CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])
    # Behind a TLS-terminating proxy the setup sees http:// and refuses the browser's https Origin;
    # the instance's own trust_proxy is only stored by the setup itself. The operator states it
    # explicitly, and only when the proxy replaces any X-Forwarded-Proto sent from outside (#442).
    if env.bool("SKELETON_SETUP_TRUST_PROXY", default=env.bool("DJANGO_TRUST_PROXY", default=False)):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    MESSAGE_STORAGE = "django.contrib.messages.storage.cookie.CookieStorage"
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "setup"}}
    MIDDLEWARE = [
        "django.middleware.security.SecurityMiddleware",
        "django.middleware.csp.ContentSecurityPolicyMiddleware",
        "whitenoise.middleware.WhiteNoiseMiddleware",
        "skeleton.common.health.HealthProbeMiddleware",
        "skeleton.setup.middleware.SetupOnlyMiddleware",
        "django.middleware.clickjacking.XFrameOptionsMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        # Lazy anonymous user (the setup session never holds one); allauth refuses to load without
        # its middleware, which then finds nothing to do.
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "allauth.account.middleware.AccountMiddleware",
    ]
    X_FRAME_OPTIONS = "DENY"
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SOCIALACCOUNT_PROVIDERS = {}
    result = {key: value for key, value in locals().items() if key.isupper()}
    return result
