"""One configuration on several nodes (#1528), against PostgreSQL: revisions, apply, failure and return.

Two agents in the same process: each has its own instance SQLite and the instance's master key, as two
servers would. The services and backends are fakes that record which revision each start read.
"""

import json
import os
import shutil
import threading
from pathlib import Path

import psycopg
import pytest
from cryptography.fernet import Fernet

from deployment_agent import assembly, execution, instance_config, rollout
from deployment_agent.coordination import ClusterSettings, Coordinator
from deployment_agent.storage import AgentError, atomic_json
from skeleton_protocol.instance import crypto
from skeleton_protocol.instance.store import InstanceStore
from tests.integration.test_agent_coordination import agent_url, runtime_url

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not OWNER, reason="TEST_MIGRATION_DATABASE_URL is required.")
TABLES = ('"primary"', "node", "rollout", "agent_target", "instance_config", "instance_revision", "node_admitted")


class Backend:
    def __init__(self, service):
        self.service = service

    def drain(self, release, operation):
        self.service.log.append(("drain", self.service.copy.store.replica_revision()))

    def cutover(self, release):
        self.service.log.append(("cutover", Path(release).name))

    def start(self, release, operation):
        self.service.log.append(("start", self.service.copy.store.replica_revision()))


class Service:
    def __init__(self, root, node_id, *, role="candidate", url=OWNER, key=None):
        self.root = root / node_id
        (self.root / "instance").mkdir(parents=True)
        (self.root / "releases" / "gen-1").mkdir(parents=True)
        atomic_json(self.root / "releases" / "gen-1" / "inventory.json", {"generation": 1})
        state = self.root / "state"
        for name in ("web", "worker", "scheduler"):
            (state / name).mkdir(parents=True)
            (state / name / "state.json").write_text(json.dumps({"state": "running", "release": "gen-1"}))
        database, key_path = self.root / "instance" / "instance.sqlite3", self.root / "instance" / "master.key"
        if key is not None:
            shutil.copy(key, key_path)
        runtime = self.root / "runtime.env"
        runtime.write_text(
            f"SKELETON_INSTANCE_MODE=replicated\nSKELETON_INSTANCE_DB={database}\n"
            f"SKELETON_INSTANCE_KEY_FILE={key_path}\n"
        )
        runtime.chmod(0o600)
        self.config = {
            "runtime_env_file": str(runtime),
            "maintenance_marker": str(self.root / "maintenance"),
            "drain_marker": str(self.root / "drain"),
            "drain_grace": 0,
            "releases_root": str(self.root / "releases"),
            "service_control": {"state_root": str(state)},
        }
        self.log = []
        self.backend = Backend(self)
        self.copy = instance_config.local_copy(self.config)
        self.coordinator = Coordinator(
            ClusterSettings(node_id=node_id, role=role, preferred=True, database_url=url),
            storage_root=root / "shared",
        )
        self.coordinator.copy = self.copy
        self.coordinator.private_root = self.root
        self.rollout = None

    def state(self):
        return {
            "release": str(self.root / "releases" / "gen-1"),
            "inventory": {"generation": 1},
            "owned_files": {},
        }

    def ensure_available(self):
        return None

    def starts(self):
        return [value for name, value in self.log if name == "start"]


def follow(service, stop):
    follower = rollout.Follower(service)
    follower.started_services = True
    while not stop.is_set():
        follower.tick()
        service.coordinator.heartbeat()
        stop.wait(0.05)


@pytest.fixture
def following():
    """Run the follower's loop of a service in a thread while the test acts on the primary."""
    running = []

    def start(service):
        stop = threading.Event()
        thread = threading.Thread(target=follow, args=(service, stop), daemon=True)
        thread.start()
        running.append((stop, thread))

    yield start
    for stop, thread in running:
        stop.set()
        thread.join(10)


