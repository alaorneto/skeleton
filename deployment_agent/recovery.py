"""Crash reconciliation, operator recovery and the offline prune (#245, #317)."""

import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from . import rollout
from .execution import sync_state
from .releases import (
    check_drift,
    remove_release,
)
from .storage import (
    AgentError,
    atomic_json,
    deployment_lock,
    identifier,
    load_json,
    log_internal_error,
)
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService


RECONCILE_WAIT_S = 120.0


def reconcile_interrupted(service: "DeploymentService") -> None:
    # Waits for the journal's lock with a deadline (#1002): a lock held a moment is no refused start.
    with deployment_lock(service.store.root, timeout=RECONCILE_WAIT_S):
        for operation in service.store.operations():
            if operation["state"] in ("queued", "running") or operation["stage"] in (
                "committed",
                "traffic_release_started",
            ):
                service.stage(operation, "interrupted", state="interrupted", error="agent_interrupted")
                service.maintain(operation)
        for plan_id, record, _ in service.store.plans():
            if record.get("state") != "preparing":
                continue
            # Preparation never touches the active release: no maintenance marker (#298).
            root = Path(service.config["releases_root"])
            for release in root.glob(f"*-{plan_id}") if root.is_dir() else ():
                if release.is_dir() and not release.is_symlink():
                    remove_release(release)
            service.store.put("plans", plan_id, {**record, "state": "failed", "error": "agent_interrupted"})
        state_path = service.store.root / "active.json"
        if state_path.exists():
            state = load_json(state_path)
            try:
                if str(service.backend.active()) != state["release"]:
                    raise AgentError("active_pointer_conflict")
                check_drift(state["release"], state["owned_files"])
            except AgentError:
                atomic_json(service.config["maintenance_marker"], {"stage": "active_state_conflict"}, 0o644)


def recoverable(operation: JSON, record: JSON, state: Any) -> bool:
    """The active (release, generation) is still the one before or after this operation."""
    allowed_states = {
        record["previous_release"]: record["plan"]["generation"],
        operation["release"]: record["inventory"]["generation"],
    }
    return state["inventory"]["generation"] == allowed_states.get(state["release"])


def pending_operation(service: "DeploymentService", state: Any = None) -> JSON | None:
    """The newest operation that still waits for an outcome (#1228), or None.

    In flight (``queued``, ``running``), ``interrupted``, or ``failed`` while ``recover`` would
    still accept it over the active state given. An operation without a plan (a cluster restart)
    is never recoverable.
    """
    for operation in service.store.operations(limit=50):
        if operation["state"] in ("queued", "running", "interrupted"):
            return operation
        if operation["state"] != "failed" or state is None:
            continue
        try:
            record = service.store.get("plans", operation["binding"]["plan_id"])
            if recoverable(operation, record, state):
                return operation
        except (AgentError, KeyError, TypeError):
            continue
    return None


CONFLICT_STAGE = "active_state_conflict"


def unreadable_operation(service: "DeploymentService") -> bool:
    """An operation file was set aside after the maintenance marker was written (#1235).

    The marker stays (the quarantine never opens the gate): with no readable operation left to
    recover, the console offers the actions of an active state conflict for it.
    """
    try:
        since = Path(service.config["maintenance_marker"]).stat().st_mtime
    except OSError:
        return False
    for entry in service.store.quarantined():
        if entry.get("collection") != "operations":
            continue
        try:
            at = datetime.fromisoformat(str(entry.get("at"))).timestamp()
        except ValueError:
            continue
        if at >= since:
            return True
    return False


def repoint_allowed(service: "DeploymentService") -> Any:
    """The active state when the marker is the one of an active state conflict and nothing waits (#1231).

    Also when the operation that wrote the marker was set aside as unreadable (#1235).

    ``reconcile_interrupted`` writes that marker at the agent's start when the active pointer or the
    files of the active release differ from the journal. It is the only marker this module removes
    without an operation, and only when no operation is pending: a failed operation is recovered
    first, which puts pointer, release and marker back by itself.
    """
    marker = Path(service.config["maintenance_marker"])
    try:
        value = load_json(marker) if marker.exists() else None
    except AgentError:
        value = None
    if not isinstance(value, dict) or (value.get("stage") != CONFLICT_STAGE and not unreadable_operation(service)):
        raise AgentError("no_active_state_conflict", 409)
    state = service.state()
    if pending_operation(service, state) is not None:
        raise AgentError("recovery_or_operation_pending", 409)
    return state


