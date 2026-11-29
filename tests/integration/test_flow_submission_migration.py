"""sk_flows.0009 on an installation with submissions (#987): the backfill obeys the v2 guard.

The suite migrates an empty database, so the backfill of ``definition_version`` never touched a row:
the update 0.10.0 -> 0.11.0 of an installation with submissions stopped on ``revision must
increment``. Here a real submission is taken back to the shape it had before 0009 (no column, the
frozen specification of 0008) and 0009 is applied over it, by the owner (the role that migrates);
the assertions read with the runtime role.
"""

from contextlib import contextmanager
from importlib import import_module

import pytest
from django.db import connections, migrations
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.db.utils import ConnectionHandler

from skeleton.common.migration_operations import InstallRecordInfrastructure
from skeleton.flows.models import FlowSubmission
from skeleton.tenancy.context import system_context
from tests.conftest import _disposable_pair, _postgres_config
from tests.integration.test_flow_service_api import fill, scenario, start

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]
APP = "sk_flows"
BEFORE = "0008_upgrade_record_guards_v2"
TARGET = "0009_submission_definition_version"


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


def back_to_before_0009(connection):
    """The table as 0008 left it: without the column, under the specification frozen before 0009.

    0009 itself has no usable reverse (Django undoes its infrastructure while the column still
    exists), so its two schema steps are undone here in the order that works.
    """
    frozen = import_module(f"skeleton.flows.migrations.{TARGET}")
    loader = MigrationLoader(connection)
    before, after = loader.project_state((APP, BEFORE)), loader.project_state((APP, TARGET))
    with connection.schema_editor() as editor:
        migrations.RemoveField("flowsubmission", "definition_version").database_forwards(APP, editor, after, before)
        InstallRecordInfrastructure(
            APP, "flowsubmission", frozen._OLD_SPEC, replaces=frozen._NEW_SPEC
        ).database_forwards(APP, editor, after, before)
    MigrationRecorder(connection).record_unapplied(APP, TARGET)


def submission(scenario, instance_id):
    with system_context(reason="test:flow-submission-migration", organization_id=scenario.a.pk):
        row = FlowSubmission.objects.select_related("instance").get(instance_id=instance_id, step_key="fill")
        return row.revision, row.definition_version, row.instance.flow_version


def test_the_backfill_of_0009_advances_the_revision_of_existing_submissions(scenario):
    receipt = start(scenario)
    fill(scenario)
    revision, _, flow_version = submission(scenario, receipt.sysid)

    with owner_connection() as connection:
        back_to_before_0009(connection)
        MigrationExecutor(connection).migrate([(APP, TARGET)])  # The backfill, under the v2 guard of 0008.
    connections["default"].close()

    assert submission(scenario, receipt.sysid) == (revision + 1, flow_version, flow_version)
