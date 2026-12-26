"""Cross-platform unit tests for K4 (#918): cluster_restart lock/journal, update_cluster timeout, rollback lock."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from deployment_agent import rollout, selfupdate, storage
from deployment_agent.service import DeploymentService
from deployment_agent.storage import AgentError


def test_cluster_restart_acquires_deployment_lock_and_journals_operation(tmp_path, monkeypatch):
    locks, announced = [], []

    @contextmanager
    def tracking_lock(root, *, blocking=False):
        locks.append((Path(root), blocking))
        yield

    def begin(cls, service, op, record, *, mode="window", phase="prepare"):
        announced.append((mode, phase))
        return SimpleNamespace(nodes=[], phase=lambda _p: None)

    monkeypatch.setattr(storage, "deployment_lock", tracking_lock)
    monkeypatch.setattr(rollout, "roll_local", lambda *args, **kwargs: None)
    monkeypatch.setattr(rollout.Rollout, "begin", classmethod(begin))

    stored = {}
    root = tmp_path / "journal"
    root.mkdir()
    service = DeploymentService.__new__(DeploymentService)
    service.config = {}  # No service_control: no status page to publish (#1006).
    service.coordinator = SimpleNamespace(
        assert_primary=lambda: None,
        settings=SimpleNamespace(node_id="node-a"),
    )
    service.store = SimpleNamespace(
        root=root,
        put=lambda col, key, val: stored.__setitem__(key, dict(val)),
        get=lambda col, key: stored[key],
    )
    service.ensure_available = lambda: None
    service.state = lambda: {
        "release": str(tmp_path / "rel-1"),
        "inventory": {"generation": 1},
        "owned_files": {},
    }
    result = rollout.restart_cluster(service)
    assert result["state"] == "restarted"
    assert locks == [(root, False)]
    assert announced == [("rolling", "restart")]  # Nothing to prepare: a node acts only on its turn (#1540).
    op = stored[result["operation_id"]]
    assert op["action"] == "cluster_restart"
    assert op["state"] == "succeeded"


def test_cluster_restart_translates_deployment_busy_to_cluster_busy(tmp_path, monkeypatch):
    @contextmanager
    def busy_lock(root, *, blocking=False):
        raise AgentError("deployment_busy", 409)
        yield

    monkeypatch.setattr(storage, "deployment_lock", busy_lock)
    service = DeploymentService.__new__(DeploymentService)
    service.config = {}  # No service_control: no status page to publish (#1006).
    service.coordinator = SimpleNamespace(assert_primary=lambda: None)
    service.store = SimpleNamespace(root=tmp_path)
    with pytest.raises(AgentError) as exc:
        service.cluster_restart()
    assert (exc.value.code, exc.value.status) == ("cluster_busy", 409)


def test_update_cluster_aborts_primary_when_followers_do_not_converge(tmp_path, monkeypatch):
    import threading

    monkeypatch.setattr(selfupdate, "CLUSTER_WAIT_S", 0.02)
    monkeypatch.setattr(selfupdate, "CLUSTER_POLL_S", 0.005)
    monkeypatch.setattr(
        selfupdate,
        "deployment_lock",
        contextmanager(lambda root, blocking=False: (yield)),
    )
    verified = SimpleNamespace(digest="a" * 64, manifest={"agent": {"version": "0.11.0"}})
    monkeypatch.setattr(selfupdate, "_verified", lambda cfg, path: verified)
    monkeypatch.setattr(selfupdate, "_core_publisher", lambda svc: "pub")
    monkeypatch.setattr(selfupdate, "check_release", lambda cfg, v, core_publisher: {})

    switched = []
    restarts = []
    monkeypatch.setattr(selfupdate, "build_version", lambda *a, **kw: switched.append("built"))
    monkeypatch.setattr(selfupdate, "switch", lambda *a, **kw: switched.append("switched"))

    root = tmp_path / "agent-root"
    root.mkdir()
    coord = SimpleNamespace(
        settings=SimpleNamespace(node_id="node-a"),
        problem=None,
        is_primary=True,
        artifact=lambda value: {"kind": "release", "origin": {"type": "blob"}, "size": 1},  # Recorded (#936).
        set_agent_target=lambda v, d: None,
        nodes=lambda: [
            {"node_id": "node-a", "alive": True, "agent_version": "0.10.0"},
            {"node_id": "node-b", "alive": True, "agent_version": "0.10.0"},
        ],
    )
    service = SimpleNamespace(
        config={"agent_root": str(root)},
        coordinator=coord,
        store=SimpleNamespace(root=tmp_path, path=lambda col, key: tmp_path / key),
        ensure_agent_changeable=lambda: None,
        request_restart=lambda: restarts.append(True),
    )
    res = selfupdate.update_cluster(service, "a" * 64)
    assert res == {"state": "rolling", "version": "0.11.0"}
    worker = next(t for t in threading.enumerate() if t.name == "deployment-agent-update")
    worker.join(5)
    assert coord.problem == "agent_update_followers_timeout"
    assert switched == []
    assert restarts == []


def test_rollback_acquires_deployment_lock(tmp_path, monkeypatch):
    locks = []

    @contextmanager
    def tracking_lock(root, *, blocking=False):
        locks.append((Path(root), blocking))
        yield

    monkeypatch.setattr(selfupdate, "deployment_lock", tracking_lock)
    root = tmp_path / "agent-root"
    prev_dir = root / "versions" / "0.9.0-aaaaaaaaaaaa"
    prev_dir.mkdir(parents=True)
    (prev_dir / "READY").write_text("ok", encoding="utf-8")
    (root / "state.json").write_text(
        json.dumps({"current": "0.10.0-bbbbbbbbbbbb", "previous": "0.9.0-aaaaaaaaaaaa"}),
        encoding="utf-8",
    )
    swapped = []
    monkeypatch.setattr(os, "symlink", lambda target, link: swapped.append((target, link)))
    monkeypatch.setattr(os, "replace", lambda src, dst: swapped.append(("replace", Path(dst).name)))
    storage_root = tmp_path / "state"
    storage_root.mkdir()
    result = selfupdate.rollback({"agent_root": str(root), "storage_root": str(storage_root)})
    assert result["version"] == "0.9.0"
    assert locks == [(storage_root, True)]
    assert swapped[0][0] == "versions/0.9.0-aaaaaaaaaaaa"
