"""The automatic rollback of a failed update (#999): the previous release, by the agent itself.

Before traffic returns, a failure goes back on its own: the previous release as it was when no
migration started, or the backup restored first once one did. The same happens at the daemon's
start for an operation an agent crash left in maintenance.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent.storage import AgentError, atomic_json, digest  # noqa: E402
from tests.unit.agent_helpers import RELEASE_COMMANDS, Calls, bare_service, journal_operation  # noqa: E402
from tests.unit.test_deployment_journal import approved_deployment  # noqa: E402, F401 - the fixture

pytestmark = pytest.mark.posix

BEFORE_MIGRATIONS = ["approved", "maintenance_entering", "drained", "backup_ready"]
AFTER_MIGRATIONS = [*BEFORE_MIGRATIONS, "migration_started"]


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    result.health = lambda inventory: None
    return result


def events(*stages):
    return [{"stage": stage, "at": "2026-11-29T00:00:00+00:00"} for stage in stages]


def backup_file(tmp_path, **metadata):
    path = tmp_path / "backup.json"
    path.write_text(json.dumps({"database": str(tmp_path / "database.dump"), **metadata}))
    return str(path)


def failed(service, tmp_path, stages, **fields):
    fields.setdefault("error", "migration_failed")
    operation = journal_operation(service, tmp_path, state="failed", stage="failed", events=events(*stages), **fields)
    return operation, service.store.get("plans", operation["binding"]["plan_id"])


def marker(service):
    path = Path(service.config["maintenance_marker"])
    return json.loads(path.read_text()) if path.exists() else None


def manage_commands(service):
    return [call[1][0] for call in service.backend.manage.calls]


def test_a_failure_before_any_migration_goes_back_without_a_restore(service, tmp_path):
    operation, record = failed(service, tmp_path, BEFORE_MIGRATIONS, error="backup_failed")
    assert service.rollback_automatically(operation, record) is True
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"], row["error"], row["rollback"]) == (
        "cancelled",
        "aborted",
        "backup_failed",
        "abort",
    )
    assert "auto_rollback_started" in [event["stage"] for event in row["events"]]
    assert service.backend.restore.calls == []
    assert service.backend.cutover.calls == [(service.source,)] and service.backend.start.calls
    assert marker(service) is None


def test_a_failure_after_the_migrations_started_restores_the_backup_first(service, tmp_path):
    backup = backup_file(tmp_path)
    operation, record = failed(service, tmp_path, AFTER_MIGRATIONS, backup=backup)
    assert service.rollback_automatically(operation, record) is True
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"], row["error"], row["rollback"]) == (
        "restored",
        "restored",
        "migration_failed",
        "restore",
    )
    assert service.backend.restore.calls == [(backup, service.source)]
    assert manage_commands(service).index("reinstall_record_infrastructure") < manage_commands(service).index(
        "check_skeleton_schema"
    )
    assert service.backend.cutover.calls == [(service.source,)]
    assert marker(service) is None


def test_what_stays_with_the_operator(service, tmp_path, subtests):
    backup = backup_file(tmp_path)
    (tmp_path / "external").mkdir()
    cases = {
        "traffic already released (new writes)": (AFTER_MIGRATIONS, {"traffic_released": True, "backup": backup}),
        "committed before the traffic release": ([*AFTER_MIGRATIONS, "committed"], {"backup": backup}),
        "nothing was stopped yet": (["approved"], {}),
        "no backup after the migrations started": (AFTER_MIGRATIONS, {"backup": None}),
        "the operator's continuous backup": (
            AFTER_MIGRATIONS,
            {"backup": backup_file(tmp_path / "external", kind="external")},
        ),
    }
    for case, (stages, fields) in cases.items():
        with subtests.test(case=case):
            operation, record = failed(service, tmp_path, stages, **fields)
            assert service.rollback_automatically(operation, record) is False
            assert service.store.get("operations", operation["id"]) == operation
    with subtests.test(case="switched off"):
        service.config["auto_rollback"] = False
        operation, record = failed(service, tmp_path, BEFORE_MIGRATIONS)
        assert service.rollback_automatically(operation, record) is False
        service.config["auto_rollback"] = True
    cluster_cases = {
        "a cluster node that is not the primary (#1001)": SimpleNamespace(is_primary=False),
        "another primary already settled the cluster (#1001)": SimpleNamespace(
            is_primary=True, rollout_state=lambda operation_id: {"phase": "done", "epoch": 7}
        ),
    }
    for case, coordinator in cluster_cases.items():
        with subtests.test(case=case):
            service.coordinator = coordinator
            try:
                operation, record = failed(service, tmp_path, AFTER_MIGRATIONS, backup=backup)
                assert service.rollback_automatically(operation, record) is False
            finally:
                del service.coordinator
    with subtests.test(case="superseded: the active release moved on"):
        state = service.state()
        state["inventory"]["generation"] = 7
        atomic_json(service.store.root / "active.json", state)
        operation, record = failed(service, tmp_path, BEFORE_MIGRATIONS)
        assert service.rollback_automatically(operation, record) is False
    assert service.backend.restore.calls == [] and service.backend.cutover.calls == []


def test_a_new_primary_waits_while_a_lost_primarys_migration_is_still_open(service, tmp_path):
    """#1001: a network partition may leave its migrate running; nothing is decided until it ends."""
    service.coordinator = SimpleNamespace(
        is_primary=True, problem=None, rollout_state=lambda operation_id: None, migration_running=lambda: True
    )
    operation, record = failed(service, tmp_path, AFTER_MIGRATIONS, backup=backup_file(tmp_path))
    assert service.rollback_automatically(operation, record) is False
    assert service.coordinator.problem == "migration_in_progress"
    assert service.store.get("operations", operation["id"]) == operation and service.backend.restore.calls == []


