"""``GET /cluster`` from the snapshot the coordination loop keeps (#1164): no query, no wait."""

import threading
from pathlib import Path

import pytest

from deployment_agent.coordination import ClusterSettings, Coordinator
from deployment_agent.storage import log_request


def coordinator(tmp_path, connect):
    settings = ClusterSettings(node_id="node-a", role="candidate", preferred=True, database_url="postgresql://x/y")
    return Coordinator(settings, storage_root=Path(tmp_path), connect=connect)


def refuse(url):
    raise AssertionError("the database was asked")


def test_before_the_first_tick_only_what_the_node_knows(tmp_path):
    snapshot = coordinator(tmp_path, refuse).snapshot()
    assert snapshot == {
        "mode": "cluster",
        "node_id": "node-a",
        "role": "candidate",
        "is_primary": False,
        "primary": None,
        "nodes": [],
        "problem": None,
        "agent_target": None,
        "checked_at": None,
    }


def test_the_snapshot_is_built_by_the_loop_and_read_without_the_lock(tmp_path, monkeypatch, subtests):
    node = coordinator(tmp_path, refuse)
    built = {"primary": {"node_id": "node-a", "epoch": 3}, "nodes": [{"node_id": "node-a", "alive": True}]}
    monkeypatch.setattr(node, "status", lambda: {"mode": "cluster", "is_primary": True, **built})
    node.refresh_snapshot()
    with subtests.test("the loop's answer, with when it was built"):
        snapshot = node.snapshot()
        assert snapshot["primary"] == built["primary"] and snapshot["checked_at"].endswith("+00:00")
    with subtests.test("a copy: the caller never changes the next answer"):
        snapshot["nodes"].clear()
        assert node.snapshot()["nodes"] == built["nodes"]
    with subtests.test("never waits for the coordinator's lock"):
        answered = []
        node._lock.acquire()
        try:
            reader = threading.Thread(target=lambda: answered.append(node.snapshot()))
            reader.start()
            reader.join(2)
        finally:
            node._lock.release()
        assert answered and answered[0]["is_primary"] is True
    with subtests.test("a failed refresh keeps the last snapshot"):
        monkeypatch.setattr(node, "status", lambda: (_ for _ in ()).throw(OSError("database down")))
        with pytest.raises(OSError):
            node.refresh_snapshot()
        assert node.snapshot()["primary"] == built["primary"]


def test_reads_are_logged_with_route_and_duration_only(capsys):
    log_request("GET", "/plans/11111111-2222-4333-8444-555555555555", 12.345)
    log_request("GET", "/operations/" + "a" * 64, 1)
    lines = capsys.readouterr().err.splitlines()
    assert '"route": "/plans/{id}"' in lines[0] and '"duration_ms": 12.3' in lines[0]
    assert '"route": "/operations/{id}"' in lines[1] and "aaaa" not in lines[1]