@pytest.fixture
def nodes(tmp_path, monkeypatch):
    monkeypatch.setattr(rollout, "POLL_S", 0.05)
    healthy = {"node-a": True, "node-b": True}

    def health(service, inventory):
        node = service.coordinator.settings.node_id
        bad = service.copy.plain(service.copy.store.settings()).get("default_from_email") == "broken"
        if bad and not healthy[node]:
            raise AgentError("health_check_failed", 409)

    monkeypatch.setattr(execution, "health", health)
    key = tmp_path / "master.key"
    crypto.write_keys(key, [Fernet.generate_key()])
    first = Service(tmp_path, "node-a", key=key)
    second = Service(tmp_path, "node-b", role="follower", url=agent_url(), key=key)
    store = first.copy.store
    store.put("database_url", crypto.encrypt(crypto.load_key(key), runtime_url()), secret=True, source="setup")
    store.put("default_language", "pt-br", secret=False, source="setup")
    try:
        first.coordinator.ensure_schema()
        for table in TABLES:
            first.coordinator._execute(f"DELETE FROM skeleton_deploy.{table}")
        assert first.coordinator.try_acquire()
        instance_config.seed(first)
        first.coordinator.heartbeat()
        second.coordinator.heartbeat()
        yield first, second, healthy
    finally:
        first.coordinator.close()
        second.coordinator.close()


OPEN_ROLLOUTS = "SELECT count(*) FROM skeleton_deploy.rollout WHERE phase <> 'done'"


def save(service, changes, revision=None):
    if revision is None:
        revision = instance_config.overview(service)["revision"]
    return instance_config.change(
        service, {"changes": changes, "expected_revision": revision, "actor_id": "platform:1"}
    )


def test_the_first_revision_is_the_setup_and_a_node_that_was_away_takes_it(nodes, following):
    first, second, _ = nodes
    seen = instance_config.overview(first)
    assert (seen["revision"], seen["applied"], seen["pending"]) == (1, 1, [])
    assert seen["settings"]["database_url"] is None and seen["settings"]["default_language"] == "pt-br"
    assert second.copy.store.replica_revision() == 0
    follower = rollout.Follower(second)
    assert instance_config.converge(second, follower)
    assert second.copy.store.replica_revision() == 1
    assert second.copy.plain(second.copy.store.settings())["database_url"] == runtime_url()
    # The services ran without any copy: they restart to read it.
    assert second.starts() == [1]


def test_a_change_reaches_every_node_only_when_applied(nodes, following):
    first, second, _ = nodes
    instance_config.converge(second, rollout.Follower(second))
    saved = save(first, {"default_language": "en"})
    assert saved == {"revision": 2, "applied": 1}
    seen = instance_config.overview(second)  # A follower may read what its own page shows.
    assert seen["pending"] == ["default_language"] and seen["settings"]["default_language"] == "en"
    assert first.copy.store.settings()["default_language"][0] == "pt-br"
    following(second)
    rollout.restart_cluster(first)
    for service in (first, second):
        assert service.copy.store.settings()["default_language"][0] == "en"
        assert service.starts()[-1] == 2
    seen = instance_config.overview(first)
    assert (seen["applied"], seen["pending"], seen["failure"], seen["applying"]) == (2, [], None, None)


def test_a_second_write_from_the_same_revision_is_refused(nodes):
    first, _, _ = nodes
    save(first, {"default_language": "en"}, 1)
    with pytest.raises(AgentError, match="instance_conflict"):
        save(first, {"default_language": "es"}, 1)
    assert instance_config.overview(first)["settings"]["default_language"] == "en"


def test_a_value_that_stops_the_first_node_never_reaches_the_others(nodes, following):
    first, second, healthy = nodes
    instance_config.converge(second, rollout.Follower(second))
    healthy["node-a"] = False
    save(first, {"default_from_email": "broken"})
    following(second)
    with pytest.raises(AgentError):
        rollout.restart_cluster(first)
    assert first.starts() == [2, 1] and "default_from_email" not in first.copy.store.settings()
    assert second.starts() == [1]
    seen = instance_config.overview(first)
    assert (seen["applied"], seen["pending"]) == (1, ["default_from_email"])
    assert seen["failure"]["node"] == "node-a" and seen["failure"]["code"] == "health_check_failed"