def test_a_rollback_that_fails_keeps_the_maintenance_and_says_why(service, tmp_path):
    operation, record = failed(service, tmp_path, BEFORE_MIGRATIONS)

    def broken(*args, **kwargs):
        raise RuntimeError("segredo")

    service.backend.manage = broken
    assert service.rollback_automatically(operation, record) is False
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"], row["error"], row["rollback_error"]) == (
        "failed",
        "auto_rollback_failed",
        "migration_failed",
        "RuntimeError",
    )
    assert marker(service)["operation"] == operation["id"]
    assert "segredo" not in json.dumps(row)
    # The operator's recover runs the same rollback again, from the same journal.
    service.backend.manage = Calls()
    assert service.recover(operation["id"], "abort")["state"] == "cancelled"


def test_an_operation_an_agent_crash_left_behind_goes_back_at_the_next_start(service, tmp_path):
    backup = backup_file(tmp_path)
    operation = journal_operation(
        service, tmp_path, state="running", stage="migration_started", events=events(*AFTER_MIGRATIONS), backup=backup
    )
    service.reconcile_interrupted()
    assert service.store.get("operations", operation["id"])["state"] == "interrupted"
    assert marker(service) is not None
    service.rollback_interrupted()
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"], row["error"]) == ("restored", "restored", "agent_interrupted")
    assert service.backend.restore.calls == [(backup, service.source)]
    assert marker(service) is None


def test_execute_rolls_back_a_migration_that_fails(approved_deployment, tmp_path, monkeypatch):  # noqa: F811
    """The 0.11.0 case: migrate fails under maintenance, the agent restores and reopens by itself."""
    service, values, _ = approved_deployment
    backup = backup_file(tmp_path)
    service.backend.backup = lambda *args: backup
    service.backend.restore = Calls()
    service.backend.cutover = Calls()
    service.backend.start = Calls()
    calls = []

    def manage(release, arguments, profile, **kwargs):
        calls.append(arguments[0])
        if arguments[0] == "migrate":
            raise AgentError("migration_failed", 409)

    service.backend.manage = manage
    monkeypatch.setattr(service, "health", lambda inventory: None)
    service.submit(**values)
    service.execute(values["operation_id"])
    row = service.store.get("operations", values["operation_id"])
    assert (row["state"], row["stage"], row["error"]) == ("restored", "restored", "migration_failed")
    assert service.backend.restore.calls == [(backup, Path(service.state()["release"]))]
    assert calls.index("migrate") < calls.index("reinstall_record_infrastructure")
    assert not Path(service.config["maintenance_marker"]).exists()


def test_the_public_operation_says_what_the_rollback_did(service, tmp_path):
    operation, record = failed(service, tmp_path, BEFORE_MIGRATIONS)
    service.rollback_automatically(operation, record)
    public = service.operation(operation["id"])
    assert (public["rollback"], public["rollback_error"], public["error"]) == ("abort", None, "migration_failed")


APPLIED = [["sk_flows", "0008_upgrade_record_guards_v2"]]


def atomic_failure(service, tmp_path, *, mode="atomic", stages=AFTER_MIGRATIONS):
    """A migrate that failed under one transaction (#1000), with the backup of the operation."""
    operation, record = failed(service, tmp_path, stages, backup=backup_file(tmp_path))
    operation["plan"] = {**operation["plan"], "migration_mode": mode, "applied_migrations": APPLIED}
    service.store.put("operations", operation["id"], operation)
    return operation, record


def probe_reading(applied):
    def probe(release):
        if isinstance(applied, Exception):
            raise applied
        return {"commands": RELEASE_COMMANDS, "migrations": [], "applied": applied, "targets": []}

    return probe


def test_a_single_transaction_that_rolled_back_goes_back_without_a_restore(service, tmp_path):
    """#1000: django_migrations as approved proves the transaction never committed."""
    service.backend.probe = probe_reading(APPLIED)
    operation, record = atomic_failure(service, tmp_path)
    assert service.rollback_automatically(operation, record) is True
    row = service.store.get("operations", operation["id"])
    assert (row["state"], row["stage"], row["error"], row["rollback"]) == (
        "cancelled",
        "aborted",
        "migration_failed",
        "abort",
    )
    assert service.backend.restore.calls == []
    assert "check_skeleton_schema" in manage_commands(service)  # The previous release still checks its schema.
    assert marker(service) is None


