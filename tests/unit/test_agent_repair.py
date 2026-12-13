"""Repairs from the screen (#1234): prune, cancel a preparation, restart services, rebuild the active release."""

import hashlib
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import releases, repair  # noqa: E402
from deployment_agent.backends import Backend  # noqa: E402
from deployment_agent.releases import owned_snapshot  # noqa: E402
from deployment_agent.storage import AgentError, Store, atomic_json  # noqa: E402
from tests.unit.agent_helpers import bare_service, journal_operation  # noqa: E402

pytestmark = pytest.mark.posix
ACTOR = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def service(tmp_path):
    result = bare_service(tmp_path)
    Path(result.config["releases_root"]).mkdir()
    result.health = lambda inventory: None
    result.wake_drift_check = lambda: None
    return result


def history(service):
    return repair.history(service)["repairs"]


# ------------------------------------------------------------------------- cancel a preparation


def preparing(service):
    plan_id = str(uuid4())
    service.store.put("plans", plan_id, {"state": "preparing", "request": {"action": "x"}, "generation": 0})
    return plan_id


def test_a_preparing_plan_is_cancelled_and_frees_new_previews(service):
    plan_id = preparing(service)
    service.backend.cancel = lambda run_id: False
    with pytest.raises(AgentError, match="recovery_or_operation_pending"):
        service.ensure_available()
    assert repair.cancel_preparation(service, plan_id, actor_id=ACTOR)["state"] == "cancelled"
    record = service.store.get("plans", plan_id)
    assert (record["state"], record["error"]) == ("failed", "preparation_cancelled")
    service.ensure_available()  # Free again.
    second = preparing(service)
    assert repair.cancel_preparation(service, None, actor_id=ACTOR)["state"] == "cancelled"  # The one preparing.
    assert service.store.get("plans", second)["error"] == "preparation_cancelled"
    assert [(entry["kind"], entry["actor_id"], entry["result"]) for entry in history(service)] == [
        ("cancel_preparation", ACTOR, "done")
    ] * 2
    with pytest.raises(AgentError, match="plan_not_preparing"):
        repair.cancel_preparation(service, plan_id, actor_id=ACTOR)
    assert history(service)[0]["result"] == "plan_not_preparing"


def test_a_cancelled_run_stops_its_command_and_every_one_after(tmp_path):
    store = Store(tmp_path / "journal")
    backend = Backend({"storage_root": str(store.root), "command_timeout": 60}, store)
    run = str(uuid4())
    started = threading.Event()
    outcome = {}

    def prepare():
        with backend.logging_to(run):
            started.set()
            try:
                backend.run(["sleep", "30"], env={"PATH": "/usr/bin:/bin"}, code="install_failed")
            except AgentError as error:
                outcome["first"] = error.code
            try:
                backend.run(["true"], env={"PATH": "/usr/bin:/bin"}, code="check_failed")
            except AgentError as error:
                outcome["second"] = error.code

    thread = threading.Thread(target=prepare)
    thread.start()
    started.wait(5)
    for _attempt in range(50):
        if backend.cancel(run):
            break
        threading.Event().wait(0.1)
    thread.join(10)
    assert outcome == {"first": "preparation_cancelled", "second": "preparation_cancelled"}
    assert not backend.cancelled(run)  # The run ended: nothing lingers.