def test_a_failure_on_the_second_node_takes_the_first_one_back(nodes, following):
    first, second, healthy = nodes
    instance_config.converge(second, rollout.Follower(second))
    healthy["node-b"] = False
    save(first, {"default_from_email": "broken"})
    following(second)
    with pytest.raises(AgentError):
        rollout.restart_cluster(first)
    assert first.starts() == [2, 1] and second.starts() == [1, 2, 1]
    assert instance_config.overview(first)["failure"]["node"] == "node-b"
    # The value is corrected and applied again from where the person left it.
    save(first, {"default_from_email": "right"})
    rollout.restart_cluster(first)
    assert second.copy.store.settings()["default_from_email"][0] == "right"
    assert instance_config.overview(first)["failure"] is None


def test_a_node_does_nothing_in_a_restart_before_its_turn(nodes, following, monkeypatch):
    """The answer to what it did before its turn arrived after it, and passed for the restart's failure (#1540)."""
    first, second, _ = nodes
    instance_config.converge(second, rollout.Follower(second))
    turn, ticks, early, answers = threading.Event(), threading.Semaphore(0), [], []
    acknowledge, set_phase = second.coordinator.acknowledge, first.coordinator.set_rollout_phase
    restart_here, tick = rollout._restart_here, rollout.Follower.tick

    def check(service, name, release_digest):  # Its answer leaves only after the primary named the turn.
        early.append(name)
        turn.wait(10)
        raise AgentError("invalid_state", 409)

    def answered(operation_id, phase, *args, **kwargs):
        answers.append(phase)
        acknowledge(operation_id, phase, *args, **kwargs)

    def ticked(follower):
        ticks.release()
        tick(follower)

    def here(*args):
        """The primary's own restart, only after the node read the announced row (or is held in its check)."""
        while ticks.acquire(blocking=False):
            pass
        for _ in range(2):
            ticks.acquire(timeout=1)
        restart_here(*args)

    def named(operation_id, phase, *, current_node=None):
        set_phase(operation_id, phase, current_node=current_node)
        if current_node:
            turn.set()

    monkeypatch.setattr(assembly, "local_release", check)
    monkeypatch.setattr(second.coordinator, "acknowledge", answered)
    monkeypatch.setattr(first.coordinator, "set_rollout_phase", named)
    monkeypatch.setattr(rollout, "_restart_here", here)
    monkeypatch.setattr(rollout.Follower, "tick", ticked)
    save(first, {"default_language": "en"})
    following(second)
    rollout.restart_cluster(first)
    assert early == [] and answers == ["restarted"]
    assert second.copy.store.settings()["default_language"][0] == "en"
    assert instance_config.overview(first)["failure"] is None


def test_a_restart_takes_only_the_revision_the_person_saw(nodes, following):
    """A change saved after the page opened never goes along; a restart asked elsewhere leaves it waiting."""
    first, second, _ = nodes
    instance_config.converge(second, rollout.Follower(second))
    save(first, {"default_language": "en"})
    for seen in (1, 3, True, "2"):
        with pytest.raises(AgentError, match="instance_conflict"):
            rollout.restart_cluster(first, revision=seen)
    assert first.log == [] and first.coordinator.query_one(OPEN_ROLLOUTS) == (0,)
    following(second)
    rollout.restart_cluster(first, revision=None)
    assert first.starts() == [1] and first.copy.store.settings()["default_language"][0] == "pt-br"
    assert instance_config.overview(first)["pending"] == ["default_language"]
    rollout.restart_cluster(first, revision=2)
    assert instance_config.overview(first)["applied"] == 2


def test_a_restart_that_changes_nothing_keeps_the_last_failure_and_records_none(nodes):
    first, _, healthy = nodes
    first.coordinator._execute("DELETE FROM skeleton_deploy.node WHERE node_id = 'node-b'")
    healthy["node-a"] = False
    save(first, {"default_from_email": "broken"})
    with pytest.raises(AgentError):
        rollout.restart_cluster(first)
    failure = instance_config.overview(first)["failure"]
    assert failure["revision"] == 2
    rollout.restart_cluster(first, revision=None)
    assert instance_config.overview(first)["failure"] == failure


