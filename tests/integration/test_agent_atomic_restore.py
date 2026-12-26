"""PostgreSQL integration test for atomic single-transaction restore (#920)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
import pytest

from deployment_agent.backends import Backend
from deployment_agent.storage import AgentError

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
PG_DUMP = os.environ.get("SKELETON_TEST_PG_DUMP", "") or (shutil.which("pg_dump") or "")
PG_BIN = Path(PG_DUMP).parent if PG_DUMP else None
PG_RESTORE = str(PG_BIN / ("pg_restore.exe" if os.name == "nt" else "pg_restore")) if PG_BIN else ""
PSQL = str(PG_BIN / ("psql.exe" if os.name == "nt" else "psql")) if PG_BIN else ""

pytestmark = pytest.mark.skipif(
    not (OWNER and PG_DUMP and Path(PG_RESTORE).is_file() and Path(PSQL).is_file()),
    reason="PostgreSQL owner URL and pg_dump/pg_restore/psql binaries are required.",
)


class _DummyStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "backups").mkdir(parents=True, exist_ok=True)
        (root / "probe").mkdir(parents=True, exist_ok=True)


class _DummyConfig(dict):
    def environment(self, profile: str, release: object) -> dict[str, str]:
        return {"MIGRATION_DATABASE_URL": OWNER}


def test_atomic_restore_rolls_back_on_error_and_restores_cleanly(tmp_path):
    store = _DummyStore(tmp_path / "state")
    config = _DummyConfig(
        storage_root=str(store.root),
        operator_path=os.environ.get("PATH", "/usr/bin:/bin"),
        pg_dump=PG_DUMP,
        pg_restore=PG_RESTORE,
        psql=PSQL,
    )
    backend = Backend(config, store)  # type: ignore[arg-type]
    if os.name == "nt":
        real_op_env = backend.operator_env
        backend.operator_env = lambda: {  # type: ignore[method-assign]
            **real_op_env(),
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        }

    # Seed schema skeleton with a simple table.
    with psycopg.connect(OWNER, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS skeleton CASCADE")
        conn.execute("CREATE SCHEMA skeleton")
        conn.execute("CREATE TABLE skeleton.k6_probe (id integer PRIMARY KEY, label text NOT NULL)")
        conn.execute("INSERT INTO skeleton.k6_probe (id, label) VALUES (1, 'before')")

    # Create a real custom-format dump via Backend.backup().
    backup_json = Path(backend.backup(tmp_path / "rel", "op-k6"))
    metadata = json.loads(backup_json.read_text(encoding="utf-8"))

    # Mutate schema after backup (simulate a failed migration adding a new table and modifying data).
    with psycopg.connect(OWNER, autocommit=True) as conn:
        conn.execute("CREATE TABLE skeleton.k6_after (id integer PRIMARY KEY)")
        conn.execute("CREATE FUNCTION skeleton.k6_after_fn(integer) RETURNS integer LANGUAGE sql AS 'SELECT $1'")
        conn.execute("CREATE TYPE skeleton.k6_after_kind AS ENUM ('a')")
        conn.execute("CREATE SEQUENCE skeleton.k6_after_seq")
        conn.execute("UPDATE skeleton.k6_probe SET label = 'mutated' WHERE id = 1")
        schema_oid = conn.execute("SELECT 'skeleton'::regnamespace::oid").fetchone()

    # Case 1: An interrupted/failing restore inside the transaction rolls back DROP SCHEMA too.
    real_run = backend.run

    def inject_bad_sql(arguments, **kwargs):
        real_run(arguments, **kwargs)
        if Path(str(arguments[0])).name.startswith("pg_restore") and "--file" in arguments:
            dump_sql = Path(str(arguments[arguments.index("--file") + 1]))
            with dump_sql.open("ab") as stream:
                stream.write(b"\nSELECT 1 / 0;\n")

    backend.run = inject_bad_sql  # type: ignore[method-assign]
    with pytest.raises(AgentError, match="restore_failed"):
        backend.restore(backup_json, tmp_path / "rel")

    with psycopg.connect(OWNER, autocommit=True) as conn:
        row = conn.execute("SELECT label FROM skeleton.k6_probe WHERE id = 1").fetchone()
        extra = conn.execute("SELECT to_regclass('skeleton.k6_after')").fetchone()
    assert row == ("mutated",)
    assert extra is not None and extra[0] is not None  # Schema was NOT left empty after failure!

    # Case 2: Valid restore atomically drops k6_after and restores 'before'.
    backend.run = real_run  # type: ignore[method-assign]
    backend.restore(backup_json, tmp_path / "rel")

    with psycopg.connect(OWNER, autocommit=True) as conn:
        row = conn.execute("SELECT label FROM skeleton.k6_probe WHERE id = 1").fetchone()
        extra = conn.execute("SELECT to_regclass('skeleton.k6_after')").fetchone()
        later = conn.execute(
            "SELECT to_regprocedure('skeleton.k6_after_fn(integer)'), to_regtype('skeleton.k6_after_kind'), "
            "to_regclass('skeleton.k6_after_seq'), 'skeleton'::regnamespace::oid"
        ).fetchone()
    assert row == ("before",)
    assert extra == (None,)
    # Emptied, never dropped (#989): the owner of the bootstrap cannot CREATE SCHEMA in the database.
    assert later == (None, None, None, schema_oid[0])
    assert Path(metadata["database"]).is_file()
    assert urlsplit(OWNER).scheme.startswith("postgres")
    assert isinstance(subprocess.CompletedProcess, type)


def _backend(tmp_path):
    store = _DummyStore(tmp_path / "state")
    config = _DummyConfig(
        storage_root=str(store.root),
        operator_path=os.environ.get("PATH", "/usr/bin:/bin"),
        pg_dump=PG_DUMP,
        pg_restore=PG_RESTORE,
        psql=PSQL,
    )
    backend = Backend(config, store)  # type: ignore[arg-type]
    if os.name == "nt":
        real_op_env = backend.operator_env
        backend.operator_env = lambda: {  # type: ignore[method-assign]
            **real_op_env(),
            "SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"),
        }
    return backend


def test_the_checks_before_maintenance_read_the_real_database(tmp_path, skeleton_db):
    """#1007: versions, the size of the schema, the locks and a real pg_dump --schema-only by the owner.

    ``skeleton_db`` gives the migrated schema (#1252): the count of relations never depends on
    what another test of the same worker left behind.
    """
    result = _backend(tmp_path).database_checks(tmp_path / "rel")
    assert result["server_major"] >= 13 and result["client_major"] >= result["server_major"]
    assert result["relations"] > 0 and result["lock_capacity"] >= result["locks_needed"]
    assert result["backup_bytes_free"] >= result["backup_bytes_needed"] > 0


def test_the_estimate_covers_the_locks_a_real_restore_holds(tmp_path, skeleton_db):
    """#1542: the locks counted before the maintenance against those of the restore after new migrations.

    The schema of the core, a backup of it and then more tables, as a failed installation leaves
    them. The restore runs for real and says, just before the commit, how many objects it holds.
    """
    backend = _backend(tmp_path)
    before = backend.database_checks(tmp_path / "rel")
    backup = backend.backup(tmp_path / "rel", "op-1542")
    with psycopg.connect(OWNER, autocommit=True) as conn:
        for number in range(40):
            conn.execute(
                f"CREATE TABLE skeleton.l1542_{number} (id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
                "organization_id uuid NOT NULL REFERENCES skeleton.sk_tenancy_organization, "
                "name varchar(80) NOT NULL, detail text NOT NULL CHECK (detail <> ''))"
            )
            conn.execute(f"CREATE INDEX ON skeleton.l1542_{number} (organization_id)")
            conn.execute(f"ALTER TABLE skeleton.l1542_{number} ENABLE ROW LEVEL SECURITY")
            conn.execute(f"CREATE POLICY own ON skeleton.l1542_{number} USING (true)")
    held = tmp_path / "held.txt"
    real_run = backend.run

    def count_locks(arguments, **kwargs):
        real_run(arguments, **kwargs)
        if Path(str(arguments[0])).name.startswith("pg_restore") and "--file" in arguments:
            with Path(str(arguments[arguments.index("--file") + 1])).open("ab") as stream:
                stream.write(
                    f"\n\\o '{held.as_posix()}'\n"
                    "SELECT count(DISTINCT (locktype, relation, classid, objid)) FROM pg_locks "
                    "WHERE pid = pg_backend_pid();\n\\o\n".encode()
                )

    backend.run = count_locks
    backend.restore(backup, tmp_path / "rel")
    locks = int(re.search(r"\d+", held.read_text(encoding="utf-8")).group())
    # Table, key, index and sequence of each new table: what the plan would announce.
    estimate = backend.restore_locks(before["relations"], *_drop_and_create(backend, tmp_path), 40 * 4)
    assert estimate >= locks > 2 * (before["relations"] + 160)  # The count before #1542 was far below.
    assert estimate < 1.3 * locks  # And it does not refuse what would fit.


def _drop_and_create(backend, tmp_path):
    values = backend.capture(
        [PSQL, "-X", "-At", "-F", " ", "-c", backend.DATABASE_QUERY], env=backend.pg_environment("")
    )
    return [int(value) for value in values.decode().split()[-2:]]


def test_the_relations_of_the_migrations_are_those_of_the_database(skeleton_db):
    """#1542: the count from the project state against the schema PostgreSQL really has."""
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    from deployment_agent.probe import added_relations, relations_of

    executor = MigrationExecutor(connection)
    with psycopg.connect(OWNER) as conn:
        real = conn.execute("SELECT count(*) FROM pg_class WHERE relnamespace = 'skeleton'::regnamespace").fetchone()[0]
    counted = relations_of(executor.loader.project_state())
    # What is missing are the indexes and tables of RunSQL, which added_relations counts one by one.
    assert 0.9 * real <= counted <= real
    targets = executor.loader.graph.leaf_nodes()
    assert added_relations(executor, targets) == 0
    # As before the last app of the core was installed: its tables are what the plan adds.
    applied = executor.loader.applied_migrations
    executor.loader.applied_migrations = {key: row for key, row in applied.items() if key[0] != "sk_sequences"}
    assert added_relations(executor, targets) >= 4


def test_a_truncated_backup_is_refused_by_the_full_read(tmp_path):
    """#1007: pg_restore --list reads only the index; the full read of the backup finds a truncated dump."""
    backend = _backend(tmp_path)
    metadata = json.loads(Path(backend.backup(tmp_path / "rel", "op-1007")).read_text(encoding="utf-8"))
    dump = Path(metadata["database"])
    data = dump.read_bytes()
    dump.write_bytes(data[: len(data) // 2])
    with pytest.raises(AgentError, match="backup_invalid"):
        backend.run([PG_RESTORE, "--file", os.devnull, dump], code="backup_invalid")


def test_the_open_sessions_after_the_drain_are_counted_by_the_real_psql(tmp_path):
    """#1007: psql does not interpolate variables in -c; the count runs as real SQL."""

    class Config(_DummyConfig):
        def environment(self, profile, release):
            return {"MIGRATION_DATABASE_URL": OWNER, "DATABASE_URL": OWNER}

    backend = _backend(tmp_path)
    backend.config = Config(backend.config)
    with psycopg.connect(OWNER):  # One more session of the role while it counts.
        assert backend.open_sessions(tmp_path / "rel") >= 1
