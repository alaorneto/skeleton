"""The phases of an update across the nodes of a cluster (#681), against PostgreSQL.

The primary's ``Rollout`` and a follower's ``Follower`` share the coordination tables of the test
database; the services and backends are fakes that record what each node did, and the follower's
build (``assembly.local_release``/``joined_release``, #935) is the primary's release as a tar.
"""

import json
import os
import tarfile
import threading
from pathlib import Path

import pytest

from deployment_agent import execution, rollout
from deployment_agent.coordination import ClusterSettings, Coordinator
from deployment_agent.releases import freeze, owned_snapshot
from deployment_agent.storage import AgentError, atomic_json, digest

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not OWNER, reason="TEST_MIGRATION_DATABASE_URL is required.")


def coordinator(node_id, tmp_path):
    settings = ClusterSettings(
        node_id=node_id,
        role="candidate",
        preferred=True,
        database_url=OWNER,
    )
    return Coordinator(settings, storage_root=tmp_path / "shared")


def make_release(root, name, files):
    release = root / name
    release.mkdir(parents=True)
    for path, text in files.items():
        (release / path).parent.mkdir(parents=True, exist_ok=True)
        (release / path).write_text(text, encoding="utf-8")
    atomic_json(release / "inventory.json", {"generation": 2, "core": {}, "apps": []}, 0o644)
    owned = owned_snapshot(release)
    atomic_json(release / "owned-files.json", owned, 0o644)
    return release, digest(owned)


class Backend:
    def __init__(self, log):
        self.log = log

    def drain(self, release, operation):
        self.log.append(("drain", Path(release).name))

    def cutover(self, release):
        self.log.append(("cutover", Path(release).name))

    def start(self, release, operation):
        self.log.append(("start", Path(release).name))


class Primary:
    """The primary's releases, given to the follower as a tar (as the join does over the bus)."""

    def __init__(self, source_root, tmp_path):
        self.source_root = source_root
        self.tmp_path = tmp_path

    def archive(self, name):
        archive = self.tmp_path / f"{name}-{os.urandom(4).hex()}.tar"
        with tarfile.open(archive, "w") as tar:
            tar.add(self.source_root / name, arcname=name)
        return archive

    def install(self, service, name, release_digest):
        return rollout.install_archive(service, name, release_digest, self.archive(name))


class FollowerService:
    def __init__(self, tmp_path, node, primary_releases, active=None):
        self.log = []
        self.coordinator = node
        self.backend = Backend(self.log)
        self.config = {
            "maintenance_marker": str(tmp_path / f"{node.settings.node_id}.maintenance"),
            "releases_root": str(tmp_path / f"{node.settings.node_id}-releases"),
            "health_urls": ["http://127.0.0.1:1/health/live/"],
        }
        Path(self.config["releases_root"]).mkdir()
        self.primary = Primary(primary_releases, tmp_path)
        self.active = active

    def state(self):
        if self.active is None:
            raise AgentError("deployment_not_initialized", 409)
        return {"release": str(self.active), "inventory": {"generation": 1}, "owned_files": {}}

    def _write_active(self, release, inventory, owned):
        self.active = Path(release)
        self.log.append(("active", Path(release).name))


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    from deployment_agent import assembly

    monkeypatch.setattr(rollout, "POLL_S", 0.05)
    monkeypatch.setattr(
        assembly, "local_release", lambda service, name, value: service.primary.install(service, name, value)
    )
    monkeypatch.setattr(
        assembly, "joined_release", lambda service, name, value: service.primary.install(service, name, value)
    )
    monkeypatch.setattr(execution, "health", lambda service, inventory: service.log.append(("health", "ok")))
    releases = tmp_path / "primary-releases"
    new, release_digest = make_release(releases, "2-plan", {"manage.py": "print('new')\n", "pkg/mod.py": "x = 1\n"})
    freeze(new)  # As the primary keeps it: the follower receives 0555 directories (CI caught the rename).
    old_dir = tmp_path / "node-b-old"
    old_dir.mkdir()
    primary, follower_node = coordinator("node-a", tmp_path), coordinator("node-b", tmp_path)
    try:
        primary.ensure_schema()
        for table in ('"primary"', "node", "rollout", "agent_target"):
            primary._execute(f"DELETE FROM skeleton_deploy.{table}")
        assert primary.try_acquire()
        primary.heartbeat()
        follower_node.heartbeat()
        yield primary, FollowerService(tmp_path, follower_node, releases, active=old_dir), new, release_digest
    finally:  # The lock is released even when the setup fails: the next test needs it.
        primary.close()
        follower_node.close()


