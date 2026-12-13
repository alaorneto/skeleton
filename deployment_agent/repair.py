"""Repairs the screen runs instead of a shell on the server (#1234).

Four repairs, each under the deployment lock (``deployment_busy`` when something holds it) and
refused while an operation is queued or running or a plan is being prepared, except the
cancellation, which exists for that:

* ``prune``: what ``recovery.prune`` removes, listed first with names and sizes, then removed.
* ``cancel_preparation``: a plan stuck in ``preparing`` fails with ``preparation_cancelled``; the
  command it runs is stopped (``Backend.cancel``) and new previews are free again.
* ``restart_services``: the application services of the active release restart.
* ``repair_release``: the active release is built again from the same plan, the same verified
  packages and the same release it was built upon; only a result identical, file by file, to the
  recorded ``owned_files`` replaces it, with the same generation. The changed release is kept
  for inspection until a prune. Each package is checked against its digest first
  (``stored_artifact_corrupted``). On one node only: in a cluster, every node owns its copy.

Each repair is recorded in ``storage_root/repairs/`` (who asked, when, the result code and a few
numbers), listed by ``GET /repairs``. Never a path, a value or a command's output.
"""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .storage import AgentError, atomic_json, deployment_lock, file_hash, identifier, load_json, now

if TYPE_CHECKING:
    from .service import DeploymentService

JSON = dict[str, Any]
DIRECTORY = "repairs"
KINDS = ("prune", "cancel_preparation", "restart_services", "repair_release")
HISTORY_LIMIT = 50


