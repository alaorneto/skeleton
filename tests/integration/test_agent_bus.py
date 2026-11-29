"""The bus between agents in PostgreSQL (#933): requests, blobs and notices, without the channel.

A candidate coordinator (owner credential) is the primary; a follower coordinator connects as
``skeleton_agent`` (``TEST_AGENT_DATABASE_URL``). The primary runs the follower's requests with a
fake service, so this needs neither the control socket nor Django. Schema ``skeleton_deploy`` comes
from ``deploy/postgres/bootstrap.sql``; each test empties its tables.
"""

import hashlib
import os
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

import psycopg
import pytest

from deployment_agent import bus as bus_module
from deployment_agent.bus import Bus, valid_notice
from deployment_agent.coordination import ClusterSettings, Coordinator, clean_services, read_services
from deployment_agent.storage import AgentError

OWNER = os.environ.get("TEST_MIGRATION_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not OWNER, reason="TEST_MIGRATION_DATABASE_URL is required.")
# The control routes import the agent server (Unix socket): Linux or macOS, as in CI.
posix = pytest.mark.skipif(os.name != "posix", reason="O servidor do agente exige um sistema POSIX.")


def agent_url():
    url = os.environ.get("TEST_AGENT_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_AGENT_DATABASE_URL is required for the followers' role.")
    return urlsplit(url)._replace(path=urlsplit(OWNER).path).geturl()


class Service:
    """The routes a forwarded request reaches; records what ran and from which node."""

    def __init__(self):
        self.calls = []
        self.uploads = []

    def upload(self, data):
        self.uploads.append(data)
        return {"digest": hashlib.sha256(data).hexdigest()}

    def inventory(self):
        return {"generation": 7}

    def check_updates(self):
        self.calls.append("check")
        return {"checked": True}


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    made = []

    def coordinator(node_id, role, url):
        settings = ClusterSettings(node_id=node_id, role=role, preferred=True, database_url=url)
        made.append(Coordinator(settings, storage_root=tmp_path / "shared"))
        return made[-1]

    primary = coordinator("node-a", "candidate", OWNER)
    primary.ensure_schema()
    for table in ('"primary"', "node", "request", "blob_meta"):
        primary._execute(f"DELETE FROM skeleton_deploy.{table}")
    assert primary.try_acquire()
    follower = coordinator("node-b", "follower", agent_url())
    service = Service()
    stop = threading.Event()
    primary_bus = Bus(primary, max_upload_bytes=4 * 1024 * 1024)
    follower_bus = Bus(follower, max_upload_bytes=4 * 1024 * 1024)
    runner = threading.Thread(target=bus_module.run_requests, args=(service, None, primary_bus, stop), daemon=True)
    runner.start()
    yield SimpleNamespace(
        primary=primary, follower=follower, service=service, bus=follower_bus, primary_bus=primary_bus
    )
    stop.set()
    runner.join(5)
    for item in made:
        item.close()


@posix
def test_a_follower_request_runs_on_the_primary_with_the_node_of_the_row(cluster):
    assert cluster.bus.should_forward("POST", "/catalog/check")
    assert not cluster.bus.should_forward("GET", "/inventory") and not cluster.bus.should_forward("GET", "/cluster")
    assert cluster.bus.forward("POST", "/catalog/check", {}) == {"checked": True}
    assert cluster.service.calls == ["check"]
    status, node = cluster.primary.query_one("SELECT status, node_id FROM skeleton_deploy.request")
    assert (status, node) == (200, "node-b")


@posix
def test_an_error_of_the_primary_comes_back_with_its_code_and_status(cluster):
    with pytest.raises(AgentError) as refused:
        cluster.bus.forward("POST", "/unknown", {})
    assert (refused.value.code, refused.value.status) == ("not_found", 404)


def test_an_upload_travels_as_a_blob_checked_and_removed(cluster):
    data = os.urandom(3 * 1024 * 1024 + 17)  # Four chunks.
    assert cluster.bus.forward("POST", "/uploads", data) == {"digest": hashlib.sha256(data).hexdigest()}
    assert cluster.service.uploads == [data]
    assert cluster.primary.query_one("SELECT count(*) FROM skeleton_deploy.blob_meta")[0] == 0
    with pytest.raises(AgentError, match="request_too_large"):
        cluster.bus.put_blob(b"x" * (4 * 1024 * 1024 + 1), "upload")


def test_a_tampered_blob_is_refused(cluster):
    digest = cluster.bus.put_blob(b"package bytes", "artifact")
    with psycopg.connect(OWNER, autocommit=True) as admin:
        admin.execute("UPDATE skeleton_deploy.blob SET data = 'other bytes!!' WHERE digest = %s", (digest,))
    with pytest.raises(AgentError, match="package_verification_failed"):
        cluster.primary_bus.read_blob(digest)


def test_without_a_primary_or_an_answer_the_follower_says_so(cluster, monkeypatch):
    cluster.primary.release()
    cluster.primary._execute('DELETE FROM skeleton_deploy."primary"')
    with pytest.raises(AgentError) as missing:
        cluster.bus.forward("POST", "/catalog/check", {})
    assert (missing.value.code, missing.value.status) == ("no_primary", 503)
    # A primary row but nobody serving: the follower gives up and closes its request.
    cluster.primary._execute(
        'INSERT INTO skeleton_deploy."primary" (id, node_id, epoch, acquired_at, renewed_at) VALUES (1, %s, 9, now(), now())',
        ("node-z",),
    )
    clock = [0.0]
    monkeypatch.setattr(bus_module, "FORWARD_TIMEOUT_S", 0.5)
    late = Bus(cluster.follower, clock=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + 1))
    with pytest.raises(AgentError) as unreachable:
        late.forward("POST", "/catalog/check", {})
    assert (unreachable.value.code, unreachable.value.status) == ("primary_unreachable", 503)
    assert cluster.primary.query_one("SELECT state, status FROM skeleton_deploy.request")[0:2] == ("done", 504)