class PrimaryService:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.rollout = None


def plan_record(release, release_digest):
    return {
        "plan": {"release": str(release), "release_digest": release_digest, "generation": 1},
        "inventory": {"generation": 2},
    }


def follow_until(service, stop):
    follower = rollout.Follower(service)
    follower.started_services = True  # Already running: only the phases of the operation act here.
    while not stop.is_set():
        follower.tick()
        stop.wait(0.05)


def test_the_phases_of_a_window_update_reach_the_follower_in_order(cluster):
    primary, service, new, release_digest = cluster
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        run = rollout.begin(PrimaryService(primary), {"id": "op-1"}, plan_record(new, release_digest))
        assert run.nodes == ["node-b"]
        run.wait("prepare", timeout=10, code="follower_prepare_failed")
        assert (Path(service.config["releases_root"]) / "2-plan" / "manage.py").exists()
        run.wait("drain", timeout=10, code="follower_drain_failed")
        assert Path(service.config["maintenance_marker"]).exists() and ("drain", "node-b-old") in service.log
        run.wait("cutover", timeout=10, code="follower_cutover_failed")
        assert service.active.name == "2-plan"
        assert [entry for entry in service.log if entry[0] in ("cutover", "start", "health")] == [
            ("cutover", "2-plan"),
            ("start", "2-plan"),
            ("health", "ok"),
        ]
        run.wait("resume", timeout=10, code="follower_resume_failed")
        assert not Path(service.config["maintenance_marker"]).exists()
        run.phase("done")
    finally:
        stop.set()
        thread.join(5)


def test_a_follower_that_cannot_install_fails_the_prepare_with_its_reason(cluster, monkeypatch):
    primary, service, new, _ = cluster
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        run = rollout.begin(PrimaryService(primary), {"id": "op-2"}, plan_record(new, "0" * 64))
        with pytest.raises(AgentError) as refused:
            run.wait("prepare", timeout=10, code="follower_prepare_failed")
        assert refused.value.code == "follower_prepare_failed"
        assert refused.value.details == [{"code": "follower_release_mismatch", "component": "node-b"}]
        assert not (Path(service.config["releases_root"]) / "2-plan").exists()  # Nothing kept.
    finally:
        stop.set()
        thread.join(5)


def test_a_silent_node_times_out_and_the_abort_brings_it_back(cluster):
    primary, service, new, release_digest = cluster
    run = rollout.begin(PrimaryService(primary), {"id": "op-3"}, plan_record(new, release_digest))
    with pytest.raises(AgentError) as silent:
        run.wait("drain", timeout=0.2, code="follower_drain_failed")
    assert silent.value.details == [{"code": "node_timeout", "component": "node-b"}]
    marker = Path(service.config["maintenance_marker"])
    marker.write_text("{}")
    run.phase("abort")
    rollout.Follower(service).tick()
    assert not marker.exists() and ("start", "node-b-old") in service.log


def test_an_order_of_an_older_epoch_is_ignored(cluster, tmp_path):
    primary, service, new, release_digest = cluster
    run = rollout.begin(PrimaryService(primary), {"id": "op-4"}, plan_record(new, release_digest))
    run.phase("drain")
    primary.release()
    other = coordinator("node-c", tmp_path)
    try:
        assert other.try_acquire()  # A new primary: the drain of the old epoch is not an order anymore.
        rollout.Follower(service).tick()
        assert not Path(service.config["maintenance_marker"]).exists()
    finally:
        other.close()


