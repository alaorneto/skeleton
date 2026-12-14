"""Destructive integration setup is restricted to an explicitly disposable database."""

from pathlib import Path

# The barriers of a destructive reset (#334), the worker databases and the schema template
# (#573), the cache of the template between runs (#350) and the reuse of the schema between
# tests (#760) live in the wheel, for derived projects (#1340); the core suite re-exports them.
# Only the source trees of its cache key are the suite's own.
from skeleton.testing.database import (  # noqa: F401 - re-exported for the core suite
    _CREATE_SCHEMA,
    _LOCK_ADVICE,
    _SELECTED_ENV,
    LOCKS_PER_RESTORE,
    OWNER_ENV,
    PG_DUMP_ENV,
    RUNTIME_ENV,
    SUFFIX,
    TEMPLATE_DISABLE_ENV,
    WORKER_ENV,
    DatabasePair,
    SchemaTemplate,
    _canonical_checks,
    _canonical_indexes,
    _create_empty_schema,
    _fingerprint,
    _identity,
    _owner_connection,
    _pg_dump_command,
    _verify_owner,
    disposable_database_pair,
    dump_schema,
    lock_table_shortfall,
    missing_worker_databases,
    prepare_dump,
    reset_schema,
    restore_schema,
    schema_fingerprint,
    select_worker_database,
    template_enabled,
    worker_database_name,
    worker_database_url,
    worker_database_urls,
)
from skeleton.testing.schema import (  # noqa: F401 - re-exported for the core suite
    _BUILD_LOCK_POLL,
    _OTHER_TEMPLATE,
    _REUSE,
    _REUSE_FLAGS,
    _REUSE_REFUSALS,
    _REUSE_SIZES,
    _REUSE_STABLE,
    _REUSE_TABLES,
    _REUSE_UNSUPPORTED,
    _REUSE_VOLATILE,
    _STABLE_CATALOGS,
    _VOLATILE_CATALOGS,
    BUILD_LOCK_TIMEOUT,
    CACHE_ENTRIES_KEPT,
    CACHE_ENV,
    CACHE_FORMAT,
    REUSE_ENV,
    REUSE_LOCK_TIMEOUT,
    REUSE_VERIFY_DEFAULT,
    REUSE_VERIFY_ENV,
    SchemaReuse,
    _close_schema_reuse,
    _forget_schema_reuse,
    _try_lock,
    _unlock,
    begin_schema_reuse,
    current_schema_reuse,
    end_schema_reuse,
    load_cached_template,
    pg_dump_version,
    reuse_schema,
    rows_outside_template,
    save_cached_template,
    schema_reuse_enabled,
    schema_reuse_obstacles,
    schema_reuse_refusals,
    schema_reuse_verify_every,
    schema_summary,
    server_version,
    template_build_lock,
    template_schema,
)
from skeleton.testing.schema import template_cache_dir as _template_cache_dir
from skeleton.testing.schema import template_cache_key as _template_cache_key

ROOT = Path(__file__).resolve().parents[1]
# Code and data that migrations, post_migrate handlers, specs and settings are made of. Broad on
# purpose: an edit outside tests/ costs one migrate, a missed input would cost a wrong schema.
_KEY_TREES = ("skeleton", "config", "applications", "examples")
_KEY_FILES = ("tools/integration_database.py", "tests/conftest.py")


def template_cache_dir(environment=None):
    """Directory of the cache of the core suite, or None when ``SKELETON_TEST_TEMPLATE_CACHE=0`` disables it."""
    return _template_cache_dir(ROOT / "var" / "test-template-cache", environment)


def key_sources(root=None):
    """The trees and files of the checkout that shape the schema of the core suite."""
    root = ROOT if root is None else Path(root)
    return [root / tree for tree in _KEY_TREES] + [root / name for name in _KEY_FILES]


def template_cache_key(*, environment=None, root=None, **inputs):
    """Hash of every input that shapes the migrated schema of the core suite.

    ``inputs`` are the kit's: ``server_version``, ``pg_dump_version``, ``installed_apps`` and
    ``migration_modules``; the sources are the trees of the checkout at ``root``.
    """
    root = ROOT if root is None else Path(root)
    return _template_cache_key(sources=key_sources(root), root=root, environment=environment, **inputs)