def recheck_active(service: "DeploymentService") -> JSON:
    """Check the active state again and, when pointer and files agree, end the maintenance (#1231).

    Raises ``active_pointer_conflict`` or ``local_file_drift`` when they still differ: the marker stays.
    """
    with deployment_lock(service.store.root):
        state = repoint_allowed(service)
        if str(service.backend.active()) != state["release"]:
            raise AgentError("active_pointer_conflict", 409)
        try:
            check_drift(state["release"], state["owned_files"])
        except AgentError:
            from .releases import file_diff, owned_snapshot

            # Only how many files differ, never which: the console shows the number.
            count = len(file_diff(state["owned_files"], owned_snapshot(state["release"])))
            raise AgentError("local_file_drift", 409, {"count": count}) from None
        Path(service.config["maintenance_marker"]).unlink(missing_ok=True)
        service.wake_drift_check()
    return {"state": "cleared"}


def repoint_active(service: "DeploymentService") -> JSON:
    """Point the services back at the release the journal records as active (#1231).

    The recorded release must be intact (``local_file_drift`` otherwise: nothing is switched). The
    pointer goes back, the services restart on it and the health is checked before the marker is
    removed; a failed health leaves the maintenance on.
    """
    with deployment_lock(service.store.root):
        state = repoint_allowed(service)
        release = Path(state["release"])
        check_drift(release, state["owned_files"])
        run = str(uuid4())  # Names the command logs and the services' requests of this repair.
        with service.backend.logging_to(run):
            service.backend.cutover(release)
            service.backend.start(release, run)
            service.health(state["inventory"])
        Path(service.config["maintenance_marker"]).unlink(missing_ok=True)
        service.wake_drift_check()
    return {"state": "repointed"}


def prune(
    service: "DeploymentService", *, plan_days: float = 7, backup_days: float | None = None, apply: bool = False
) -> JSON:
    """List (and with apply, remove) what no operation can still need (#245). Offline CLI only.

    Never removed: the active release, ``release``/``previous_release`` and backup of a failed
    operation that ``recover`` would still accept, the previous release of the last success,
    the project root, the journal and the uploaded artifacts. Backups only with backup_days.
    """
    with deployment_lock(service.store.root):
        service.ensure_available()
        state = service.state()
        operations = service.store.operations()  # Newest first.
        now_time = time.time()
        protected, recoverable_ids = _protected(service, state, operations)
        result = {
            "apply": apply,
            "releases": [],
            "plans": [],
            "backups": [],
            "skipped": [],
            "errors": [],
        }
        releases = _release_candidates(service, operations, protected, result, plan_days=plan_days, now_time=now_time)
        if backup_days is not None:
            result["backups"] = _backup_candidates(
                service, operations, recoverable_ids, backup_days=backup_days, now_time=now_time
            )
        if apply:
            _apply_prune(service, releases, result)
        return result


def _protected(service: "DeploymentService", state: Any, operations: list[JSON]) -> tuple[set[Path], set[str]]:
    """Releases no prune may remove, and the ids of the failed operations recover still accepts."""
    protected = {Path(state["release"]).resolve()} if state.get("release") else set()
    if service.config.get("project_root"):
        protected.add(Path(service.config["project_root"]).resolve())
    recoverable_ids = set()
    for operation in operations:
        if operation["state"] != "failed":
            continue
        try:
            record = service.store.get("plans", operation["binding"]["plan_id"])
        except AgentError:
            continue
        if recoverable(operation, record, state):
            recoverable_ids.add(operation["id"])
            protected |= {Path(operation["release"]).resolve(), Path(operation["previous_release"]).resolve()}
    last_success = next((row for row in operations if row["state"] == "succeeded"), None)
    if last_success:
        protected |= {Path(last_success["release"]).resolve(), Path(last_success["previous_release"]).resolve()}
    return protected, recoverable_ids