def test_a_node_that_missed_the_update_installs_the_cluster_release_before_starting(cluster):
    primary, service, new, release_digest = cluster
    primary.publish_release(str(new), 2, release_digest)
    follower = rollout.Follower(service)
    follower.tick()
    assert service.active.name == "2-plan"
    assert [entry[0] for entry in service.log] == ["cutover", "start", "health", "active"]
    follower.tick()  # Already on the cluster's release and started: nothing more.
    assert [entry[0] for entry in service.log].count("start") == 1


def test_a_tampered_archive_is_refused(cluster, tmp_path):
    primary, service, new, release_digest = cluster
    os.chmod(new / "manage.py", 0o644)
    (new / "manage.py").write_text("print('tampered')\n", encoding="utf-8")
    with pytest.raises(AgentError, match="follower_release_mismatch"):
        service.primary.install(service, "2-plan", release_digest)
    assert list(Path(service.config["releases_root"]).iterdir()) == []  # The refused copy is removed.


def test_unsafe_archive_members_are_refused(tmp_path):
    archive = tmp_path / "evil.tar"
    payload = tmp_path / "payload"
    payload.write_text("x")
    with tarfile.open(archive, "w") as tar:
        tar.add(payload, arcname="../escape")
    with tarfile.open(archive) as tar, pytest.raises(AgentError, match="unsafe_release_archive"):
        rollout._safe_members(tar, "2-plan")


def test_rolling_switches_one_node_at_a_time_and_only_on_its_turn(cluster, monkeypatch):
    primary, service, new, release_digest = cluster
    monkeypatch.setattr(rollout.time, "sleep", lambda seconds: None)  # The drain grace of the test.
    service.config["drain_marker"] = str(Path(service.config["releases_root"]).parent / "node-b.drain")
    install = rollout.begin(PrimaryService(primary), {"id": "op-r"}, plan_record(new, release_digest), mode="rolling")
    assert primary.rollout_state("op-r")["phase"] == "prepare"  # Unlike a restart, every node prepares first.
    follower = rollout.Follower(service)
    install.phase("prepare")
    follower.tick()
    assert install.answers()["node-b"] == "prepared"
    # Another node's turn: this follower does nothing.
    primary._lock_conn.execute(
        "UPDATE skeleton_deploy.rollout SET phase = 'rolling', current_node = 'node-x' WHERE operation_id = 'op-r'"
    )
    follower.tick()
    assert not any(entry[0] == "cutover" for entry in service.log)
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        install.wait_node("rolling", "node-b", timeout=10, code="rolling_node_failed")
    finally:
        stop.set()
        thread.join(5)
    assert service.active.name == "2-plan"
    assert [entry[0] for entry in service.log if entry[0] != "active"][-4:] == ["drain", "cutover", "start", "health"]
    assert not Path(service.config["drain_marker"]).exists()  # Back in the balancer.


def test_a_node_that_fails_its_turn_goes_back_and_names_itself(cluster, monkeypatch):
    primary, service, new, release_digest = cluster
    monkeypatch.setattr(rollout.time, "sleep", lambda seconds: None)

    def broken(service, inventory):
        raise AgentError("application_smoke_failed", 409)

    monkeypatch.setattr(execution, "health", broken)
    run = rollout.begin(PrimaryService(primary), {"id": "op-f"}, plan_record(new, release_digest), mode="rolling")
    service.primary.install(service, "2-plan", release_digest)
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        with pytest.raises(AgentError) as failed:
            run.wait_node("rolling", "node-b", timeout=10, code="rolling_node_failed")
    finally:
        stop.set()
        thread.join(5)
    assert failed.value.details == [{"code": "application_smoke_failed", "component": "node-b"}]
    assert service.active.name == "node-b-old"
    assert service.log[-2:] == [("cutover", "node-b-old"), ("start", "node-b-old")]


def test_wait_and_wait_node_abort_promptly_when_leadership_is_lost(cluster):
    primary, service, new, release_digest = cluster
    run = rollout.begin(PrimaryService(primary), {"id": "op-lost"}, plan_record(new, release_digest))

    def drop_primary(_seconds):
        primary.release()

    with pytest.raises(AgentError, match="not_primary"):
        run.wait("prepare", timeout=30, code="follower_prepare_failed", sleep=drop_primary)

    assert primary.try_acquire()
    run2 = rollout.begin(PrimaryService(primary), {"id": "op-lost-2"}, plan_record(new, release_digest), mode="rolling")
    with pytest.raises(AgentError, match="not_primary"):
        run2.wait_node("rolling", "node-b", timeout=30, code="rolling_node_failed", sleep=drop_primary)


