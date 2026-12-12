"""Environment checks: PostgreSQL only (E025), shared cache (W029), its prefix (W049/E049), connections (W061)."""

from django.core.checks import Error, Tags, Warning, register

POSTGRESQL_ENGINE = "django.db.backends.postgresql"


@register()
def postgresql_only_checks(app_configs=None, **kwargs):
    """skeleton.E025: every DATABASES alias is PostgreSQL (#144); data never lives in SQLite.

    The instance configuration store is a separate SQLite file read before Django, never an alias.
    """
    from django.conf import settings

    dummy = "django.db.backends.dummy"  # What Django makes of an empty DATABASES.
    # The setup and the build profile run without a database on purpose; every other profile needs one.
    setup = getattr(settings, "SKELETON_SETUP_MODE", False) or getattr(settings, "SKELETON_BUILD_PROFILE", False)
    errors = [
        Error(
            f"DATABASES[{alias!r}] uses {config.get('ENGINE', '')!r}: the data layer is PostgreSQL only.",
            hint="Point DATABASE_URL at PostgreSQL (postgres://...); SQLite is only the instance configuration store.",
            id="skeleton.E025",
        )
        for alias, config in settings.DATABASES.items()
        if config.get("ENGINE") not in (POSTGRESQL_ENGINE, dummy)
    ]
    configured = [config for config in settings.DATABASES.values() if config.get("ENGINE") != dummy]
    if not configured and not setup:
        errors.append(
            Error(
                "No database is configured: DATABASE_URL (PostgreSQL) is required outside the setup.",
                hint="Run the first-access setup, `manage.py instance set database_url ...` or set DATABASE_URL.",
                id="skeleton.E025",
            )
        )
    return errors


@register(Tags.security, deploy=True)
def shared_cache_checks(app_configs=None, **kwargs):
    """skeleton.W029: rate limits (#48) need a cache shared by every worker."""
    from django.conf import settings

    backend = settings.CACHES.get("default", {}).get("BACKEND", "")
    if not settings.DEBUG and backend.endswith(("locmem.LocMemCache", "dummy.DummyCache")):
        return [
            Warning(
                "The default cache is local to each process: token rate limits are per worker, not global.",
                hint="Set CACHE_URL to a shared Redis.",
                id="skeleton.W029",
            )
        ]
    return []


@register(Tags.security, deploy=True)
def cache_prefix_checks(app_configs=None, **kwargs):
    """skeleton.W049/E049: a Redis without KEY_PREFIX collides with any other instance on it (#675)."""
    from django.conf import settings

    cache = settings.CACHES.get("default", {})
    if not cache.get("BACKEND", "").endswith("redis.RedisCache") or cache.get("KEY_PREFIX"):
        return []
    hint = "Set SKELETON_CACHE_KEY_PREFIX (or ?key_prefix= in CACHE_URL) to a name of this instance."
    if getattr(settings, "SKELETON_INSTANCE_MODE", "standalone") == "cluster":
        return [Error("The shared cache has no key prefix in cluster mode.", hint=hint, id="skeleton.E049")]
    return [
        Warning(
            "The shared cache has no key prefix: another instance on it would share keys.",
            hint=hint,
            id="skeleton.W049",
        )
    ]


def multi_host_problems(databases) -> list:
    """skeleton.W050: several hosts without ``target_session_attrs`` may land on a read-only replica (#676)."""
    problems = []
    for alias, config in databases.items():
        if "," in str(config.get("HOST") or "") and not (config.get("OPTIONS") or {}).get("target_session_attrs"):
            problems.append(
                Warning(
                    f"DATABASES[{alias!r}] lists several hosts without target_session_attrs.",
                    hint="Add ?target_session_attrs=read-write to the URL, or a connection may reach a read-only replica.",
                    id="skeleton.W050",
                )
            )
    return problems


@register(deploy=True)
def multi_host_checks(app_configs=None, **kwargs):
    from django.conf import settings

    return multi_host_problems(settings.DATABASES)


