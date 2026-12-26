"""Inventory of the deployment agent: cached informative drift and a bounded journal read (#281)."""

from contextlib import nullcontext
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import releases  # noqa: E402
from deployment_agent import service as service_module  # noqa: E402
from deployment_agent.releases import owned_snapshot  # noqa: E402
from deployment_agent.service import DeploymentService  # noqa: E402
from deployment_agent.storage import AgentError, Store, atomic_json, digest  # noqa: E402
from tests.unit.agent_helpers import RELEASE_COMMANDS  # noqa: E402

pytestmark = pytest.mark.posix


# Same approved plan as tests/unit/test_deployment_journal.py (test modules are not importable).
@pytest.fixture
def approved_deployment(tmp_path, monkeypatch):
    source, release = tmp_path / "source", tmp_path / "release"
    source.mkdir()
    release.mkdir()
    (source / "approved.txt").write_text("before")
    (release / "approved.txt").write_text("after")
    source_owned, target_owned = owned_snapshot(source), owned_snapshot(release)
    store = Store(tmp_path / "journal")
    plan = {
        "id": str(uuid4()),
        "generation": 0,
        "action": "install",
        "release": str(release),
        "artifacts": [],
        "migrations": [],
        "applied_migrations": [],
        "migration_targets": [],
    }
    plan["digest"] = digest(plan)
    previous_inventory = {"generation": 0}
    target_inventory = {"generation": 1}
    store.put(
        "plans",
        plan["id"],
        {
            "plan": plan,
            "previous_release": str(source),
            "source_owned_digest": digest(source_owned),
            "owned_files": target_owned,
            "previous_owned_files": source_owned,
            "previous_inventory": previous_inventory,
            "inventory": target_inventory,
        },
    )
    atomic_json(
        store.root / "active.json",
        {
            "release": str(source),
            "inventory": previous_inventory,
            "owned_files": source_owned,
        },
    )
    service = DeploymentService.__new__(DeploymentService)
    service.store = store
    service.worker = None
    service.config = {
        "maintenance_marker": str(tmp_path / "maintenance"),
        "releases_root": str(tmp_path),
        "minimum_free_bytes": 0,
    }
    service.backend = SimpleNamespace(
        active=lambda: source,
        probe=lambda path: {"commands": RELEASE_COMMANDS, "migrations": [], "applied": [], "targets": []},
        drain=lambda *args: None,
        backup=lambda *args: str(tmp_path / "backup.json"),
        logging_to=lambda operation_id: nullcontext(),
        preflight=lambda *args: None,
        database_checks=lambda *args, **kwargs: {"warnings": []},
        configuration_checks=lambda *args: None,
        open_sessions=lambda *args: 0,
    )
    pending = []

    class DeferredWorker:
        def __init__(self, *, target, args, **kwargs):
            self.target, self.args = target, args

        def start(self):
            pending.append(self)

    monkeypatch.setattr(service_module, "threading", SimpleNamespace(Thread=DeferredWorker))
    values = {
        "plan_id": plan["id"],
        "plan_digest": plan["digest"],
        "generation": 0,
        "operation_id": str(uuid4()),
        "actor_id": str(uuid4()),
        "request_id": str(uuid4()),
    }
    return service, values, pending


@pytest.fixture
def counted(monkeypatch):
    calls = []
    real = releases.inventory_files

    def inventory_files(root):
        calls.append(root)
        return real(root)

    monkeypatch.setattr(releases, "inventory_files", inventory_files)
    return calls


@pytest.fixture
def clock(monkeypatch):
    value = [1000.0]
    monkeypatch.setattr(service_module.time, "monotonic", lambda: value[0])
    return value


def source_of(service):
    return Path(service.state()["release"])


def test_inventory_never_hashes_and_wakes_the_drift_loop(approved_deployment, counted, clock):
    """#1164: the request only reads the last result; with none yet it says so and wakes the loop."""
    service, _, _ = approved_deployment
    service.drift_wake = Event()
    result = service.inventory()
    assert counted == [] and result["drift_checked_at"] is None and "error" not in result
    assert service.drift_wake.is_set()


def test_inventory_reads_what_the_loop_hashed(approved_deployment, counted, clock):
    service, _, _ = approved_deployment
    service.refresh_drift()
    first, second = service.inventory(), service.inventory()
    assert len(counted) == 1
    assert "error" not in first and first["drift_checked_at"] == second["drift_checked_at"]
    assert first["drift_checked_at"].endswith("+00:00")


def test_the_loop_rehashes_before_the_interval_and_reports_drift(approved_deployment, counted, clock):
    service, _, _ = approved_deployment
    service.refresh_drift()
    (source_of(service) / "approved.txt").write_text("tampered")
    service.refresh_drift()
    assert "error" not in service.inventory() and len(counted) == 1  # Fresh enough: not hashed again.
    clock[0] += 241  # 80% of the 300 s interval.
    service.refresh_drift()
    assert service.inventory()["error"] == "local_file_drift" and len(counted) == 2


def test_an_old_result_is_answered_and_wakes_the_loop(approved_deployment, counted, clock):
    service, _, _ = approved_deployment
    service.refresh_drift()
    service.drift_wake = Event()
    clock[0] += 301
    assert service.inventory()["drift_checked_at"] is not None and len(counted) == 1
    assert service.drift_wake.is_set()