def test_an_update_does_not_start_while_the_agents_differ(cluster):
    primary, service, new, release_digest = cluster
    primary.agent_version = "0.7.0"
    primary.heartbeat()
    service.coordinator.agent_version = "0.6.0"
    service.coordinator.heartbeat()
    with pytest.raises(AgentError) as refused:
        rollout.begin(PrimaryService(primary), {"id": "op-v"}, plan_record(new, release_digest))
    assert refused.value.code == "agent_versions_differ"
    assert refused.value.details == [{"code": "agent_version", "found": "0.6.0, 0.7.0"}]
    assert primary._execute("SELECT count(*) FROM skeleton_deploy.rollout").fetchone()[0] == 0
    service.coordinator.agent_version = "0.7.0"
    service.coordinator.heartbeat()
    assert rollout.begin(PrimaryService(primary), {"id": "op-v"}, plan_record(new, release_digest)).nodes == ["node-b"]


def test_the_agent_target_is_set_by_the_primary_only_and_followed_once(cluster, monkeypatch):
    from deployment_agent import selfupdate

    primary, service, new, release_digest = cluster
    assert service.coordinator.agent_target() is None
    primary.set_agent_target("0.7.0", "a" * 64)
    assert service.coordinator.agent_target() == {"version": "0.7.0", "release": "a" * 64, "epoch": primary.epoch}
    with pytest.raises(AgentError, match="not_primary"):
        service.coordinator.set_agent_target("0.8.0", "b" * 64)  # Not the lock holder.
    calls = []

    def failing(service):
        calls.append(service.coordinator.agent_target()["release"])
        raise AgentError("package_verification_failed", 409)

    monkeypatch.setattr(selfupdate, "follow_agent_target", failing)
    follower = rollout.Follower(service)
    follower.started_services = True
    follower.follow_agent()
    follower.follow_agent()  # The same target is tried once: no loop of downloads.
    assert calls == ["a" * 64] and service.coordinator.problem == "package_verification_failed"
    primary.set_agent_target("0.7.1", "c" * 64)
    follower.follow_agent()
    assert calls == ["a" * 64, "c" * 64]
    stale = primary.epoch
    primary.epoch = stale - 1  # A primary that lost the lock and came back.
    with pytest.raises(AgentError, match="not_primary"):
        primary.set_agent_target("0.9.0", "d" * 64)
    assert service.coordinator.agent_target()["release"] == "c" * 64


def test_a_cutover_announced_again_is_a_new_order_and_never_reads_the_old_failure(cluster, monkeypatch):
    """#681: after follower_cutover_failed, recover complete announces the cutover again."""
    primary, service, new, release_digest = cluster
    run = rollout.begin(PrimaryService(primary), {"id": "op-c"}, plan_record(new, release_digest))
    service.primary.install(service, "2-plan", release_digest)
    broken = {"on": True}

    def health(service, inventory):
        if broken["on"]:
            raise AgentError("application_smoke_failed", 409)
        service.log.append(("health", "ok"))

    monkeypatch.setattr(execution, "health", health)
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        with pytest.raises(AgentError) as failed:
            run.wait("cutover", timeout=10, code="follower_cutover_failed")
        assert failed.value.details == [{"code": "application_smoke_failed", "component": "node-b"}]
        broken["on"] = False  # The operator fixed the node; the same follower process is still running.
        rollout.Rollout.load(PrimaryService(primary), "op-c").wait(
            "cutover", timeout=10, code="follower_cutover_failed"
        )
    finally:
        stop.set()
        thread.join(5)
    assert service.active.name == "2-plan" and ("health", "ok") in service.log


