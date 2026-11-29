"""``migrate_atomic`` (#1000): a failure in any pending migration leaves the database as it was.

The migrations run as the owner (the role that migrates); the test adds its own pending migrations
on top of ``sk_flows`` for the run, and every case fails, so nothing of them outlives the test. The
0009 of 0.11.0 over real submissions is in ``test_flow_submission_migration.py``.
"""

from contextlib import contextmanager

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections, migrations
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import ConnectionHandler

from tests.conftest import _disposable_pair, _postgres_config

APP = "sk_flows"


@contextmanager
def owner_connection():
    alias = "test_migration_owner"
    connections.databases[alias] = ConnectionHandler({"default": _postgres_config(_disposable_pair().owner)}).settings[
        "default"
    ]
    try:
        yield connections[alias]
    finally:
        connections[alias].close()
        del connections[alias]


def pending(monkeypatch, *steps):
    """``steps`` (name, operations, atomic) become pending migrations after the leaf of sk_flows."""
    build_graph = MigrationLoader.build_graph

    def with_steps(loader):
        build_graph(loader)
        parent = max(name for label, name in loader.graph.leaf_nodes() if label == APP)
        for name, operations, atomic in steps:
            migration = migrations.Migration(name, APP)
            migration.dependencies, migration.operations, migration.atomic = [(APP, parent)], list(operations), atomic
            loader.graph.add_node((APP, name), migration)
            loader.graph.add_dependency(migration, (APP, name), (APP, parent))
            parent = name

    monkeypatch.setattr(MigrationLoader, "build_graph", with_steps)


def migrate_atomic(connection):
    call_command("migrate_atomic", database=connection.alias, interactive=False, skip_checks=True, verbosity=0)


def state(connection):
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('test_atomic_parent'), to_regclass('test_atomic_child')")
        tables = cursor.fetchone()
    return sorted(MigrationRecorder(connection).applied_migrations()), tables


def test_the_third_of_three_migrations_failing_leaves_nothing_applied(skeleton_db, monkeypatch):
    pending(
        monkeypatch,
        (
            "9001_first",
            [
                migrations.RunSQL(
                    "SET LOCAL skeleton.system = 'on';"
                    "CREATE TABLE test_atomic_parent (id int PRIMARY KEY);"
                    "CREATE TABLE test_atomic_child (id int,"
                    " parent int REFERENCES test_atomic_parent DEFERRABLE INITIALLY DEFERRED);"
                    "INSERT INTO test_atomic_parent VALUES (1);"
                    "INSERT INTO test_atomic_child VALUES (1, 1);"
                )
            ],
            True,
        ),
        (
            "9002_second",
            [
                # Neither the system context of the first nor its pending constraint checks reach here.
                migrations.RunSQL(
                    "DO $$ BEGIN IF current_setting('skeleton.system', true) = 'on' THEN"
                    " RAISE EXCEPTION 'skeleton.system leaked'; END IF; END $$;"
                    # The run holds the migration lock a new primary of a cluster checks (#1001).
                    "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
                    " AND pid = pg_backend_pid() AND classid = 1936416621 AND objid = 1768387169) THEN"
                    " RAISE EXCEPTION 'no migration lock'; END IF; END $$;"
                    "ALTER TABLE test_atomic_child ADD COLUMN extra int;"
                )
            ],
            True,
        ),
        ("9003_third", [migrations.RunSQL("SELECT 1 / 0")], True),
    )
    with owner_connection() as connection:
        before = state(connection)
        with pytest.raises(Exception, match="division by zero"):
            migrate_atomic(connection)
        assert state(connection) == before
        assert before[1] == (None, None)


def test_a_non_atomic_pending_migration_is_refused_before_any_change(skeleton_db, monkeypatch):
    pending(
        monkeypatch,
        ("9001_first", [migrations.RunSQL("CREATE TABLE test_atomic_parent (id int PRIMARY KEY)")], True),
        ("9002_concurrent", [migrations.RunSQL("SELECT 1")], False),
    )
    with owner_connection() as connection:
        before = state(connection)
        with pytest.raises(CommandError, match="non_atomic_migration: sk_flows.9002_concurrent"):
            migrate_atomic(connection)
        assert state(connection) == before
