"""The primary's side of an update across a cluster (#681, #1001): what each failure leaves.

The followers' answers come from a fake ``Rollout``; their side of every phase is proven against
PostgreSQL in ``tests/integration/test_agent_rollout.py``. Here the real ``execute``, ``finish``
and ``recover`` run on the primary with a recording backend.
"""

from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import execution  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import RELEASE_COMMANDS  # noqa: E402
from tests.unit.test_deployment_journal import approved_deployment  # noqa: E402, F401 - the fixture

pytestmark = pytest.mark.posix


class Cluster:
    """The followers, as the primary sees them: each phase answers, or fails with ``code``."""

    def __init__(self, log, fail=None):
        self.log, self.fail, self.nodes = log, fail, ["node-b"]

    def wait(self, phase, *, timeout, code):
        self.log.append(("wait", phase))
        if phase == self.fail:
            raise AgentError(code, 409, [{"code": "node_timeout", "component": "node-b"}])

    def wait_some(self, phase, *, timeout, nodes=None):
        self.log.append(("wait", phase))
        waited = self.nodes if nodes is None else nodes
        return {node: "node_timeout" for node in waited} if phase == self.fail else {}

    def phase(self, phase):
        self.log.append(("phase", phase))

    def wait_node(self, phase, node, *, timeout, code):
        self.log.append(("turn", phase, node))
        if phase == self.fail:
            raise AgentError(code, 409, [{"code": "application_smoke_failed", "component": node}])


class Coordinator:
    is_primary = True

    def assert_primary(self):
        pass

    def rollout_state(self, operation_id):
        return None  # No other primary settled anything.

    def migration_running(self):
        return False

    def publish_release(self, *args):
        pass


@pytest.fixture
def primary(approved_deployment, monkeypatch, tmp_path):  # noqa: F811 - the imported fixture
    service, values, pending = approved_deployment
    log = []
    record = service.store.get("plans", values["plan_id"])
    record["inventory"]["core"] = {"version": "0.4.0"}
    service.store.put("plans", values["plan_id"], record)
    service.coordinator = Coordinator()
    service.rollout = None
    previous = Path(record["previous_release"])

    def recorder(name):
        return lambda *args, **kwargs: log.append((name, *(str(argument) for argument in args[:2])))

    service.backend.drain = recorder("drain")
    service.backend.probe = lambda path: {"commands": RELEASE_COMMANDS, "migrations": [], "applied": [], "targets": []}
    service.backend.backup = lambda *args: log.append(("backup",)) or str(tmp_path / "backup.json")

    def manage(release, argv, profile, code):
        log.append(("manage", argv[0]))
        if argv[0] == failing["command"]:
            raise AgentError("migration_failed", 409)

    failing = {"command": None}
    service.backend.manage = manage
    service.backend.cutover = recorder("cutover")
    service.backend.start = recorder("start")
    service.backend.restore = recorder("restore")
    monkeypatch.setattr(execution, "health", lambda service, inventory: log.append(("health",)))
    cluster = {"current": Cluster(log)}
    monkeypatch.setattr(execution.rollout, "begin", lambda *args, **kwargs: cluster["current"])
    monkeypatch.setattr(execution.rollout, "current", lambda service, operation: cluster["current"])

    def run(fail=None, rolling=False):
        if rolling:
            stored = service.store.get("plans", values["plan_id"])
            stored["plan"]["rollout_mode"] = "rolling"  # As the preview of a patch without migrations.
            service.store.put("plans", values["plan_id"], stored)
        cluster["current"] = Cluster(log, fail)
        service.submit(**values)
        worker = pending.pop()
        worker.target(*worker.args)
        return service.store.get("operations", values["operation_id"])

    run.failing = failing
    return service, run, log, cluster, previous


def marker(service):
    return Path(service.config["maintenance_marker"]).exists()