def test_any_doubt_about_the_transaction_restores_the_backup(service, tmp_path, subtests):
    cases = {
        "the transaction committed": ({"stages": AFTER_MIGRATIONS}, [*APPLIED, ["sk_flows", "0009_x"]]),
        "migrations applied one by one": ({"mode": "one_by_one"}, APPLIED),
        "the probe fails": ({}, RuntimeError("database down")),
        "the failure came after migrate": ({"stages": [*AFTER_MIGRATIONS, "migrated"]}, APPLIED),
    }
    for case, (options, applied) in cases.items():
        with subtests.test(case=case):
            service.backend.probe = probe_reading(applied)
            service.backend.restore = Calls()
            operation, record = atomic_failure(service, tmp_path, **options)
            assert service.rollback_automatically(operation, record) is True
            row = service.store.get("operations", operation["id"])
            assert (row["state"], row["rollback"]) == ("restored", "restore")
            assert service.backend.restore.calls == [(operation["backup"], service.source)]
            atomic_json(service.store.root / "active.json", {**service.state(), "release": str(service.source)})


def test_the_operator_may_abort_an_untouched_database(service, tmp_path):
    service.config["auto_rollback"] = False
    service.backend.probe = probe_reading(APPLIED)
    operation, _ = atomic_failure(service, tmp_path)
    assert service.recover(operation["id"], "abort")["state"] == "cancelled"
    assert service.backend.restore.calls == []


def plan_mode(service, values, mode):
    record = service.store.get("plans", values["plan_id"])
    plan = {key: value for key, value in record["plan"].items() if key != "digest"}
    plan["migration_mode"] = mode
    plan["digest"] = digest(plan)
    service.store.put("plans", values["plan_id"], {**record, "plan": plan})
    values["plan_digest"] = plan["digest"]


def test_execute_runs_migrate_atomic_and_goes_back_without_a_restore(approved_deployment, tmp_path, monkeypatch):  # noqa: F811
    service, values, _ = approved_deployment
    plan_mode(service, values, "atomic")
    service.backend.backup = lambda *args: backup_file(tmp_path)
    service.backend.restore = Calls()
    service.backend.cutover = Calls()
    service.backend.start = Calls()
    calls = []

    def manage(release, arguments, profile, **kwargs):
        calls.append([str(argument) for argument in arguments])
        if arguments[0] == "migrate_atomic":
            raise AgentError("migration_failed", 409)

    service.backend.manage = manage
    monkeypatch.setattr(service, "health", lambda inventory: None)
    service.submit(**values)
    service.execute(values["operation_id"])
    row = service.store.get("operations", values["operation_id"])
    assert (row["state"], row["stage"], row["error"]) == ("cancelled", "aborted", "migration_failed")
    assert ["migrate_atomic", "--noinput", "--lock-timeout", "60"] in calls
    assert ["migrate", "--noinput"] not in calls
    assert service.backend.restore.calls == []


@pytest.mark.parametrize("deciding", ["no_rollback", "raises"])
def test_the_failure_is_final_only_once_no_rollback_will_follow(approved_deployment, tmp_path, monkeypatch, deciding):  # noqa: F811
    """A client polling the journal never reads, as the end, a failure the rollback will undo.

    The decision may take seconds (a probe of the database): the operation stays "running" at the
    stage "failed" until it is made, and turns "failed" when no rollback starts or deciding raised.
    """
    service, values, _ = approved_deployment
    service.backend.backup = lambda *args: backup_file(tmp_path)
    control = tmp_path / "control"
    control.mkdir()
    service.config["service_control"] = {"control_root": str(control)}  # Where the launcher reads the status.

    def manage(release, arguments, profile, **kwargs):
        if arguments[0] == "migrate":
            raise AgentError("migration_failed", 409)

    service.backend.manage = manage
    seen = []

    def decide(operation, record):
        stored = service.store.get("operations", operation["id"])
        seen.append((stored["state"], stored["stage"], stored["error"]))
        if deciding == "raises":
            raise AgentError("coordination_unavailable", 503)
        return False

    monkeypatch.setattr(service, "rollback_automatically", decide)
    service.submit(**values)
    if deciding == "raises":
        with pytest.raises(AgentError):
            service.execute(values["operation_id"])
    else:
        service.execute(values["operation_id"])
    assert seen == [("running", "failed", "migration_failed")]
    row = service.store.get("operations", values["operation_id"])
    assert (row["state"], row["stage"], row["error"]) == ("failed", "failed", "migration_failed")
    assert [event["stage"] for event in row["events"]].count("failed") == 1
    # The maintenance page reads the final state too: it waits for a decision, it is not "in progress".
    public = json.loads((control / "status.json").read_text())
    assert (public["state"], public["stage"]) == ("failed", "failed")