def test_zero_interval_hashes_in_the_request(approved_deployment, counted, clock):
    """The operator turned the snapshot off: each inventory hashes, as before #1164."""
    service, _, _ = approved_deployment
    service.config["drift_check_interval"] = 0
    service.inventory()
    service.inventory()
    service.refresh_drift()  # The loop does nothing then.
    assert len(counted) == 2


def test_a_new_active_release_drops_the_result_and_wakes_the_loop(approved_deployment, counted, clock):
    service, _, _ = approved_deployment
    service.refresh_drift()
    service.drift_wake = Event()
    state = service.state()
    service._write_active(state["release"], state["inventory"], state["owned_files"])
    assert service.drift_wake.is_set() and service.inventory()["drift_checked_at"] is None
    service.refresh_drift()
    assert len(counted) == 2


def test_active_pointer_conflict_is_never_cached(approved_deployment, counted, clock, tmp_path):
    service, _, _ = approved_deployment
    service.refresh_drift()
    original = service.backend.active
    service.backend.active = lambda: tmp_path / "elsewhere"
    assert service.inventory()["error"] == "active_pointer_conflict"
    service.backend.active = original
    assert "error" not in service.inventory()


def test_preview_still_detects_drift_right_after_cached_inventory(approved_deployment, clock):
    service, _, _ = approved_deployment
    service.refresh_drift()
    service.inventory()
    (source_of(service) / "approved.txt").write_text("tampered")
    with pytest.raises(AgentError, match="local_file_drift"):
        service.preview("uninstall", app_ids=["org.example.app"])


def journal_with(store, count, *, state="succeeded"):
    for index in range(count):
        operation_id = str(uuid4())
        store.put(
            "operations",
            operation_id,
            {
                "id": operation_id,
                "state": state,
                "created_at": f"2026-01-01T00:00:{index:05d}",
                "binding": {"plan_id": "x"},
            },
        )


def test_operations_limit_parses_only_requested_files(tmp_path, monkeypatch):
    store = Store(tmp_path / "journal")
    journal_with(store, 200)
    calls = []
    real = Store.listed  # Listings read through it since #1235 (an unreadable file goes to the quarantine).
    monkeypatch.setattr(Store, "listed", lambda self, path, *args: calls.append(path) or real(self, path, *args))
    rows = store.operations(limit=50)
    assert len(rows) == 50 and len(calls) == 50
    assert [row["created_at"] for row in rows] == sorted((row["created_at"] for row in rows), reverse=True)


def test_operations_without_limit_returns_everything_sorted(tmp_path):
    store = Store(tmp_path / "journal")
    journal_with(store, 12)
    rows = store.operations()
    assert len(rows) == 12
    assert [row["created_at"] for row in rows] == sorted((row["created_at"] for row in rows), reverse=True)


def test_ensure_available_refuses_old_interrupted_operation_with_index(approved_deployment):
    service, _, _ = approved_deployment
    journal_with(service.store, 3)
    old = str(uuid4())
    service.store.put(
        "operations", old, {"id": old, "state": "interrupted", "created_at": "2020-01-01T00:00:00", "binding": {}}
    )
    for _ in range(2):  # The second call reads the index the first one wrote.
        with pytest.raises(AgentError, match="recovery_or_operation_pending"):
            service.ensure_available()
    assert (service.store.root / "operations-index.json").exists()


def test_stale_or_missing_index_is_rebuilt(approved_deployment):
    service, _, _ = approved_deployment
    journal_with(service.store, 2)
    service.ensure_available()
    index = service.store.root / "operations-index.json"
    pending = str(uuid4())
    service.store.put(
        "operations", pending, {"id": pending, "state": "running", "created_at": "2026-02-01T00:00:00", "binding": {}}
    )
    with pytest.raises(AgentError):
        service.ensure_available()  # Missing from the index: read from the file.
    service.store.put(
        "operations", pending, {"id": pending, "state": "succeeded", "created_at": "2026-02-01T00:00:00", "binding": {}}
    )
    service.ensure_available()  # Changed mtime: the new state is read.
    index.write_text("not json")
    service.ensure_available()
    atomic_json(index, {pending: ["succeeded", 0]})
    service.store.put(
        "operations", pending, {"id": pending, "state": "queued", "created_at": "2026-02-01T00:00:00", "binding": {}}
    )
    with pytest.raises(AgentError):
        service.ensure_available()


def test_reads_never_wait_for_a_hash_in_progress(approved_deployment, monkeypatch, clock):
    """#1164: while the loop hashes, inventory answers the last result; two hashes never overlap."""
    service, _, _ = approved_deployment
    service.refresh_drift()
    started, release, calls = Event(), Event(), []
    real = releases.inventory_files

    def slow(root):
        calls.append(root)
        started.set()
        release.wait(5)
        return real(root)

    monkeypatch.setattr(releases, "inventory_files", slow)
    clock[0] += 301
    loops = [Thread(target=service.refresh_drift) for _ in range(2)]
    loops[0].start()
    assert started.wait(5)
    loops[1].start()
    assert service.inventory()["drift_checked_at"] is not None  # Answered while the hash runs.
    release.set()
    for thread in loops:
        thread.join(5)
    assert len(calls) == 1