def _release_candidates(
    service: "DeploymentService",
    operations: list[JSON],
    protected: set[Path],
    result: JSON,
    *,
    plan_days: float,
    now_time: float,
) -> list[Path]:
    """Old unsubmitted previews and finished operations; fills ``result`` and returns the paths."""
    root = Path(service.config["releases_root"]).resolve()
    releases = []

    def candidate_release(value: str, reason: str) -> None:
        path = Path(value).resolve()
        if path.parent != root or Path(value).is_symlink():
            result["skipped"].append({"path": str(value), "reason": "outside_releases_root"})
        elif path in protected or path in releases or not path.is_dir():
            return
        else:
            releases.append(path)
            result["releases"].append({"path": str(path), "reason": reason})

    submitted = {row["binding"]["plan_id"] for row in operations}
    for plan_id, record, mtime in service.store.plans():
        if plan_id in submitted or now_time - mtime < plan_days * 86400:
            continue
        result["plans"].append(plan_id)
        release = (record.get("plan") or {}).get("release")
        if release:
            candidate_release(release, "unsubmitted_preview")
    finished = [row for row in operations[1:] if row["state"] in ("succeeded", "restored", "cancelled")]
    for operation in finished:
        candidate_release(operation["release"], f"operation_{operation['state']}")
    return releases


def _backup_candidates(
    service: "DeploymentService",
    operations: list[JSON],
    recoverable_ids: set[str],
    *,
    backup_days: float,
    now_time: float,
) -> list[str]:
    finished_ids = {row["id"] for row in operations if row["state"] in ("succeeded", "restored", "cancelled")}
    backups = []
    for folder in ("backups", "logs"):
        for path in sorted((service.store.root / folder).glob("*")):
            owner = path.name[:36]
            if (
                path.is_dir()
                and not path.is_symlink()
                and owner in finished_ids
                and owner not in recoverable_ids
                and now_time - path.stat().st_mtime >= backup_days * 86400
            ):
                backups.append(str(path))
    return backups


def _apply_prune(service: "DeploymentService", releases: list[Path], result: JSON) -> None:
    for path in releases:
        remove_release(path)
    for plan_id in result["plans"]:
        service.store.path("plans", plan_id).unlink(missing_ok=True)
    for path in result["backups"]:
        shutil.rmtree(path)


def recover(
    service: "DeploymentService",
    operation_id: str,
    action: str,
    *,
    acknowledge_new_writes: bool = False,
    external_restored: bool = False,
) -> JSON:
    with deployment_lock(service.store.root):
        operation = service.store.get("operations", identifier(operation_id))
        if action not in ("restore", "complete", "abort"):
            raise AgentError("invalid_recovery_action")
        if operation["state"] not in ("failed", "interrupted"):
            raise AgentError("operation_not_recoverable", 409)
        record = service.store.get("plans", operation["binding"]["plan_id"])
        state = service.state()
        if not recoverable(operation, record, state):
            raise AgentError("operation_superseded", 409)
        if any(
            row["id"] != operation["id"] and row["state"] in ("queued", "running", "interrupted")
            for row in service.store.operations()
        ):
            raise AgentError("recovery_or_operation_pending", 409)
        with service.backend.logging_to(operation["id"]):
            service.maintain(operation)
            service.backend.drain(service.backend.active(), operation["id"])
            try:
                if action == "complete":
                    check_drift(operation["release"], record["owned_files"])
                    actual = service.backend.probe(operation["release"])
                    approved = {(row["app_label"], row["name"]): row for row in operation["plan"]["migrations"]}
                    if (
                        any(approved.get((row["app_label"], row["name"])) != row for row in actual["migrations"])
                        or actual["targets"] != operation["plan"]["migration_targets"]
                    ):
                        raise AgentError("recovery_migration_plan_changed", 409)
                    if not operation["backup"]:
                        operation["backup"] = service.backend.backup(operation["previous_release"], operation["id"])
                    service.stage(operation, "operator_completion", state="running", error=None)
                    service.finish(operation, record)
                else:
                    back_to_previous(
                        service,
                        operation,
                        record,
                        action,
                        acknowledge_new_writes=acknowledge_new_writes,
                        external_restored=external_restored,
                    )
                return service.public_operation(operation)
            except Exception as error:
                if not isinstance(error, AgentError):
                    log_internal_error(error)
                service.stage(
                    operation,
                    "recovery_failed",
                    state="failed",
                    error=error.code if isinstance(error, AgentError) else type(error).__name__,
                    log=getattr(error, "log", None),
                )
                raise


DATABASE_STAGES = ("migration_started", "migrated", "operator_completion")