def test_a_forgotten_node_is_no_longer_waited_for(cluster):
    primary, service, new, release_digest = cluster
    rollout.begin(PrimaryService(primary), {"id": "op-g"}, plan_record(new, release_digest))
    assert rollout.Rollout.load(PrimaryService(primary), "op-g").nodes == ["node-b"]
    primary.forget("node-b")  # cluster forget: the node is gone for good.
    resumed = rollout.Rollout.load(PrimaryService(primary), "op-g")
    assert resumed.nodes == []
    resumed.wait("cutover", timeout=0.2, code="follower_cutover_failed")  # Nobody left to wait for.


class RestartingPrimary(FollowerService):
    def state(self):
        owned = json.loads((self.active / "owned-files.json").read_text(encoding="utf-8"))
        return {"release": str(self.active), "inventory": {"generation": 2}, "owned_files": owned}

    def ensure_available(self):
        if Path(self.config["maintenance_marker"]).exists():
            raise AgentError("recovery_or_operation_pending", 409)


def test_cluster_restart_goes_node_by_node_with_the_same_release_and_refuses_when_busy(cluster, tmp_path, monkeypatch):
    """#682: cluster restart applies a new configuration without changing any release."""
    from deployment_agent.service import DeploymentService

    primary, service, new, release_digest = cluster
    monkeypatch.setattr(rollout.time, "sleep", lambda seconds: None)
    service.active = new  # The follower runs the cluster's release.
    primary_service = RestartingPrimary(tmp_path, primary, tmp_path / "primary-releases", active=new)
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        result = rollout.restart_cluster(primary_service, operation_id="restart-1")
    finally:
        stop.set()
        thread.join(5)
    assert result["nodes"] == ["node-a", "node-b"]
    for node in (primary_service, service):
        assert [entry for entry in node.log if entry[0] != "active"] == [
            ("drain", "2-plan"),
            ("start", "2-plan"),
            ("health", "ok"),
        ]  # Stopped and started again on the same release: no cutover.
    Path(primary_service.config["maintenance_marker"]).write_text("{}")  # An operation in flight.
    with pytest.raises(AgentError) as busy:
        DeploymentService.cluster_restart(primary_service)
    assert (busy.value.code, busy.value.status) == ("cluster_busy", 409)


# --------------------------------------------------------------------------- #1001: the outcomes


def follow_with(follower, stop):
    while not stop.is_set():
        follower.tick()
        stop.wait(0.05)


def as_release(directory):
    """The follower's old release with what a switch reads (inventory and owned files)."""
    atomic_json(directory / "inventory.json", {"generation": 1, "core": {}, "apps": []}, 0o644)
    owned = owned_snapshot(directory)
    atomic_json(directory / "owned-files.json", owned, 0o644)
    return digest(owned)


def wait_for(condition, seconds=5.0):
    deadline = threading.Event()
    for _ in range(int(seconds / 0.05)):
        if condition():
            return True
        deadline.wait(0.05)
    return condition()


def test_a_follower_that_fails_the_cutover_stays_out_stopped_and_comes_back_by_itself(cluster, monkeypatch):
    primary, service, new, release_digest = cluster
    health = {"ok": False}

    def check(service, inventory):
        service.log.append(("health", "ok" if health["ok"] else "failed"))
        if not health["ok"]:
            raise AgentError("application_smoke_failed", 409)

    monkeypatch.setattr(execution, "health", check)
    follower = rollout.Follower(service)
    follower.started_services = True
    marker = Path(service.config["maintenance_marker"])
    stop = threading.Event()
    thread = threading.Thread(target=follow_with, args=(follower, stop), daemon=True)
    thread.start()
    try:
        run = rollout.begin(PrimaryService(primary), {"id": "op-out"}, plan_record(new, release_digest))
        run.wait("prepare", timeout=10, code="follower_prepare_failed")
        run.wait("drain", timeout=10, code="follower_drain_failed")
        primary.publish_release(str(new), 2, release_digest)  # Committed: what the node converges to.
        assert run.wait_some("cutover", timeout=10) == {"node-b": "application_smoke_failed"}
        assert service.log[-1] == ("drain", "2-plan")  # Stopped, whatever the pointer names.
        assert run.wait_some("resume", timeout=1, nodes=[]) == {}
        stop.wait(0.3)
        assert marker.exists() and service.active.name == "node-b-old"  # Out of the pool, never serving.
        run.phase("done")
        assert wait_for(lambda: service.coordinator.agent_problem == ("out_of_pool", "2-plan"))
        assert marker.exists() and ("start", "node-b-old") not in service.log  # Never the old release.
        health["ok"] = True
        follower.retry_at = 0.0  # The next attempt, without waiting the minute.
        assert wait_for(lambda: not marker.exists())
    finally:
        stop.set()
        thread.join(5)
    assert service.active.name == "2-plan" and service.coordinator.agent_problem is None


