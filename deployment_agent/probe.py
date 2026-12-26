"""Executed only in a verified prepared release, never in the agent/web process."""

import json
import os
import sys
from pathlib import Path
from typing import Any


def data_reversibility(operation: object) -> str | None:
    """What undoing ``operation`` does to the data (#1011): ``lost``, ``depends`` or None (nothing to say).

    ``lost``: the reverse cannot bring the data back (a ``RunSQL`` or ``RunPython`` whose reverse is a
    no-op, a removed field or model). ``depends``: it works or fails by the rows there are (a constraint,
    an altered field, a real reverse SQL or code). The plan shows the first as "cannot be undone".
    """
    from django.db import migrations

    if isinstance(operation, migrations.RunSQL):
        reverse = operation.reverse_sql
        if reverse is None:
            return None  # Not reversible at all: ``reversible`` already says so.
        return "lost" if reverse in (migrations.RunSQL.noop, "", [], ()) else "depends"
    if isinstance(operation, migrations.RunPython):
        if operation.reverse_code is None:
            return None
        return "lost" if operation.reverse_code is migrations.RunPython.noop else "depends"
    if isinstance(operation, (migrations.RemoveField, migrations.DeleteModel)):
        return "lost"
    if isinstance(operation, (migrations.AddConstraint, migrations.AlterField)):
        return "depends"
    return None


def relations_of(state: Any) -> int:
    """How many tables, indexes and sequences PostgreSQL has for the models of a project state (#1542).

    Counted from the fields and options, without rendering the models. What only the database knows
    (an index a ``RunSQL`` creates) is not here: ``added_relations`` allows one for each such operation.
    """
    from django.db import models

    total = 0
    for model in state.models.values():
        options = model.options
        if options.get("proxy") or not options.get("managed", True) or options.get("swapped"):
            continue
        total += 1
        total += len(options.get("indexes") or ()) + len(options.get("unique_together") or ())
        total += sum(1 for item in options.get("constraints") or () if not isinstance(item, models.CheckConstraint))
        for field in model.fields.values():
            if field.many_to_many:
                if getattr(field.remote_field, "through", None) is None:
                    total += 6  # The table, its key and sequence, the pair and one index for each side.
                continue
            if field.primary_key or field.unique or field.db_index:
                # A text column gets a second index for LIKE.
                total += 2 if isinstance(field, (models.CharField, models.TextField)) else 1
            if isinstance(field, models.AutoField):
                total += 1  # The identity sequence.
    return total


def added_relations(executor: Any, targets: Any) -> int:
    """What the pending migrations add to the schema: a failed operation has to drop it (#1542)."""
    from django.db import migrations
    from django.db.migrations.state import ProjectState

    applied = executor.loader.applied_migrations
    state = ProjectState(real_apps=executor.loader.unmigrated_apps)
    pending = []
    for migration, _backwards in executor.migration_plan(targets, clean_start=True):
        if (migration.app_label, migration.name) in applied:
            state = migration.mutate_state(state, preserve=False)
        else:
            pending.append(migration)
    before, unseen = relations_of(state), 0
    for migration in pending:
        state = migration.mutate_state(state, preserve=False)
        for operation in migration.operations:
            custom = not type(operation).__module__.startswith("django.db.migrations.")
            unseen += custom or isinstance(operation, migrations.RunSQL)
    return max(0, relations_of(state) - before) + unseen


def deployment_document() -> str | None:
    """The deployment document of this release's core (#1143), or None for a release made before it."""
    from importlib.resources import files

    document = files("skeleton.system.packaging").joinpath("deployment.json")
    return document.read_text(encoding="utf-8") if document.is_file() else None


def main() -> None:
    import django

    django.setup()
    from django.apps import apps
    from django.core.management import get_commands
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from django.db.migrations.recorder import MigrationRecorder

    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    targets = executor.loader.graph.leaf_nodes()
    inventory = json.loads(Path(os.environ["SKELETON_DEPLOYMENT_INVENTORY"]).read_bytes())
    for entry in inventory.get("apps", []):
        manifest = entry["manifest"]
        expected = sorted(manifest["migrations"]["leaves"])
        actual = sorted(name for label, name in targets if label == manifest["app_label"])
        if expected != actual:
            raise ValueError("migration_leaf_mismatch")
    plan = executor.migration_plan(targets)
    retained_labels = {
        entry["manifest"]["app_label"] for entry in inventory.get("apps", []) if entry["state"] == "schema_retained"
    }
    if any(migration.app_label in retained_labels for migration, _ in plan):
        raise ValueError("retained_migration_not_applied")
    if any(backwards for migration, backwards in plan):
        raise ValueError("backwards_migration_forbidden")
    applied = sorted([list(key) for key in MigrationRecorder(connection).applied_migrations()])
    migrations = []
    for migration, backwards in plan:
        operations = []
        for operation in migration.operations:
            entry = {"type": type(operation).__name__, "reversible": bool(operation.reversible)}
            data = data_reversibility(operation)
            if data is not None:
                entry["data"] = data  # What the reverse does to the rows (#1011).
            operations.append(entry)
        migrations.append(
            {
                "app_label": migration.app_label,
                "name": migration.name,
                "backwards": backwards,
                "atomic": migration.atomic,
                "operations": operations,
            }
        )
    Installation = apps.get_model("sk_system", "AppInstallation")
    Organization = apps.get_model("sk_tenancy", "Organization")
    labels = [entry["manifest"]["app_label"] for entry in inventory.get("apps", [])]
    impact = {
        "organizations": Organization.all_objects.filter(deleted_at__isnull=True).count(),
        "configured_installations": Installation.all_objects.filter(
            app_label__in=labels, deleted_at__isnull=True
        ).count(),
    }
    with connection.cursor() as cursor:
        # What one transaction for every migration may hold (#1000): the shared lock table, and the
        # relations of the schema it could lock.
        cursor.execute(
            "SELECT current_setting('max_locks_per_transaction')::int * (current_setting('max_connections')::int"
            " + current_setting('max_prepared_transactions')::int),"
            " (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = ANY(current_schemas(false)))"
        )
        capacity, relations = cursor.fetchone()
    # Output file, not stdout: imports/checks may emit unrelated diagnostics.
    Path(sys.argv[1]).write_text(
        json.dumps(
            {
                "migrations": migrations,
                "applied": applied,
                "targets": [list(target) for target in sorted(targets)],
                "impact": impact,
                "locks": {"capacity": capacity, "relations": relations},
                "added_relations": added_relations(executor, targets) if plan else 0,
                # What the agent checks the deployment steps against, before any maintenance (#1143).
                "deployment": deployment_document(),
                "commands": sorted(get_commands()),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