def test_a_restart_during_a_key_rotation_is_refused_and_leaves_nothing_open(nodes, monkeypatch):
    """The refusal used to leave its row unsettled, and the instance refused every write from then on (#1531)."""
    from deployment_agent import rotation

    first, _, _ = nodes
    rotation.start(first, {"actor_id": "platform:1"})
    with pytest.raises(AgentError, match="instance_key_rotating"):
        rollout.restart_cluster(first)
    assert first.coordinator.query_one(OPEN_ROLLOUTS) == (0,)
    first.coordinator._execute("UPDATE skeleton_deploy.instance_config SET rotation = '', rotation_key = ''")

    def stopped(*args):
        raise AgentError("not_primary", 409)

    monkeypatch.setattr(instance_config.Apply, "target", stopped)
    with pytest.raises(AgentError, match="not_primary"):
        rollout.restart_cluster(first)
    assert first.coordinator.query_one(OPEN_ROLLOUTS) == (0,)


def test_a_revision_that_stops_halfway_leaves_nothing_behind(nodes, monkeypatch):
    """Alone in the table, the number would be taken and every later write would fail."""
    first, _, _ = nodes
    insert = instance_config._insert

    def lost(coordinator, *args):
        insert(coordinator, *args)
        coordinator.primary_execute("SELECT 1/0")

    monkeypatch.setattr(instance_config, "_insert", lost)
    with pytest.raises(AgentError, match="not_primary"):
        save(first, {"default_language": "en"})
    monkeypatch.undo()
    assert not first.coordinator.is_primary and first.coordinator.try_acquire()
    assert first.coordinator.query_all("SELECT revision FROM skeleton_deploy.instance_revision") == [(1,)]
    assert save(first, {"default_language": "es"})["revision"] == 2


def test_the_ca_of_a_candidate_that_was_away_never_becomes_the_instances(nodes):
    first, _, _ = nodes
    first.copy.write_ca("-----BEGIN CERTIFICATE-----\nnew\n")
    instance_config.seed(first)
    assert instance_config.overview(first)["revision"] == 2
    first.coordinator._execute("UPDATE skeleton_deploy.instance_config SET applied = 2")
    first.copy.write_ca("-----BEGIN CERTIFICATE-----\nold\n")  # Its copy is still revision 1.
    instance_config.seed(first)
    assert instance_config.overview(first)["revision"] == 2
    assert instance_config.converge(first, rollout.Follower(first)) and "new" in first.copy.ca()


def test_an_address_that_does_not_answer_stops_nothing(nodes):
    first, _, _ = nodes
    key = crypto.load_key(first.copy.key_path)
    save(first, {"database_url": crypto.encrypt(key, "postgres://u:p@127.0.0.1:1/x")})
    first.coordinator._execute("DELETE FROM skeleton_deploy.node WHERE node_id = 'node-b'")
    with pytest.raises(AgentError, match="instance_database_unreachable"):
        rollout.restart_cluster(first)
    assert first.log == []
    assert instance_config.overview(first)["failure"]["code"] == "instance_database_unreachable"


def test_the_saved_change_can_be_discarded_and_its_number_never_comes_back(nodes):
    first, _, _ = nodes
    save(first, {"default_language": "en"})
    body = {"expected_revision": 2, "actor_id": "platform:1"}
    assert instance_config.discard(first, body) == {"revision": 1, "applied": 1}
    with pytest.raises(AgentError, match="instance_conflict"):
        instance_config.discard(first, body)
    assert save(first, {"default_language": "es"})["revision"] == 3


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"nothing": "x"}, "unknown_instance_key"),
        ({"database_url": None}, "instance_key_required"),
        ({"default_language": "a\nb"}, "invalid_instance_change"),
        ({"default_language": 3}, "invalid_instance_change"),
        ({}, "invalid_instance_change"),
        ({"database_url": "postgres://in:clear@db.example.com/x"}, "instance_key_mismatch"),
    ],
)
def test_the_agent_refuses_what_the_page_would_not_send(nodes, changes, code):
    first, _, _ = nodes
    with pytest.raises(AgentError, match=code):
        save(first, changes, 1)
    assert instance_config.overview(first)["revision"] == 1


def test_a_secret_of_another_key_never_reaches_the_file(nodes, tmp_path):
    first, second, _ = nodes
    crypto.write_keys(second.copy.key_path, [Fernet.generate_key()])
    follower = rollout.Follower(second)
    assert instance_config.converge(second, follower) is False  # Still without any copy: nothing may start.
    assert second.coordinator.agent_problem == ("instance_key_mismatch", "")
    assert second.copy.store.settings() == {}