class AdoptingPrimary:
    """A candidate that takes over: its own journal, the probe of its active release."""

    def __init__(self, tmp_path, coordinator, release, applied):
        from deployment_agent.storage import Store

        self.coordinator = coordinator
        self.store = Store(tmp_path / f"{coordinator.settings.node_id}-journal")
        self.release = release
        self.backend = type("Backend", (), {"probe": lambda _self, path: {"applied": applied}})()

    def state(self):
        return {"release": str(self.release)}


def lost_primary(cluster, tmp_path, operation_id):
    """node-a starts a window update, the follower drains, then node-a is lost (#1001)."""
    primary, service, new, release_digest = cluster
    old = service.active
    old_digest = as_release(old)
    primary.publish_release(str(old), 1, old_digest)  # The release the cluster still runs.
    record = plan_record(new, release_digest)
    record["plan"]["applied_migrations"] = [["sk_flows", "0009_submission_definition_version"]]
    stop = threading.Event()
    thread = threading.Thread(target=follow_until, args=(service, stop), daemon=True)
    thread.start()
    try:
        run = rollout.begin(PrimaryService(primary), {"id": operation_id}, record)
        run.wait("prepare", timeout=10, code="follower_prepare_failed")
        run.wait("drain", timeout=10, code="follower_drain_failed")
    finally:
        stop.set()
        thread.join(5)
    primary.release()
    other = coordinator("node-c", tmp_path)
    assert other.try_acquire()
    return other, record["plan"]["applied_migrations"], old


def test_a_new_primary_brings_every_node_back_when_the_migrations_rolled_back(cluster, tmp_path):
    _, service, _, _ = cluster
    other, applied, old = lost_primary(cluster, tmp_path, "op-adopt")
    try:
        assert other.last_rollout()["base_applied"] == applied
        assert rollout.adopt(AdoptingPrimary(tmp_path, other, old, applied)) == "back"
        assert other.rollout_state("op-adopt")["phase"] == "done" and other.problem is None
        rollout.Follower(service).tick()  # Settled: the drained follower converges to the old release.
    finally:
        other.close()
    assert not Path(service.config["maintenance_marker"]).exists()
    assert service.log[-4:] == [
        ("cutover", "node-b-old"),
        ("start", "node-b-old"),
        ("health", "ok"),
        ("active", "node-b-old"),
    ]


def test_a_new_primary_waits_when_the_database_changed_or_a_migration_still_runs(cluster, tmp_path):
    import psycopg

    from deployment_agent.coordination import MIGRATION_LOCK_KEY

    _, service, _, _ = cluster
    other, applied, old = lost_primary(cluster, tmp_path, "op-wait")
    marker = Path(service.config["maintenance_marker"])
    try:
        changed = AdoptingPrimary(tmp_path, other, old, [*applied, ["sk_flows", "0010_next"]])
        assert rollout.adopt(changed) is None
        assert other.problem == "previous_primary_holds_operation"
        with psycopg.connect(OWNER, autocommit=True) as migrating:
            migrating.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
            assert other.migration_running()
            assert rollout.adopt(AdoptingPrimary(tmp_path, other, old, applied)) is None
            assert other.problem == "migration_in_progress"
            # Closing the connection does not wait for the backend to exit, and only then would a
            # session lock go away: release it here so the check below never races it (#1033).
            migrating.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        assert not other.migration_running()
        assert other.rollout_state("op-wait")["phase"] == "drain"  # Nothing settled.
        rollout.Follower(service).tick()
    finally:
        other.close()
    assert marker.exists() and ("start", "node-b-old") not in service.log  # The nodes wait in maintenance.
