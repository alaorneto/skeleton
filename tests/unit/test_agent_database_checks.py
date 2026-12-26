"""What would fail the backup, the migrations or the restore, found before any maintenance (#1007).

The database answers through a simulated ``psql`` and ``pg_dump``; the same checks against a real
PostgreSQL are in ``tests/integration/test_agent_atomic_restore.py``.
"""

import os
from collections import namedtuple

import pytest

from deployment_agent.backends import Backend
from deployment_agent.storage import AgentError

Usage = namedtuple("Usage", "total used free")
OWNER = "postgres://skeleton_owner:secret@db.example.test:5432/skeleton"


class Config(dict):
    def environment(self, profile, release):
        return {"MIGRATION_DATABASE_URL": OWNER, "DATABASE_URL": OWNER.replace("owner", "runtime")}


class Store:
    def __init__(self, root):
        self.root = root


class Database(Backend):
    """``psql`` answers the numbers of ``DATABASE_QUERY``; ``pg_dump`` its version.

    By default a schema like the core's, on a PostgreSQL with its own defaults (64 locks, 122 sessions).
    """

    def __init__(self, tmp_path, *, client=18, **config):
        answers = {"server": 160015, "tables": 10_000, "relations": 836, "locks": 64, "sessions": 122}
        answers |= {"drop": 3990, "create": 2079}
        answers.update({name: config.pop(name) for name in tuple(config) if name in answers})
        super().__init__(Config(storage_root=str(tmp_path), **config), Store(tmp_path))
        self.answers = answers
        self.client, self.runs, self.schema_only = client, [], None

    def capture(self, arguments, *, env=None, cwd=None, code="command_failed"):
        if arguments[-1] == "--version":
            return f"pg_dump (PostgreSQL) {self.client}.7\n".encode()
        return (" ".join(str(value) for value in self.answers.values()) + "\n").encode()

    def run(self, arguments, *, env=None, cwd=None, code="command_failed"):
        self.runs.append([str(argument) for argument in arguments])
        if self.schema_only is not None:
            raise AgentError(code, 409)


@pytest.fixture
def free(monkeypatch):
    space = {"free": 10**12}
    monkeypatch.setattr("deployment_agent.backends.shutil.disk_usage", lambda path: Usage(0, 0, space["free"]))
    return space


def test_a_sound_environment_adds_no_refusal_and_says_what_it_read(tmp_path, free):
    backend = Database(tmp_path)
    result = backend.database_checks(tmp_path)
    assert result["server_major"] == 16 and result["client_major"] == 18 and result["warnings"] == []
    assert result["backup_bytes_needed"] == 11_000 and result["backup_bytes_free"] == 10**12
    assert backend.runs == [["/usr/bin/pg_dump", "--schema-only", "--schema=skeleton", "--file", os.devnull]]
    assert "secret" not in repr(result)


@pytest.mark.parametrize(
    ("answers", "space", "code"),
    [
        ({"client": 15}, None, "backup_client_older_than_server"),
        ({"tables": 2_000_000}, 1_000_000, "insufficient_backup_space"),
        ({"relations": 4000, "drop": 19_000, "create": 10_000}, None, "restore_lock_capacity"),
    ],
)
def test_each_condition_that_would_fail_later_refuses_now(tmp_path, free, answers, space, code):
    if space is not None:
        free["free"] = space
    with pytest.raises(AgentError) as refused:
        Database(tmp_path, **answers).database_checks(tmp_path)
    assert (refused.value.code, refused.value.status) == (code, 409)


def test_a_rolling_operation_never_restores_so_the_locks_only_warn(tmp_path, free):
    result = Database(tmp_path).database_checks(tmp_path, 600, restores=False)
    assert result["warnings"] == ["restore_lock_capacity"] and result["locks_needed"] > result["lock_capacity"]


def test_the_restore_is_measured_against_the_schema_the_plan_leaves(tmp_path, free):
    """#1542: today's schema fits in the lock table, and the one after the migrations does not."""
    backend = Database(tmp_path)
    result = backend.database_checks(tmp_path)
    assert (result["lock_capacity"], result["locks_needed"]) == (7808, 6101)
    with pytest.raises(AgentError, match="restore_lock_capacity") as refused:
        backend.database_checks(tmp_path, 600)
    # 600 relations, five locks each: what the refusal shows, and the setting that would do.
    assert refused.value.details == [
        {
            "code": "restore_lock_capacity",
            "setting": "max_locks_per_transaction",
            "required": "9101",
            "found": "7808",
            "suggested": "128",
        }
    ]
    assert Database(tmp_path, locks=128).database_checks(tmp_path, 600)["locks_needed"] == 9101


def test_a_schema_with_more_triggers_and_policies_costs_more_for_each_new_table(tmp_path, free):
    backend = Database(tmp_path, relations=100, drop=1000, create=300, locks=1024)
    assert backend.database_checks(tmp_path, 10)["locks_needed"] == 1000 + 300 + 10 * 10 + 32


def test_an_empty_schema_and_an_external_backup_are_not_refused(tmp_path, free):
    empty = Database(tmp_path, relations=0, drop=0, create=0)
    assert empty.database_checks(tmp_path)["locks_needed"] == 32
    # The agent never restores an external backup: its tool does (#683).
    external = Database(tmp_path, drop=90_000, backup={"mode": "external"})
    assert external.database_checks(tmp_path)["locks_needed"] > 90_000


def test_the_owner_dump_of_the_schema_must_work(tmp_path, free):
    backend = Database(tmp_path)
    backend.schema_only = "fails"
    with pytest.raises(AgentError, match="backup_rehearsal_failed"):
        backend.database_checks(tmp_path)


def test_a_client_newer_than_the_restore_knows_is_a_warning(tmp_path, free):
    assert Database(tmp_path, client=19).database_checks(tmp_path)["warnings"] == ["backup_client_newer_than_known"]


def test_the_recovery_paths_count_in_the_space_of_the_backup(tmp_path, free):
    media = tmp_path / "media"
    media.mkdir()
    (media / "photo.bin").write_bytes(b"x" * 5000)
    result = Database(tmp_path, recovery_paths=[str(media)]).database_checks(tmp_path)
    assert result["backup_bytes_needed"] == 11_000 + 5000


def test_an_external_backup_needs_no_dump_client(tmp_path, free):
    backend = Database(tmp_path, client=9, backup={"mode": "external"})
    result = backend.database_checks(tmp_path)
    assert result["client_major"] is None and backend.runs == []


def test_the_open_sessions_never_fail_the_operation(tmp_path, monkeypatch):
    backend = Database(tmp_path)
    sql = []

    def capture(arguments, *, env=None, cwd=None, code="command_failed"):
        sql.append(arguments[-1])
        return b"2\n"

    backend.capture = capture
    assert backend.open_sessions(tmp_path) == 2
    assert "usename = 'skeleton_runtime'" in sql[-1] and ":'" not in sql[-1]

    def broken(arguments, *, env=None, cwd=None, code="command_failed"):
        raise AgentError(code, 409)

    backend.capture = broken
    assert backend.open_sessions(tmp_path) is None
    monkeypatch.setattr(
        Config, "environment", lambda self, profile, release: {"DATABASE_URL": "postgres://x'%3B--:p@db/skeleton"}
    )
    assert backend.open_sessions(tmp_path) is None  # Not a plain identifier: not counted, never quoted.