def test_a_cancel_between_the_check_and_the_start_kills_the_command_as_it_starts(tmp_path, monkeypatch):
    """The window between the cancelled() check and registering the child (#1272): no timing."""
    from deployment_agent import backends

    store = Store(tmp_path / "journal")
    backend = Backend({"storage_root": str(store.root), "command_timeout": 60}, store)
    run = str(uuid4())
    started = []
    real_popen = subprocess.Popen

    def cancel_then_start(*args, **kwargs):
        assert backend.cancel(run)  # Lands after the check, before the child exists.
        process = real_popen(*args, **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(backends.subprocess, "Popen", cancel_then_start)
    with backend.logging_to(run), pytest.raises(AgentError, match="preparation_cancelled"):
        backend.run([sys.executable, "-c", "import time; time.sleep(30)"], env={"PATH": "/usr/bin:/bin"})
    assert started and started[0].returncode not in (None, 0)  # Killed, not left to finish.


# ------------------------------------------------------------------------------- restart and prune


def test_restart_services_runs_on_the_active_release_and_is_refused_while_something_runs(service, tmp_path):
    assert repair.restart_services(service, actor_id=ACTOR) == {"state": "restarted"}
    assert service.backend.start.calls[0][0] == str(service.source)
    journal_operation(service, tmp_path, state="running", stage="migrating")
    with pytest.raises(AgentError, match="recovery_or_operation_pending"):
        repair.restart_services(service, actor_id=ACTOR)
    assert [entry["result"] for entry in history(service)] in (
        ["recovery_or_operation_pending", "done"],
        ["done", "recovery_or_operation_pending"],
    )


def test_prune_lists_names_and_sizes_never_paths(service, monkeypatch):
    old = Path(service.config["releases_root"]) / "3-old"
    old.mkdir()
    (old / "big.bin").write_bytes(b"x" * 4096)

    def fake_prune(*, plan_days=7, backup_days=None, apply=False):
        if apply:
            shutil.rmtree(old)
        return {"releases": [{"path": str(old), "reason": "finished"}], "plans": [], "backups": [], "errors": []}

    service.prune = fake_prune
    listing = repair.prune_listing(service)
    assert listing["items"] == [{"kind": "release", "name": "3-old", "bytes": 4096}] and listing["bytes"] == 4096
    assert service.config["releases_root"] not in json.dumps(listing)
    done = repair.prune(service, actor_id=ACTOR)
    assert not old.exists() and done["errors"] == 0
    assert history(service)[0]["kind"] == "prune" and history(service)[0]["data"]["count"] == 1


# --------------------------------------------------------------------------- rebuild the release


@pytest.fixture
def damaged(service, tmp_path, monkeypatch):
    """An active release built by a plan, a stored package, and one changed file."""
    package = service.store.root / "uploads"
    package.mkdir(exist_ok=True)
    data = b"signed package bytes"
    artifact = hashlib.sha256(data).hexdigest()
    (package / f"{artifact}.skapp").write_bytes(data)
    active = Path(service.config["releases_root"]) / "1-plan"
    active.mkdir()
    (active / "approved.txt").write_text("after")
    target_inventory = {"generation": 1, "apps": [], "core": {"version": "0.7.0"}}
    atomic_json(active / "inventory.json", target_inventory, 0o644)
    owned = owned_snapshot(active)
    plan_id = str(uuid4())
    plan = {"id": plan_id, "artifacts": [artifact], "app_ids": [], "release": str(active)}
    service.store.put(
        "plans",
        plan_id,
        {
            "state": "ready",
            "plan": plan,
            "request": {"action": "core_update", "artifacts": [artifact], "app_ids": []},
            "inventory": target_inventory,
            "previous_inventory": service.state()["inventory"],
            "previous_release": str(service.source),
        },
    )
    operation = journal_operation(service, tmp_path, state="succeeded", stage="succeeded")
    service.store.put(
        "operations",
        operation["id"],
        {**operation, "release": str(active), "binding": {**operation["binding"], "plan_id": plan_id}},
    )
    atomic_json(
        service.store.root / "active.json",
        {"release": str(active), "inventory": target_inventory, "owned_files": owned},
    )
    pointer = {"value": active}
    service.backend.active = lambda: pointer["value"]
    service.backend.cutover = lambda release: pointer.update(value=Path(release))
    service.backend.logging_to = lambda run: __import__("contextlib").nullcontext()

    def rebuilt(config, store, backend, inventory, artifacts, removals, release, **options):
        assert options["source"] == service.source and list(artifacts) == [artifact]
        release.mkdir()
        (release / "approved.txt").write_text("after")  # The reproducible build (#934).
        return {}

    monkeypatch.setattr(releases, "create_release", rebuilt)
    (active / "approved.txt").write_text("changed by hand")
    return SimpleNamespace(active=active, artifact=artifact, pointer=pointer, owned=owned, package=package)


def test_the_active_release_is_rebuilt_with_the_same_generation(service, damaged):
    result = repair.repair_release(service, actor_id=ACTOR)
    assert result == {"state": "repaired", "generation": 1}
    state = service.state()
    assert state["release"] != str(damaged.active) and state["inventory"]["generation"] == 1
    assert damaged.pointer["value"] == Path(state["release"])
    assert owned_snapshot(state["release"]) == damaged.owned  # The drift check passes.
    assert damaged.active.exists()  # Kept for inspection until a prune.
    assert history(service)[0]["kind"] == "repair_release" and history(service)[0]["actor_id"] == ACTOR


def test_a_stored_package_that_does_not_match_fails_closed(service, damaged):
    (damaged.package / f"{damaged.artifact}.skapp").write_bytes(b"tampered")
    with pytest.raises(AgentError, match="stored_artifact_corrupted"):
        repair.repair_release(service, actor_id=ACTOR)
    assert service.state()["release"] == str(damaged.active) and damaged.pointer["value"] == damaged.active


def test_a_rebuild_that_differs_is_refused_and_removed(service, damaged, monkeypatch):
    def different(config, store, backend, inventory, artifacts, removals, release, **options):
        release.mkdir()
        (release / "approved.txt").write_text("something else")
        return {}

    monkeypatch.setattr(releases, "create_release", different)
    with pytest.raises(AgentError, match="repair_release_mismatch"):
        repair.repair_release(service, actor_id=ACTOR)
    assert service.state()["release"] == str(damaged.active)
    assert sorted(path.name for path in Path(service.config["releases_root"]).iterdir()) == ["1-plan"]


def test_an_intact_release_a_cluster_or_a_running_operation_refuse_the_rebuild(service, damaged, tmp_path):
    (damaged.active / "approved.txt").write_text("after")
    with pytest.raises(AgentError, match="release_intact"):
        repair.repair_release(service, actor_id=ACTOR)
    (damaged.active / "approved.txt").write_text("changed by hand")
    service.coordinator = SimpleNamespace(is_primary=True)
    with pytest.raises(AgentError, match="repair_release_cluster"):
        repair.repair_release(service, actor_id=ACTOR)
    del service.coordinator
    journal_operation(service, tmp_path, state="queued", stage="queued")
    with pytest.raises(AgentError, match="recovery_or_operation_pending"):
        repair.repair_release(service, actor_id=ACTOR)
