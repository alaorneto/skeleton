import importlib
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import override_settings

from skeleton.common.migration_operations import (
    InstallRecordInfrastructure,
    build_infrastructure_specification,
    infrastructure_names,
)
from skeleton.system.registry import get_spec

pytestmark = pytest.mark.needs_example_app


def _notes_frozen_operation():
    from skeleton.system.checks import frozen_operations

    return frozen_operations(from_migrations=True)[0]["example_notes.note"]


def test_generated_specification_matches_frozen_notes_migration():
    spec = get_spec("example_notes.note")
    assert build_infrastructure_specification(spec.model, spec) == _notes_frozen_operation().specification


def test_command_reports_nothing_for_notes():
    out = StringIO()
    call_command("record_infrastructure", "example_notes", stdout=out)
    assert out.getvalue().strip() == "No pending record infrastructure for example_notes."


def test_command_rejects_unknown_app_and_core_write():
    with pytest.raises(CommandError, match="Unknown app label"):
        call_command("record_infrastructure", "missing_app")
    # Core infrastructure is complete; nothing to write and therefore no error.
    call_command("record_infrastructure", "sk_tenancy", "--write", stdout=StringIO())


def test_write_creates_new_valid_migration_for_model_without_infrastructure(
    skeleton_db, owner_schema_editor, tmp_path, monkeypatch
):
    package = tmp_path / "sk_record_infra_probe"
    package.mkdir()
    (package / "__init__.py").write_text("")
    # Same schema as the Notes migration, but without its infrastructure operation; the global
    # category catalog (#576) keeps its own frozen infrastructure, so only the note is missing. The
    # column provider_token (#1341) comes in too, so the model has no pending change.
    initial = package / "0001_initial.py"
    initial.write_text(
        "from importlib import import_module\n"
        "from django.db import migrations\n"
        "from skeleton.common.migration_operations import InstallRecordInfrastructure\n"
        "_original = import_module('examples.notes.migrations.0001_initial').Migration\n"
        "_catalog = import_module('examples.notes.migrations.0003_note_category').Migration\n"
        "_token = import_module('examples.notes.migrations.0006_provider_token').Migration\n"
        "class Migration(migrations.Migration):\n"
        "    initial = True\n"
        "    dependencies = _original.dependencies\n"
        "    operations = [\n"
        "        *(op for op in _original.operations if not isinstance(op, InstallRecordInfrastructure)),\n"
        "        *_catalog.operations,\n"
        "        *_token.operations,\n"
        "    ]\n"
    )
    original_initial = initial.read_bytes()
    monkeypatch.syspath_prepend(str(tmp_path))
    importlib.invalidate_caches()
    with override_settings(MIGRATION_MODULES={"example_notes": "sk_record_infra_probe"}):
        out = StringIO()
        call_command("record_infrastructure", "example_notes", stdout=out)
        assert out.getvalue().strip().splitlines() == [
            "example_notes.note: missing",
            "example_notes.notecategory: guard_version",
        ]
        assert sorted(path.name for path in package.glob("0*.py")) == ["0001_initial.py"]

        call_command("record_infrastructure", "example_notes", "--write", stdout=StringIO())
        assert initial.read_bytes() == original_initial
        created = package / "0002_record_infrastructure.py"
        assert created.exists()

        loader = MigrationLoader(None)
        migration = loader.disk_migrations[("example_notes", "0002_record_infrastructure")]
        assert sorted(migration.dependencies) == [
            ("example_notes", "0001_initial"),
            ("sk_audit", "0002_record_infrastructure"),
            ("sk_system", "0025_require_pg_trgm"),
        ]
        note_op, vector, fragment, category_op = migration.operations
        assert type(vector).__name__ == "InstallSearchIndex"
        assert type(fragment).__name__ == "InstallSearchFragmentIndex"
        assert vector.fields == fragment.fields == ("code", "title")
        assert isinstance(note_op, InstallRecordInfrastructure)
        assert isinstance(category_op, InstallRecordInfrastructure)
        assert (note_op.app_label, note_op.model_name) == ("example_notes", "note")
        assert (category_op.app_label, category_op.model_name) == ("example_notes", "notecategory")
        assert note_op.specification == _notes_frozen_operation().specification
        assert category_op.guard_version() == 2
        # A table without frozen infrastructure has nothing to replace; one that has it is replaced,
        # so undoing the migration reinstalls the previous specification (#1224).
        assert note_op.replaces is None
        assert category_op.replaces is not None and category_op.replaces.get("guard_version", 1) == 1
        operation = note_op
        # Applied with historical states on the real PostgreSQL schema (as the owner, the role
        # that migrates), it reinstalls the exact triggers.
        before = loader.project_state(("example_notes", "0001_initial"))
        after = loader.project_state(("example_notes", "0002_record_infrastructure"))
        table = after.apps.get_model("example_notes", "note")._meta.db_table
        names = set(infrastructure_names(table))
        triggers = (
            "SELECT t.tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='skeleton' AND c.relname=%s "
            "AND NOT t.tgisinternal"
        )
        with connection.cursor() as cursor:
            cursor.execute(triggers, [table])
            original = dict(cursor.fetchall())
        assert set(original) == names
        with owner_schema_editor() as editor:
            for name in names:
                editor.execute(f"DROP TRIGGER {editor.quote_name(name)} ON skeleton.{editor.quote_name(table)}")
        with connection.cursor() as cursor:
            cursor.execute(triggers, [table])
            assert cursor.fetchall() == []
        with owner_schema_editor() as editor:
            operation.database_forwards("example_notes", editor, before, after)
        with connection.cursor() as cursor:
            cursor.execute(triggers, [table])
            assert dict(cursor.fetchall()) == original

        out = StringIO()
        call_command("record_infrastructure", "example_notes", stdout=out)
        assert out.getvalue().strip() == "No pending record infrastructure for example_notes."
        call_command("record_infrastructure", "example_notes", "--write", stdout=StringIO())
        assert sorted(path.name for path in package.glob("0*.py")) == [
            "0001_initial.py",
            "0002_record_infrastructure.py",
        ]