def _actor(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return identifier(value)
    except AgentError:
        return None


def record(service: DeploymentService, kind: str, actor_id: Any, result: str, **data: int) -> JSON:
    """One line of the repairs' history; ``result`` is ``done`` or an error code."""
    entry = {
        "id": str(uuid4()),
        "kind": kind,
        "actor_id": _actor(actor_id),
        "result": result,
        "at": now(),
        "data": {key: value for key, value in data.items() if type(value) is int},
    }
    directory = service.store.root / DIRECTORY
    directory.mkdir(exist_ok=True, mode=0o700)
    atomic_json(directory / f"{entry['id']}.json", entry)
    return entry


def history(service: DeploymentService) -> JSON:
    """The latest repairs, newest first."""
    directory = service.store.root / DIRECTORY
    rows = []
    for path in directory.glob("*.json") if directory.is_dir() else ():
        try:
            value = load_json(path)
        except AgentError:
            continue
        if isinstance(value, dict) and value.get("kind") in KINDS:
            rows.append(value)
    rows.sort(key=lambda row: str(row.get("at")), reverse=True)
    return {"repairs": rows[:HISTORY_LIMIT]}


def _guarded(service: DeploymentService, kind: str, actor_id: Any, action: Any) -> JSON:
    """Run ``action`` and record its outcome; a refusal is recorded too, then raised."""
    try:
        result = action()
    except AgentError as error:
        record(service, kind, actor_id, error.code)
        raise
    data = {key: value for key, value in result.items() if type(value) is int}
    record(service, kind, actor_id, "done", **data)
    return result


def ensure_free(service: DeploymentService) -> None:
    """Nothing queued or running, no plan in preparation, no other repair or recovery in its thread."""
    if any(state in ("queued", "running") for state in service.store.operation_states().values()):
        raise AgentError("recovery_or_operation_pending", 409)
    if any(isinstance(record, dict) and record.get("state") == "preparing" for _, record, _ in service.store.plans()):
        raise AgentError("recovery_or_operation_pending", 409)
    worker = getattr(service, "worker", None)
    if worker is not None and worker.is_alive() and worker is not threading.current_thread():
        raise AgentError("recovery_or_operation_pending", 409)


_nothing_running = ensure_free


# ------------------------------------------------------------------------------------- prune


def _size(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _directories, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def prune_listing(service: DeploymentService, *, backup_days: float | None = None, apply: bool = False) -> JSON:
    """What a prune removes: names (never paths) and sizes; with ``apply``, removed, and how much was freed."""
    raw = service.prune(plan_days=7, backup_days=backup_days, apply=False)
    items = []
    for kind in ("releases", "plans", "backups"):
        for row in raw.get(kind) or ():
            path = Path(row["path"]) if isinstance(row, dict) and isinstance(row.get("path"), str) else None
            if path is None:
                continue
            items.append({"kind": kind[:-1], "name": path.name[:80], "bytes": _size(path) if path.exists() else 0})
    result: JSON = {"items": items, "bytes": sum(item["bytes"] for item in items), "count": len(items)}
    if apply:
        free_before = shutil.disk_usage(service.config["releases_root"]).free
        applied = service.prune(plan_days=7, backup_days=backup_days, apply=True)
        result["errors"] = len(applied.get("errors") or ())
        result["freed"] = max(0, shutil.disk_usage(service.config["releases_root"]).free - free_before)
    return result


def prune(service: DeploymentService, *, actor_id: Any, backup_days: float | None = None) -> JSON:
    return _guarded(service, "prune", actor_id, lambda: prune_listing(service, backup_days=backup_days, apply=True))


# ------------------------------------------------------------------------- cancel a preparation


def cancel_preparation(service: DeploymentService, plan_id: str | None, *, actor_id: Any) -> JSON:
    """Fail a ``preparing`` plan with ``preparation_cancelled`` and stop the command it runs.

    Without ``plan_id``, the plan in preparation: there is one at a time (#298).
    """

    def cancel() -> JSON:
        nonlocal plan_id
        if plan_id is None:
            preparing = [
                key
                for key, value, _ in service.store.plans()
                if isinstance(value, dict) and value.get("state") == "preparing"
            ]
            if not preparing:
                raise AgentError("plan_not_preparing", 409)
            plan_id = preparing[0]
        record_value = service.store.get("plans", identifier(plan_id))
        if not isinstance(record_value, dict) or record_value.get("state") != "preparing":
            raise AgentError("plan_not_preparing", 409)
        stopped = service.backend.cancel(plan_id)
        kept = {key: record_value.get(key) for key in ("request", "generation", "created_at", "progress")}
        service.store.put("plans", plan_id, {**kept, "state": "failed", "error": "preparation_cancelled"})
        return {"state": "cancelled", "stopped": int(stopped)}

    return _guarded(service, "cancel_preparation", actor_id, cancel)


# ----------------------------------------------------------------------------- restart services


def restart_services(service: DeploymentService, *, actor_id: Any) -> JSON:
    """Restart web, worker and scheduler on the active release; the health is checked after."""

    def restart() -> JSON:
        with deployment_lock(service.store.root):
            _nothing_running(service)
            state = service.state()
            run = str(uuid4())
            with service.backend.logging_to(run):
                service.backend.start(state["release"], run)
                if not Path(service.config["maintenance_marker"]).exists():
                    service.health(state["inventory"])
        return {"state": "restarted"}

    return _guarded(service, "restart_services", actor_id, restart)


# ------------------------------------------------------------------------- rebuild the release


def _producing_plan(service: DeploymentService, release: str) -> JSON:
    """The plan record of the succeeded operation that made ``release`` active."""
    for operation in service.store.operations():
        if operation.get("state") != "succeeded" or operation.get("release") != release:
            continue
        try:
            plan_record = service.store.get("plans", operation["binding"]["plan_id"])
        except (AgentError, KeyError, TypeError):
            break
        if isinstance(plan_record, dict) and isinstance(plan_record.get("plan"), dict):
            return plan_record
        break
    raise AgentError("repair_release_unavailable", 409)


def repair_release(service: DeploymentService, *, actor_id: Any) -> JSON:
    """Build the active release again, identical to its record, and switch to it (same generation)."""
    from . import recovery
    from .releases import check_drift, create_release, freeze, owned_snapshot, remove_release

    def rebuild() -> JSON:
        if getattr(service, "coordinator", None) is not None:
            raise AgentError("repair_release_cluster", 409)
        with deployment_lock(service.store.root):
            _nothing_running(service)
            marker = Path(service.config["maintenance_marker"])
            conflict = marker.exists()
            state = recovery.repoint_allowed(service) if conflict else service.state()
            active = Path(state["release"])
            try:
                check_drift(active, state["owned_files"])
            except AgentError:
                pass
            else:
                if str(service.backend.active()) == str(active):
                    raise AgentError("release_intact", 409)
            plan_record = _producing_plan(service, str(active))
            plan = plan_record["plan"]
            source = Path(plan_record.get("previous_release") or "")
            if not source.is_dir() or source.is_symlink():
                raise AgentError("repair_release_unavailable", 409)
            artifacts = list(plan.get("artifacts") or ())
            for artifact in artifacts:
                path = service.store.path("uploads", artifact)
                if not path.is_file() or file_hash(path) != artifact:
                    raise AgentError("stored_artifact_corrupted", 409)
            run = str(uuid4())
            target = Path(service.config["releases_root"]) / f"{state['inventory']['generation']}-repair-{run}"
            request = plan_record.get("request") or {}
            kwargs: JSON = {"source": source}
            if plan.get("skipped_versions"):
                kwargs["skipped_versions"] = list(plan["skipped_versions"])
            if request.get("suite_plan"):
                kwargs["suites"] = list(request["suite_plan"])
            try:
                with service.backend.logging_to(run):
                    create_release(
                        service.config,
                        service.store,
                        service.backend,
                        plan_record["previous_inventory"],
                        artifacts,
                        list(plan.get("app_ids") or ()),
                        target,
                        **kwargs,
                    )
                    atomic_json(target / "inventory.json", plan_record["inventory"], 0o644)
                    infrastructure = active / "infrastructure.json"
                    if infrastructure.is_file():
                        shutil.copy2(infrastructure, target / "infrastructure.json")
                    atomic_json(target / "owned-files.json", state["owned_files"], 0o644)
                    if owned_snapshot(target) != state["owned_files"]:
                        raise AgentError("repair_release_mismatch", 409)
                    freeze(target)
                    service.backend.cutover(target)
                    service._write_active(target, state["inventory"], state["owned_files"])
                    service.backend.start(target, run)
                    service.health(state["inventory"])
            except BaseException:
                if str(service.backend.active()) == str(target):
                    service.backend.cutover(active)  # Never leave the pointer on a release not recorded.
                    service._write_active(active, state["inventory"], state["owned_files"])
                if target.exists():
                    remove_release(target)
                raise
            if conflict:
                marker.unlink(missing_ok=True)
            service.wake_drift_check()
        return {"state": "repaired", "generation": state["inventory"]["generation"]}

    return _guarded(service, "repair_release", actor_id, rebuild)
