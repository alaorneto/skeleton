"""The distributed skeleton_db in a project outside this repository (#573, #1340).

A scratch project whose conftest only imports ``skeleton.testing.database.skeleton_db`` runs its
own pytest on the host settings of the wheel, against this worker's disposable database (the
subprocess inherits the selected worker database), twice: the first run migrates once, recreates
the schema for its first test and reuses it for the others; the second reads the template from
the cache the first one stored and never migrates. The outer test holds ``skeleton_db`` so
nothing else uses the database meanwhile; the next test restores the core template.
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CONFTEST = """
from skeleton.testing.database import skeleton_db  # noqa: F401
"""
TESTS = """
import os

import pytest

from skeleton.testing import database


def _fresh_then_write(email):
    from django.db import connection

    from skeleton.accounts.models import User
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.context import system_context

    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user")
        assert cursor.fetchone() == ("skeleton_runtime",)
    with system_context(reason="test:distributed-fixture"):
        assert not User.objects.exists(), "the schema of the previous test survived"
        create_identity(email=email)


@pytest.mark.parametrize("index", range(3))
def test_each_test_starts_from_a_fresh_schema(skeleton_db, index):
    _fresh_then_write(f"person{index}@distributed.example.test")


def test_the_process_built_its_schemas_as_expected(skeleton_db):
    stats = database.SCHEMA_STATS
    if not (database.pg_dump_executable() and database.template_enabled()):
        assert (stats["migrate"], stats["restore"]) == (4, 0)
        return
    migrated, cached = (int(value) for value in os.environ["OUTSIDE_EXPECTED"].split(","))
    assert (stats["migrate"], stats["cached"], stats["restore"], stats["reuse"]) == (migrated, cached, 1, 3)
"""


def test_an_outside_project_migrates_once_reuses_the_schema_and_caches_the_template(skeleton_db, tmp_path):
    from django.db import connections

    from skeleton.testing.database import disposable_database_pair

    pair = disposable_database_pair()
    (tmp_path / "conftest.py").write_text(textwrap.dedent(CONFTEST), encoding="utf-8")
    (tmp_path / "test_outside.py").write_text(textwrap.dedent(TESTS), encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nDJANGO_SETTINGS_MODULE = skeleton.testing.host.settings\n")
    environment = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "SKELETON_PROJECT_ROOT": str(tmp_path),
        "TEST_DATABASE_URL": pair.runtime,
        "TEST_MIGRATION_DATABASE_URL": pair.owner,
    }
    for name in (
        "DJANGO_SETTINGS_MODULE",
        "SKELETON_DEPLOYMENT_INVENTORY",
        "SKELETON_DEV_APPS",
        "SKELETON_TEST_SCHEMA_REUSE",
    ):
        environment.pop(name, None)
    # A cache of its own, empty at the start: the first run builds the template, the second reads it.
    environment["SKELETON_TEST_TEMPLATE_CACHE"] = str(tmp_path / "template-cache")
    connections.close_all()  # The subprocess recreates the schema: hold no connection to it.
    summaries = []
    for expected in ("1,0", "0,1"):
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist"]
            + ["-p", "skeleton.testing.database", str(tmp_path)],
            cwd=tmp_path,
            env={**environment, "OUTSIDE_EXPECTED": expected},
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "4 passed" in completed.stdout
        summaries += [line for line in completed.stdout.splitlines() if line.startswith("skeleton_db schemas:")]
    assert summaries == [
        "skeleton_db schemas: 1 migrated, 0 from the template cache, 1 recreated, 3 reused",
        "skeleton_db schemas: 0 migrated, 1 from the template cache, 1 recreated, 3 reused",
    ]
