"""Every UPDATE a migration of the core writes to a record table advances the revision (#987).

The record guard refuses an UPDATE that keeps ``revision`` (``NEW.revision = OLD.revision + 1``), also
inside a migration, and a test database is empty when the migrations run: a backfill that forgets the
revision only fails on an installation with data, in the middle of an update.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = sorted(
    path
    for pattern in ("skeleton/**/migrations/*.py", "examples/**/migrations/*.py")
    for path in ROOT.glob(pattern)
    if path.name != "__init__.py"
)
UPDATE = re.compile(
    r"\bUPDATE\s+(?:skeleton\.)?\"?(?P<table>\w+)\"?(?:\s+AS\s+(?P<alias>\w+))?\s+SET\b(?P<rest>.*)", re.S
)
# Operational tables have no revision (OperationalRecord): their UPDATEs need none.
OPERATIONAL = frozenset()


def updates_without_revision(source: str) -> list[str]:
    """The tables of the ``UPDATE ... SET`` statements in string literals that do not set ``revision``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        for statement in node.value.split(";"):
            match = UPDATE.search(statement)
            if match is None or match["table"] in OPERATIONAL:
                continue
            assignments = re.split(r"\b(?:FROM|WHERE|RETURNING)\b", match["rest"], maxsplit=1)[0]
            if not re.search(r"\brevision\s*=", assignments):
                found.append(match["table"])
    return found


def test_migrations_are_found():
    assert any(path.name == "0009_submission_definition_version.py" for path in MIGRATIONS)


def test_every_update_in_a_migration_advances_the_revision():
    offenders = {
        str(path.relative_to(ROOT)): tables
        for path in MIGRATIONS
        if (tables := updates_without_revision(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}


def test_an_update_that_keeps_the_revision_is_reported():
    keeps = 'SQL = ("UPDATE sk_flows_flowsubmission AS s " "SET definition_version = 1 " "WHERE s.sysid = s.sysid;")'
    advances = "SQL = \"UPDATE sk_x SET name = 'a', revision = revision + 1 WHERE true;\""
    assert updates_without_revision(keeps) == ["sk_flows_flowsubmission"]
    assert updates_without_revision(advances) == []
    assert updates_without_revision('DOC = "UPDATE and DELETE remain impossible."') == []