def test_a_window_update_prepares_everywhere_backs_up_after_the_drain_and_migrates_once(primary):
    service, run, log, _, _ = primary
    operation = run()
    assert operation["state"] == "succeeded" and operation["stage"] == "ready"
    steps = [entry[0] if entry[0] != "wait" else f"wait:{entry[1]}" for entry in log]
    assert steps.index("wait:prepare") < steps.index("drain") < steps.index("wait:drain") < steps.index("backup")
    migrations = [entry for entry in log if entry == ("manage", "migrate")]
    assert len(migrations) == 1 and steps.index("backup") < log.index(("manage", "migrate"))
    # The primary commits and serves before the followers switch (#1001).
    assert steps.index("health") < steps.index("wait:cutover") < steps.index("wait:resume")
    assert ("phase", "done") in log and not marker(service) and operation["out_of_pool"] == []


def test_a_follower_that_fails_the_prepare_leaves_no_maintenance_and_no_migration(primary):
    service, run, log, _, _ = primary
    operation = run(fail="prepare")
    assert (operation["state"], operation["error"]) == ("failed", "follower_prepare_failed")
    assert log == [("wait", "prepare"), ("phase", "done")]  # No drain, no backup, no migration; settled.
    assert not marker(service)
    service.ensure_available()  # Nothing to recover: the cluster takes the next update.


def test_a_follower_that_fails_the_drain_brings_every_node_back_without_a_migration(primary):
    service, run, log, _, previous = primary
    operation = run(fail="drain")
    assert (operation["state"], operation["stage"], operation["error"]) == (
        "cancelled",
        "aborted",
        "follower_drain_failed",
    )
    assert ("start", str(previous), operation["id"]) in log
    assert log.index(("wait", "abort")) < log.index(("phase", "done"))  # Every node back, then settled.
    assert not any(entry[0] in ("backup", "restore") or entry == ("manage", "migrate") for entry in log)
    assert not marker(service)  # The primary serves its release again, like the followers.
    service.ensure_available()


def test_a_follower_that_fails_the_cutover_leaves_the_pool_and_the_update_succeeds(primary):
    """#1001: the database is migrated; the node stays out (stopped) and converges on its own."""
    service, run, log, _, _ = primary
    operation = run(fail="cutover")
    assert (operation["state"], operation["stage"]) == ("succeeded", "ready")
    assert operation["out_of_pool"] == [{"node": "node-b", "code": "node_timeout"}]
    assert log.count(("manage", "migrate")) == 1 and not marker(service)  # The primary serves.
    assert not any(entry[0] == "restore" for entry in log)  # Never a rollback after the commit.
    assert ("phase", "done") in log
    service.ensure_available()  # The next update may run.


def test_a_primary_that_fails_after_the_migrations_restores_and_then_frees_the_followers(primary, tmp_path):
    """#1001: the database goes back first; only then do the followers serve their old release."""
    service, run, log, _, previous = primary
    (tmp_path / "backup.json").write_text('{"database": "database.dump"}')
    run.failing["command"] = "check_application_configuration"  # After migrate, before the traffic.
    operation = run()
    run.failing["command"] = None
    assert (operation["state"], operation["error"], operation["rollback"]) == (
        "restored",
        "migration_failed",
        "restore",
    )
    restore = next(index for index, entry in enumerate(log) if entry[0] == "restore")
    assert restore < log.index(("wait", "abort")) < log.index(("phase", "done"))
    assert ("cutover", str(previous)) in log and not marker(service)


def test_a_rolling_update_that_fails_on_a_follower_keeps_the_primary_on_the_new_release(primary):
    """#682: the nodes already switched stay; recover complete finishes the operation."""
    service, run, log, cluster, previous = primary
    operation = run(fail="rolling", rolling=True)
    assert (operation["state"], operation["error"]) == ("failed", "rolling_node_failed")
    release = operation["release"]
    assert ("cutover", release) in log and ("cutover", str(previous)) not in log  # The primary stays.
    assert ("turn", "rolling", "node-b") in log and not marker(service)  # Never a maintenance window.
    assert not any(entry == ("manage", "migrate") for entry in log)
    cluster["current"] = Cluster(log)
    recovered = service.recover(operation["id"], "complete")
    assert (recovered["state"], recovered["stage"]) == ("succeeded", "ready") and not marker(service)