def test_a_follower_ahead_of_a_primary_before_the_bus_says_it_is_upgrading(cluster, monkeypatch):
    """#938: during the agent update the followers arrive first; an old primary never reads the bus."""
    primary_id = cluster.primary.settings.node_id
    cluster.primary.agent_version = "0.11.0"
    cluster.primary.heartbeat()
    monkeypatch.setattr(cluster.follower, "agent_version", "0.12.0")
    with pytest.raises(AgentError) as upgrading:
        cluster.bus.forward("POST", "/catalog/check", {})
    assert (upgrading.value.code, upgrading.value.status) == ("primary_upgrading", 503)
    assert cluster.primary.query_one("SELECT count(*) FROM skeleton_deploy.request")[0] == 0  # Nothing queued.
    # Same version on both (a branch before its release) or a primary already on the bus: forwarded.
    for theirs, ours in (("0.11.0", "0.11.0"), ("0.12.0", "0.12.1"), ("", "0.12.0")):
        cluster.primary.agent_version = theirs
        cluster.primary.heartbeat()
        monkeypatch.setattr(cluster.follower, "agent_version", ours)
        assert not cluster.bus._primary_is_older({"node_id": primary_id}), (theirs, ours)


def test_the_fifth_concurrent_forward_is_refused(cluster):
    taken = [cluster.bus._forwards.acquire(blocking=False) for _ in range(4)]
    assert all(taken)
    with pytest.raises(AgentError) as busy:
        cluster.bus.forward("POST", "/catalog/check", {})
    assert (busy.value.code, busy.value.status) == ("too_many_forwarded_requests", 503)


def test_notices_carry_no_data_and_wake_a_listener(cluster):
    assert valid_notice("request") and valid_notice("rollout") and valid_notice("agent_target")
    assert valid_notice("response:12345678-1234-1234-1234-123456789abc")
    assert not valid_notice('{"secret": 1}') and not valid_notice("response:x")
    with pytest.raises(ValueError):
        cluster.primary.notice("payload with data")
    assert cluster.bus.wait(0.1) in ([], ["request"])  # Starts listening.
    started = time.monotonic()
    threading.Timer(0.2, lambda: cluster.primary.notice("rollout")).start()
    assert "rollout" in cluster.bus.wait(5)
    assert time.monotonic() - started < 4


def test_the_runtime_role_never_reads_the_bus(cluster):
    with psycopg.connect(os.environ["TEST_DATABASE_URL"], autocommit=True) as runtime:
        for table in ("request", "blob", "blob_meta", "artifact"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                runtime.execute(f"SELECT 1 FROM skeleton_deploy.{table} LIMIT 1")


def test_each_node_reports_its_services_without_pid_or_paths(cluster, tmp_path):
    from deployment_agent.control import write_json

    write_json(
        tmp_path / "state" / "web" / "state.json", {"id": "1", "state": "running", "release": "/releases/r7", "pid": 12}
    )
    write_json(tmp_path / "state" / "worker" / "state.json", {"id": "1", "state": "bogus", "release": "/x"})
    services = read_services(tmp_path / "state")
    assert services == {"web": {"state": "running", "release": "r7"}}
    cluster.follower.heartbeat(release="r7", generation=7, services=services)
    node = next(node for node in cluster.primary.nodes() if node["node_id"] == "node-b")
    assert node["services"] == {"web": {"state": "running", "release": "r7"}}
    assert clean_services({"web": {"state": "running", "pid": 1, "release": "/a/b"}}) == {
        "web": {"state": "running", "release": "b"}
    }


def test_old_requests_and_orphan_blobs_are_cleaned(cluster):
    cluster.bus.put_blob(b"orphan", "upload")
    cluster.primary._execute(
        "INSERT INTO skeleton_deploy.request (id, node_id, method, path, state, status, answered_at, created_at)"
        " VALUES (gen_random_uuid(), 'node-b', 'GET', '/x', 'done', 200, now() - interval '2 hours',"
        " now() - interval '2 hours')"
    )
    cluster.primary._execute("UPDATE skeleton_deploy.blob_meta SET created_at = now() - interval '2 hours'")
    cluster.primary_bus.cleanup()
    assert cluster.primary.query_one("SELECT count(*) FROM skeleton_deploy.request WHERE path = '/x'")[0] == 0
    assert cluster.primary.query_one("SELECT count(*) FROM skeleton_deploy.blob_meta")[0] == 0


def test_a_node_reports_why_it_did_not_reach_the_agent_target(cluster):
    """#937: the closed code and the target it refers to; anything else is not recorded."""
    cluster.follower.heartbeat(problem=("artifact_source_unreachable", "a" * 64))
    node = next(node for node in cluster.primary.nodes() if node["node_id"] == "node-b")
    assert (node["problem"], node["problem_target"]) == ("artifact_source_unreachable", "a" * 64)
    cluster.follower.heartbeat(problem=("Not a code!", "a" * 64))
    node = next(node for node in cluster.primary.nodes() if node["node_id"] == "node-b")
    assert (node["problem"], node["problem_target"]) == ("", "")
    status = cluster.primary.status()
    assert "agent_target" in status and all("problem" in node for node in status["nodes"])