def database_untouched(service: "DeploymentService", operation: JSON) -> bool:
    """The migrations of this operation ran in one transaction that never committed (#1000).

    True only when the database changes stopped at ``migrate_atomic`` (no ``migrated`` stage) and
    the probe reads the very ``django_migrations`` the plan was approved over: the transaction
    rolled back, by its failure or by the agent's death, so the database is as the backup left it.
    Any doubt (the probe fails) is False, and the way back restores the backup.
    """
    stages = {event["stage"] for event in operation["events"]}
    if stages & set(DATABASE_STAGES) != {"migration_started"}:
        return False
    if (operation.get("plan") or {}).get("migration_mode") != "atomic":
        return False
    try:
        graph = service.backend.probe(operation["release"])
    except Exception as error:  # noqa: BLE001 - not proven untouched: the backup is restored
        if not isinstance(error, AgentError):
            log_internal_error(error)
        return False
    return graph["applied"] == operation["plan"].get("applied_migrations")


def settled_elsewhere(service: "DeploymentService", operation: JSON) -> bool:
    """Another primary already settled this operation's rollout across the cluster (#1001).

    It took over while this node was lost and brought every node back, or on: the nodes may have
    written since, so restoring this node's backup now would lose those writes. An unreadable
    coordination state counts as settled: nothing is restored on a guess.
    """
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None:
        return False
    try:
        state = coordinator.rollout_state(operation["id"])
    except Exception as error:  # noqa: BLE001 - unknown: never restore on a guess
        log_internal_error(error)
        return True
    return state is not None and state["phase"] == "done"


def back_to_previous(
    service: "DeploymentService",
    operation: JSON,
    record: JSON,
    action: str,
    *,
    acknowledge_new_writes: bool = False,
    external_restored: bool = False,
    error: str | None = None,
) -> None:
    """``abort`` or ``restore``: the previous release serving again, out of maintenance.

    The caller holds ``deployment_lock`` and has drained the services. ``error`` is what the
    operation keeps as its error once back (the automatic rollback keeps the original failure).
    """
    writes = operation["traffic_released"]
    if writes and not acknowledge_new_writes:
        raise AgentError("new_writes_require_explicit_reconciliation", 409)
    changed_db = any(event["stage"] in DATABASE_STAGES for event in operation["events"])
    if action == "abort" and changed_db and not database_untouched(service, operation):
        if not external_restored:
            raise AgentError("database_restore_required", 409)
        # The operator restored the database to the restore point (#683): prove it.
        backup = load_json(operation["backup"]) if operation.get("backup") else {}
        if backup.get("kind") != "external":
            raise AgentError("external_backup_required", 409)
        graph = service.backend.probe(operation["previous_release"])
        if graph["applied"] != operation["plan"]["applied_migrations"]:
            raise AgentError("external_restore_incomplete", 409)
    previous = Path(operation["previous_release"])
    if action == "restore":
        if not operation["backup"]:
            raise AgentError("backup_not_available", 409)
        if settled_elsewhere(service, operation):
            raise AgentError("cluster_settled_elsewhere", 409)
        service.stage(operation, "restore_started", state="running")
        service.backend.restore(operation["backup"], previous)
    previous_inventory = record["previous_inventory"]
    previous_owned = record["previous_owned_files"]
    if action == "restore":
        service.backend.manage(
            previous,
            ["reinstall_record_infrastructure", "--database", "default"],
            "migration",
            code="restored_infrastructure_failed",
        )
    check_drift(previous, previous_owned)
    service.backend.manage(previous, ["check_skeleton_schema"], "runtime", code="restored_schema_failed")
    service.backend.manage(
        previous,
        ["validate_provider_bindings", "--database", "default"],
        "runtime",
        code="restored_bindings_failed",
    )
    service.backend.manage(previous, ["check", "--deploy"], "runtime", code="restored_checks_failed")
    service.backend.cutover(previous)
    service.backend.start(previous, operation["id"])
    service.health(previous_inventory)
    service._write_active(previous, previous_inventory, previous_owned)
    service.stage(
        operation,
        "restored" if action == "restore" else "aborted",
        state="restored" if action == "restore" else "cancelled",
        error=error,
        generation=previous_inventory["generation"],
    )
    sync_state(service, previous, operation)
    Path(service.config["maintenance_marker"]).unlink(missing_ok=True)
    if getattr(service, "coordinator", None) is not None:
        # The database is the one before the operation: every follower may serve its old release (#1001).
        try:
            rollout.abort_followers(service, operation)
        except Exception as error:  # noqa: BLE001 - this node is back; a follower left converges after done
            log_internal_error(error)