def pooler_search_path_problems(alias, cursor) -> list:
    cursor.execute("SHOW search_path")
    path = [item.strip().strip('"') for item in cursor.fetchone()[0].split(",")]
    if path and path[0] == "skeleton":
        return []
    return [
        Error(
            f"DATABASES[{alias!r}] behind a transaction pooler: the role's search_path does not start with skeleton.",
            hint="ALTER ROLE skeleton_runtime SET search_path TO skeleton, public (deploy/postgres/bootstrap.sql).",
            id="skeleton.E050",
        )
    ]


@register("database")
def pooler_checks(app_configs=None, databases=None, **kwargs):
    """skeleton.E050: behind a transaction pooler no startup options go out, so the role needs its search_path."""
    from django.conf import settings
    from django.db import connections

    problems = []
    for alias in databases or ():
        config = settings.DATABASES.get(alias, {})
        if config.get("ENGINE") != POSTGRESQL_ENGINE or not config.get("DISABLE_SERVER_SIDE_CURSORS"):
            continue
        with connections[alias].cursor() as cursor:
            problems.extend(pooler_search_path_problems(alias, cursor))
    return problems


def other_databases(cursor) -> list[str]:
    """The databases of the cluster, besides this one and the templates, the role may connect to."""
    cursor.execute(
        "SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate"
        " AND datname <> current_database() AND has_database_privilege(current_user, datname, 'CONNECT')"
        " ORDER BY datname"
    )
    return [row[0] for row in cursor.fetchall()]


@register("database")
def cluster_isolation_checks(app_configs=None, databases=None, **kwargs):
    """skeleton.W051: one PostgreSQL cluster per instance (#679); the runtime role reaches only its database."""
    from django.conf import settings
    from django.db import connections

    problems = []
    for alias in databases or ():
        if settings.DATABASES.get(alias, {}).get("ENGINE") != POSTGRESQL_ENGINE:
            continue
        with connections[alias].cursor() as cursor:
            reachable = other_databases(cursor)
        if reachable:
            problems.append(
                Warning(
                    f"DATABASES[{alias!r}]: the role may connect to other databases of its cluster: "
                    + ", ".join(reachable)
                    + ".",
                    hint="Run one PostgreSQL cluster per instance and REVOKE CONNECT ON DATABASE <name> FROM PUBLIC "
                    "on the others (deploy/data-server/).",
                    id="skeleton.W051",
                )
            )
    return problems


# Besides the web threads, each node runs the job worker (one connection for the jobs and one that
# listens for enqueued jobs, #1223) and the scheduler (one), and the deployment agent holds one more
# for its lock (#1169).
OTHER_CONNECTIONS_PER_NODE = 3
AGENT_CONNECTIONS = 1


def connection_budget_problems(alias, cursor, environ=None) -> list:
    """skeleton.W061: each web thread is a database connection; ``max_connections`` must fit them (#1169)."""
    try:
        # Imported here: the module reads the environment on import, as Gunicorn's configuration.
        from skeleton.conf.gunicorn import web_concurrency

        workers, threads = web_concurrency(environ)
    except ValueError as error:
        return [Warning(str(error), hint="Fix the variable before starting Gunicorn.", id="skeleton.W061")]
    cursor.execute(
        "SELECT current_setting('max_connections')::int - current_setting('superuser_reserved_connections')::int"
    )
    available = cursor.fetchone()[0]
    needed = workers * threads + OTHER_CONNECTIONS_PER_NODE + AGENT_CONNECTIONS
    if needed <= available:
        return []
    return [
        Warning(
            f"DATABASES[{alias!r}]: {workers} web workers x {threads} threads need {needed} connections on this "
            f"node, more than the {available} PostgreSQL accepts.",
            hint="Lower SKELETON_WEB_WORKERS or SKELETON_WEB_THREADS, or raise max_connections to at least "
            "nodes x (workers x threads + 3) + 1 (docs/deployment.md).",
            id="skeleton.W061",
        )
    ]


@register("database")
def connection_budget_checks(app_configs=None, databases=None, **kwargs):
    from django.conf import settings
    from django.db import connections

    problems = []
    for alias in databases or ():
        if settings.DATABASES.get(alias, {}).get("ENGINE") != POSTGRESQL_ENGINE:
            continue
        with connections[alias].cursor() as cursor:
            problems.extend(connection_budget_problems(alias, cursor))
    return problems