def test_the_roles_of_the_revisions(nodes):
    """The runtime role never reads the schema; the followers' role reads the revisions and never writes them."""
    nodes[0].coordinator.assert_primary()
    with psycopg.connect(runtime_url(), autocommit=True) as runtime:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            runtime.execute("SELECT * FROM skeleton_deploy.instance_revision")
    with psycopg.connect(agent_url(), autocommit=True) as follower:
        assert follower.execute("SELECT count(*) FROM skeleton_deploy.instance_revision").fetchone() == (1,)
        for statement in (
            "INSERT INTO skeleton_deploy.instance_revision (revision, settings, ca, key_id, author, epoch)"
            " VALUES (9, '{}', '', '', '', 1)",
            "UPDATE skeleton_deploy.instance_config SET applied = 9",
            "DELETE FROM skeleton_deploy.instance_revision",
            "SELECT * FROM skeleton_deploy.node_join",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                follower.execute(statement)


def test_only_ciphertext_is_in_the_database(nodes):
    first, _, _ = nodes
    row = first.coordinator.query_one("SELECT settings::text FROM skeleton_deploy.instance_revision")
    assert "database_url" in row[0] and runtime_url() not in row[0] and "ci-runtime" not in row[0]


def test_the_ca_file_of_the_server_is_taken_once(tmp_path):
    key, ca = tmp_path / "instance" / "master.key", tmp_path / "ca.crt"
    key.parent.mkdir()
    crypto.write_keys(key, [Fernet.generate_key()])
    environ = {
        "SKELETON_INSTANCE_DB": str(tmp_path / "instance" / "instance.sqlite3"),
        "SKELETON_INSTANCE_KEY_FILE": str(key),
        "SKELETON_CA_FILE": str(ca),
    }
    copy = instance_config.LocalCopy(Path(environ["SKELETON_INSTANCE_DB"]), key)
    for text, kept in (("one", "one"), ("one", "from-a-revision"), ("two", "two")):
        ca.write_text(f"-----BEGIN CERTIFICATE-----\n{text}\n")
        instance_config.prepare_local(environ)
        assert kept in copy.ca()
        copy.write_ca("-----BEGIN CERTIFICATE-----\nfrom-a-revision\n")
    Path(environ["SKELETON_CA_FILE"]).write_bytes(b"\xff\xfe")
    with pytest.raises(AgentError, match="instance_ca_unreadable"):
        instance_config.prepare_local(environ)


def test_the_first_node_takes_the_new_addresses_once(tmp_path):
    key = tmp_path / "instance" / "master.key"
    key.parent.mkdir()
    environ = {
        "SKELETON_INSTANCE_DB": str(tmp_path / "instance" / "instance.sqlite3"),
        "SKELETON_INSTANCE_KEY_FILE": str(key),
        "SKELETON_RUNTIME_DATABASE_URL": "postgres://r:p@db.example.com/x?sslmode=require",
        "SKELETON_BILLING_ENABLED": "true",
    }
    with pytest.raises(AgentError, match="instance_key_missing"):
        instance_config.prepare_local(environ)
    crypto.write_keys(key, [Fernet.generate_key()])
    store = InstanceStore(Path(environ["SKELETON_INSTANCE_DB"]))
    store.put(
        "database_url", crypto.encrypt(crypto.load_key(key), "postgres://r:p@postgres/x"), secret=True, source="s"
    )
    instance_config.prepare_local(environ)
    copy = instance_config.LocalCopy(Path(environ["SKELETON_INSTANCE_DB"]), key)
    assert copy.plain(store.settings()) == {
        "database_url": environ["SKELETON_RUNTIME_DATABASE_URL"],
        "billing_enabled": "true",
    }
    store.replace_all(store.settings(), revision=1, source="test")
    instance_config.prepare_local({**environ, "SKELETON_RUNTIME_DATABASE_URL": "postgres://r:p@old/x"})
    assert copy.plain(store.settings())["database_url"] == environ["SKELETON_RUNTIME_DATABASE_URL"]