def way_back(service: "DeploymentService", operation: JSON, record: JSON) -> tuple[str | None, str]:
    """The way back to the previous release that loses nothing (#999, #1493): ``(action, why not)``.

    ``abort`` when the database is as before, ``restore`` when it changed and the agent has its
    backup; None with the reason when no action is safe without a person's decision. The automatic
    rollback acts on this very answer and the rescue console recommends it.
    """
    coordinator = getattr(service, "coordinator", None)
    if coordinator is not None and settled_elsewhere(service, operation):
        return None, "settled_elsewhere"
    stages = {event["stage"] for event in operation["events"]}
    if operation["traffic_released"]:
        return None, "traffic_released"
    if "committed" in stages:
        return None, "committed"  # New writes may exist.
    if "maintenance_entering" not in stages:
        return None, "nothing_stopped"
    if not recoverable(operation, record, service.state()):
        return None, "superseded"
    changed = bool(stages & set(DATABASE_STAGES))
    if coordinator is not None and changed and coordinator.migration_running():
        # A lost primary's migrations may still run on their own connection (a network partition):
        # decide only once that transaction ended (#1001).
        return None, "migration_in_progress"
    # A restore that began and did not end leaves the database half written: only another restore.
    if "restore_started" not in stages and (not changed or database_untouched(service, operation)):
        # The database was never changed, or its one migration transaction rolled back (#1000):
        # the previous release, as it was, without a restore.
        return "abort", ""
    backup = operation.get("backup")
    if not backup:
        return None, "no_backup"
    if load_json(backup).get("kind") == "external":
        return None, "external_backup"
    return "restore", ""


def rollback_action(service: "DeploymentService", operation: JSON, record: JSON) -> str | None:
    """What the automatic rollback does for this failed operation (#999): ``abort``, ``restore`` or None.

    None leaves the operation to the operator, as before: the rollback is switched off; nothing was
    stopped yet; traffic was released or the operation committed (new writes may exist); the backup
    is the operator's continuous one (PITR); the active release is neither the one before nor the one
    after this operation; or, in a cluster (#1001), this node is not the primary or another primary
    already settled the operation's rollout.
    """
    if not service.config.get("auto_rollback", True):
        return None
    coordinator = getattr(service, "coordinator", None)
    if coordinator is not None and not coordinator.is_primary:
        return None
    action, reason = way_back(service, operation, record)
    if coordinator is not None and reason == "migration_in_progress":
        coordinator.problem = reason  # The primary's tick tries again (#1001).
    return action


def rollback_automatically(service: "DeploymentService", operation: JSON, record: JSON) -> bool:
    """Back to the previous release after a failure before traffic returns (#999); True when done.

    The caller holds ``deployment_lock`` and logs under the operation. The operation keeps the
    original failure as its ``error``; a rollback that fails leaves the maintenance on and records
    ``rollback_error``, for the operator's ``recover`` (the same restore, from the same backup).
    """
    action = rollback_action(service, operation, record)
    if action is None:
        return False
    failure = operation["error"]
    service.stage(operation, "auto_rollback_started", state="running", rollback=action)
    try:
        service.maintain(operation)
        service.backend.drain(service.backend.active(), operation["id"])
        back_to_previous(service, operation, record, action, error=failure)
    except Exception as error:  # noqa: BLE001 - journaled; the maintenance stays for the operator
        if not isinstance(error, AgentError):
            log_internal_error(error)
        service.stage(
            operation,
            "auto_rollback_failed",
            state="failed",
            error=failure,
            rollback_error=error.code if isinstance(error, AgentError) else type(error).__name__,
            log=getattr(error, "log", None),
        )
        return False
    return True


def rollback_interrupted(service: "DeploymentService") -> None:
    """At the daemon's start, the automatic rollback of what an agent crash left behind (#999).

    ``reconcile_interrupted`` marked those operations ``interrupted`` under maintenance; each one
    the rollback covers goes back to its previous release here, in a thread of the running daemon.
    """
    with deployment_lock(service.store.root, blocking=True):
        for operation in service.store.operations():
            if operation["state"] != "interrupted":
                continue
            try:
                record = service.store.get("plans", operation["binding"]["plan_id"])
            except AgentError:
                continue
            with service.backend.logging_to(operation["id"]):
                rollback_automatically(service, operation, record)