# ------------------------------------------------------------------ forget and handover from the screen (#1239)


class Nodes:
    """The coordination state as the primary reads it; records what the screen asked."""

    is_primary = True

    def __init__(self, nodes):
        self.rows, self.calls = nodes, []

    def assert_primary(self):
        pass

    def nodes(self):
        return self.rows

    def primary(self):
        return {"node_id": "node-a", "epoch": 4, "handover_to": None, "renewed_age_s": 1.0}

    def forget(self, node_id):
        self.calls.append(("forget", node_id))

    def request_handover(self, target, *, busy):
        self.calls.append(("handover", target, busy))
        return {"state": "requested", "from": "node-a", "to": target, "epoch": 4}


def node(node_id, *, age=1.0, release="7-abc", generation=7, role="candidate", problem=""):
    return {
        "node_id": node_id,
        "role": role,
        "release": release,
        "generation": generation,
        "heartbeat_age_s": age,
        "alive": age < 60,
        "problem": problem,
    }


@pytest.fixture
def cluster_service(tmp_path):
    from tests.unit.agent_helpers import bare_service

    service = bare_service(tmp_path)
    service.coordinator = Nodes(
        [
            node("node-a"),
            node("node-b"),
            node("node-c", age=30.0),
            node("node-d", age=900.0),
            node("node-e", release="6-old", generation=6),
            node("node-f", problem="services_failed"),
        ]
    )
    return service


def test_only_a_node_without_a_heartbeat_for_minutes_is_forgotten(cluster_service, subtests):
    with subtests.test("recently seen"), pytest.raises(AgentError, match="node_recently_seen"):
        cluster_service.cluster_forget("node-c", actor_id="0f8fad5b-d9cb-469f-a165-70867728950e")
    with subtests.test("unknown and malformed"):
        with pytest.raises(AgentError, match="node_not_found"):
            cluster_service.cluster_forget("node-z")
        with pytest.raises(AgentError, match="invalid_node_id"):
            cluster_service.cluster_forget("Node A; DROP")
    with subtests.test("gone for long enough"):
        assert cluster_service.cluster_forget("node-d")["state"] == "forgotten"
    assert cluster_service.coordinator.calls == [("forget", "node-d")]


def test_the_primary_goes_only_to_a_healthy_node_on_the_same_release(cluster_service, subtests):
    with subtests.test("behind"), pytest.raises(AgentError, match="handover_target_behind"):
        cluster_service.cluster_handover("node-e")
    with subtests.test("with a problem"), pytest.raises(AgentError, match="handover_target_invalid"):
        cluster_service.cluster_handover("node-f")
    with subtests.test("healthy"):
        assert cluster_service.cluster_handover("node-b")["to"] == "node-b"
    assert cluster_service.coordinator.calls == [("handover", "node-b", False)]


def test_forget_and_handover_are_refused_with_an_operation_in_flight(cluster_service, tmp_path):
    from tests.unit.agent_helpers import journal_operation

    journal_operation(cluster_service, tmp_path, state="running", stage="migrating")
    for action in (cluster_service.cluster_forget, cluster_service.cluster_handover):
        with pytest.raises(AgentError, match="cluster_busy"):
            action("node-d")
    assert cluster_service.coordinator.calls == []


def test_without_a_cluster_both_are_refused(tmp_path):
    from tests.unit.agent_helpers import bare_service

    service = bare_service(tmp_path)
    for action in (service.cluster_forget, service.cluster_handover):
        with pytest.raises(AgentError, match="cluster_not_configured"):
            action("node-b")
