"""The migrations over a copy of the production data, before any maintenance (#1010).

The commands are recorded, not run: what each one receives (above all, that the migrate and the
schema check point only at the sibling database) and that the sibling is emptied after a failure
too. A rehearsal against two real databases needs a sibling made by the administrator with
bootstrap.sql (docs/deployment.md), which the CI does not have.
"""

import os
from pathlib import Path

import pytest

from deployment_agent import planning
from deployment_agent.backends import Backend
from deployment_agent.storage import AgentError

pytestmark = pytest.mark.posix  # The private file of the sibling (0600), as the agent requires.

PRODUCTION = "postgres://skeleton_owner:p@db.example.test:5432/skeleton"
SIBLING = "postgres://skeleton_owner:p@db.example.test:5432/skeleton_rehearsal"
RUNTIME = "postgres://skeleton_runtime:r@db.example.test:5432/skeleton_rehearsal"


class Config(dict):
    def environment(self, profile, release):
        base = {"PATH": "/usr/bin", "DATABASE_URL": PRODUCTION.replace("owner", "runtime")}
        return {**base, "MIGRATION_DATABASE_URL": PRODUCTION} if profile == "migration" else base


class Store:
    def __init__(self, root):
        self.root = root


class Recording(Backend):
    def __init__(self, tmp_path, *, values=None, fail=None):
        env_file = tmp_path / "rehearsal.env"
        lines = (
            values
            if values is not None
            else {"REHEARSAL_DATABASE_URL": SIBLING, "REHEARSAL_RUNTIME_DATABASE_URL": RUNTIME}
        )
        env_file.write_text("".join(f"{key}={value}\n" for key, value in lines.items()))
        os.chmod(env_file, 0o600)
        super().__init__(Config(storage_root=str(tmp_path), rehearsal_env_file=str(env_file)), Store(tmp_path))
        self.calls, self.fail = [], fail

    def run(self, arguments, *, env=None, cwd=None, code="command_failed"):
        self.calls.append((code, [str(argument) for argument in arguments], env or {}))
        if code == "rehearsal_dump_failed":
            Path(arguments[-1]).write_bytes(b"PGDMP" + b"x" * 95)
        if code == self.fail:
            raise AgentError(code, 409)

    def restore_dump(self, database, env, *, code):
        self.calls.append((code, [str(database)], env))


def by_code(backend):
    return {code: (arguments, env) for code, arguments, env in backend.calls}


def test_the_migrate_and_the_check_point_only_at_the_sibling(tmp_path):
    backend = Recording(tmp_path)
    result = backend.rehearse(tmp_path / "release", tmp_path / "source", atomic=True)
    assert result["state"] == "passed" and result["dump_bytes"] == 100
    calls = by_code(backend)
    assert calls["rehearsal_dump_failed"][1]["PGDATABASE"] == "skeleton"  # The dump reads production.
    assert calls["rehearsal_restore_failed"][1]["PGDATABASE"] == "skeleton_rehearsal"
    arguments, env = calls["rehearsal_migration_failed"]
    assert arguments[-2:] == ["migrate_atomic", "--noinput"]
    assert (env["MIGRATION_DATABASE_URL"], env["DATABASE_URL"]) == (SIBLING, RUNTIME)
    arguments, env = calls["rehearsal_schema_failed"]
    assert arguments[-1] == "check_skeleton_schema" and env["DATABASE_URL"] == RUNTIME
    assert "MIGRATION_DATABASE_URL" not in env
    assert [code for code, _, _ in backend.calls][-1] == "rehearsal_cleanup_failed"
    assert not list((tmp_path / "probe").glob("rehearsal-*.dump"))  # The copy never stays.


def test_a_migration_that_fails_still_empties_the_sibling(tmp_path):
    backend = Recording(tmp_path, fail="rehearsal_migration_failed")
    with pytest.raises(AgentError, match="rehearsal_migration_failed"):
        backend.rehearse(tmp_path / "release", tmp_path / "source", atomic=False)
    codes = [code for code, _, _ in backend.calls]
    assert codes[-1] == "rehearsal_cleanup_failed" and "rehearsal_schema_failed" not in codes
    assert by_code(backend)["rehearsal_migration_failed"][0][-2:] == ["migrate", "--noinput"]
    assert by_code(backend)["rehearsal_cleanup_failed"][1]["PGDATABASE"] == "skeleton_rehearsal"


@pytest.mark.parametrize(
    ("values", "code"),
    [
        ({"REHEARSAL_DATABASE_URL": SIBLING}, "invalid_rehearsal_configuration"),
        (
            {"REHEARSAL_DATABASE_URL": PRODUCTION, "REHEARSAL_RUNTIME_DATABASE_URL": RUNTIME},
            "rehearsal_database_is_production",
        ),
    ],
)
def test_the_sibling_is_never_the_production_database(tmp_path, values, code):
    with pytest.raises(AgentError, match=code):
        Recording(tmp_path, values=values).rehearse(tmp_path / "release", tmp_path / "source", atomic=True)


class Service:
    def __init__(self, config, backend=None):
        self.config, self.backend = config, backend


def test_the_plan_says_why_there_was_no_rehearsal_or_how_it_went(tmp_path, subtests):
    calls = []

    class Backend:
        def rehearse(self, release, source, *, atomic):
            calls.append(atomic)
            return {"state": "passed", "duration_s": 1.0, "dump_bytes": 10}

    configured = {"rehearsal_env_file": "/x/rehearsal.env", "rehearsal_max_bytes": 1000}
    one = [{"app_label": "a", "name": "0002"}]
    cases = {
        "not configured": ({}, {"migrations": one}, {"state": "not_configured"}),
        "no migration": (configured, {"migrations": []}, {"state": "not_needed"}),
        "too large": (
            configured,
            {"migrations": one, "preflight": {"table_bytes": 5000}},
            {"state": "skipped", "reason": "too_large", "table_bytes": 5000},
        ),
        "rehearsed in one transaction": (
            configured,
            {"migrations": one, "preflight": {"table_bytes": 10}, "migration_mode": "atomic"},
            {"state": "passed", "duration_s": 1.0, "dump_bytes": 10},
        ),
    }
    for case, (config, plan, expected) in cases.items():
        with subtests.test(case=case):
            assert planning.rehearsal(Service(config, Backend()), tmp_path, tmp_path, plan) == expected
    assert calls == [True]
