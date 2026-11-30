"""What the record guards would refuse in a migration, before a release (#1011): E054/W054."""

import json
import shutil
from pathlib import Path

import pytest
from django.db import migrations

from deployment_agent.probe import data_reversibility
from skeleton.system.migration_rules import record_tables_in, scan_file, sql_problems
from skeleton.system.packages import doctor, load_manifest
from skeleton.system.packaging.build import migration_rule_error

ROOT = Path(__file__).resolve().parents[2]
NOTES = ROOT / "examples" / "notes"
TABLES = {"sk_flows_flowsubmission"}


@pytest.mark.parametrize(
    ("sql", "found"),
    [
        ("UPDATE sk_flows_flowsubmission AS s SET definition_version = 1 FROM x WHERE true", "without revision"),
        ("UPDATE skeleton.sk_flows_flowsubmission SET a = 1, revision = revision + 1 WHERE true", None),
        ("UPDATE sk_flows_flowsubmission AS s SET a = 1, revision = s.revision + 1", None),
        ("UPDATE sk_jobs_job SET state = 'dead'", None),  # Not a record table (operational).
        ("DELETE FROM sk_flows_flowsubmission WHERE true", "DELETE from the record table"),
        ("DELETE FROM sk_jobs_job", None),
        ("SET skeleton.system = 'on'", "for the whole session"),
        ("SET SESSION skeleton.source = 'x'", "for the whole session"),
        ("SELECT set_config('skeleton.system', 'on', false)", "for the whole session"),
        ("SET LOCAL skeleton.system = 'on'", None),
        ("SELECT set_config('skeleton.system', 'on', true)", None),
    ],
)
def test_each_sql_rule_finds_what_the_guard_refuses_and_only_that(sql, found):
    problems = sql_problems(sql, TABLES)
    if found is None:
        assert problems == []
    else:
        assert len(problems) == 1 and found in problems[0]


def migration_file(tmp_path, body, name="0002_change.py"):
    path = tmp_path / name
    path.write_text("from django.db import migrations\n\n" + body, encoding="utf-8")
    return path


def test_an_fstring_a_list_and_a_module_constant_are_read(tmp_path):
    path = migration_file(
        tmp_path,
        'TABLE = "x"\n'
        'BACKFILL = "UPDATE sk_flows_flowsubmission SET a = 1"\n'
        "class Migration(migrations.Migration):\n"
        "    operations = [\n"
        '        migrations.RunSQL(f"UPDATE sk_flows_flowsubmission SET a = {TABLE}"),\n'
        '        migrations.RunSQL(["SELECT 1", "DELETE FROM sk_flows_flowsubmission"]),\n'
        "        migrations.RunSQL(BACKFILL),\n"
        "    ]\n",
    )
    violations = scan_file(path, TABLES, relative_to=tmp_path)
    assert [(v.code, v.line, v.path) for v in violations] == [
        ("skeleton.E054", 7, "0002_change.py"),
        ("skeleton.E054", 8, "0002_change.py"),
        ("skeleton.E054", 9, "0002_change.py"),
    ]


def test_run_python_writes_and_dynamic_sql_are_warnings(tmp_path):
    path = migration_file(
        tmp_path,
        "def forwards(apps, schema_editor):\n"
        '    apps.get_model("x", "Y").objects.filter(a=1).update(b=2)\n\n'
        "def harmless(apps, schema_editor):\n"
        "    pass\n\n"
        "class Migration(migrations.Migration):\n"
        "    operations = [\n"
        "        migrations.RunPython(forwards),\n"
        "        migrations.RunPython(harmless),\n"
        "        migrations.RunSQL(build_sql()),\n"
        "    ]\n",
    )
    violations = scan_file(path, TABLES)
    assert [(v.code, v.operation) for v in violations] == [("skeleton.W054", "RunPython"), ("skeleton.W054", "RunSQL")]
    assert all(not v.is_error for v in violations)


def test_an_apps_own_record_tables_come_from_its_infrastructure_operations(tmp_path):
    migration_file(
        tmp_path,
        'OPERATIONAL = {"lifecycle": "operational"}\n'
        "class Migration(migrations.Migration):\n"
        "    operations = [\n"
        '        InstallRecordInfrastructure("demo", "Note", {"scope": "organization"}),\n'
        '        InstallRecordInfrastructure("demo", "queue", OPERATIONAL),\n'
        '        InstallRecordInfrastructure("other", "thing", {}),\n'
        "    ]\n",
        name="0001_initial.py",
    )
    assert record_tables_in(tmp_path, "demo") == {"demo_note"}


def notes_with(tmp_path, sql):
    root = tmp_path / "notes"
    shutil.copytree(NOTES, root, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "migrations" / "0005_backfill.py").write_text(
        "from django.db import migrations\n\n"
        "class Migration(migrations.Migration):\n"
        "    dependencies = [('example_notes', '0004_upgrade_record_guards_v2')]\n"
        f"    operations = [migrations.RunSQL({sql!r})]\n",
        encoding="utf-8",
    )
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["migrations"]["leaves"] = ["0005_backfill"]
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def test_doctor_and_build_refuse_an_app_migration_the_guard_would_refuse(tmp_path):
    root = notes_with(tmp_path, "UPDATE example_notes_note SET title = upper(title)")
    result = doctor(root)
    assert not result["ok"]
    problem = next(item for item in result["problems"] if item["code"] == "skeleton.E054")
    assert (problem["path"], problem["operation"]) == ("migrations/0005_backfill.py", "RunSQL")
    message = migration_rule_error(root, load_manifest(root / "manifest.json"))
    assert message.startswith("skeleton.E054 migrations/0005_backfill.py:5 (RunSQL)")


def test_a_correct_backfill_passes_doctor(tmp_path):
    root = notes_with(tmp_path, "UPDATE example_notes_note SET title = upper(title), revision = revision + 1")
    assert "skeleton.E054" not in [item["code"] for item in doctor(root)["problems"]]
    assert migration_rule_error(root, load_manifest(root / "manifest.json")) is None


def test_the_migrations_of_the_core_pass():
    from skeleton.system.checks.migrations import migration_rule_checks

    assert [message.id for message in migration_rule_checks()] == []


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (migrations.RunSQL("UPDATE x SET a = 1", reverse_sql=migrations.RunSQL.noop), "lost"),
        (migrations.RunSQL("UPDATE x SET a = 1", reverse_sql="UPDATE x SET a = 0"), "depends"),
        (migrations.RunSQL("UPDATE x SET a = 1"), None),  # Irreversible: ``reversible`` says it.
        (migrations.RunPython(print, migrations.RunPython.noop), "lost"),
        (migrations.RemoveField("note", "title"), "lost"),
        (migrations.AddConstraint("note", None), "depends"),
        (migrations.AddField("note", "title", None), None),
    ],
)
def test_the_preview_says_what_undoing_does_to_the_data(operation, expected):
    """The 0009 of 0.11.0 (a backfill whose reverse is a no-op) now shows as not undoable."""
    assert data_reversibility(operation) == expected
