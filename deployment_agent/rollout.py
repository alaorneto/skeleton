"""The phases of an update across the nodes of a cluster (#681).

The primary runs the operation as on one node (``execution.execute`` and ``finish``) and, at four
points, announces a phase in ``skeleton_deploy.rollout`` and waits for every node that was alive
when the operation started to answer it through its own row of ``skeleton_deploy.node``:

``prepare``   each follower installs the release the primary prepared (``prepared``), before any
              maintenance: a node that cannot fails the operation with no marker and no migration.
``drain``     each node writes its own maintenance marker and stops its services (``drained``),
              before the backup and the migrations; a silent node aborts with no migration.
``cutover``   after the primary's commit and its own traffic release: each follower switches its
              pointer, restarts and checks its own health (``healthy``). A follower that fails or
              stays silent leaves the pool (#1001): its services stopped, its marker kept, never
              the old release against the migrated database; the operation still succeeds, with the
              node in ``out_of_pool``, and the node converges on its own at its next ticks.
``resume``    each follower that switched removes its marker (``resumed``); then ``done``.
``abort``     after the primary went back (#999): the old release again, without the marker, on
              every node (``aborted``); then ``done``.

``done`` settles the rollout: a follower still holding its drain marker (``cluster_drain``) then
converges to the release the cluster runs (``skeleton_deploy."primary".release``), checks its health
and only then takes its marker away, retrying every ``OUT_OF_POOL_RETRY_S``.

A primary lost in the middle of a window update (#1001) leaves its rollout unsettled; the candidate
that takes over decides with ``adopt``: committed already (the cluster runs the new release) or
nothing stopped yet, ``done``; the database as the plan was approved (``base_applied``, the
migrations of one transaction rolled back, #1000), ``done`` too, and every node converges back to the
old release. The candidates share ``storage_root``, so an operation of the lost primary is normally
in this primary's journal too: then its own automatic rollback (#999), with the same backup, settles
it, and ``adopt`` leaves it alone. Without that journal and with the database changed, the nodes wait
in maintenance for the operator (``previous_primary_holds_operation``).

The follower never builds a release itself: building one needs the owner profile (the migration
graph probe and the infrastructure export). The build itself is byte-reproducible between nodes with
the same image and ``releases_root`` (#934, ``tests/integration/test_release_reproducible.py``). In ``prepare`` each follower builds the release itself from the plan's inputs on the bus
(``deployment_agent.assembly``, #935), fetching and verifying every package on its own, and keeps it
only if its ``owned_snapshot`` matches, file by file, the ``owned-files.json`` the primary recorded
(``release_digest``).

A node that was down during an update, or a new node, finds at its next tick that the cluster runs
another release (``skeleton_deploy."primary".release``) and installs it before starting its services
(the launcher waits for the agent with ``--wait-for-agent``), so it never serves old code against a
migrated database.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import sys
import tarfile
import time
from collections.abc import Callable, Collection
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .control import read_json as read_control_json
from .instance_config import LATEST
from .storage import AgentError, atomic_json, digest, load_json, log_internal_error
from .types import JSON

if TYPE_CHECKING:
    from .coordination import Coordinator
    from .service import DeploymentService

PREPARE_TIMEOUT_S = 1800.0
DRAIN_TIMEOUT_S = 600.0
CUTOVER_TIMEOUT_S = 900.0
RESUME_TIMEOUT_S = 120.0
ABORT_TIMEOUT_S = 300.0
QUEUED_LOCK_WAIT_S = 120.0
OUT_OF_POOL_RETRY_S = 60.0
DRAIN_STAGE = "cluster_drain"  # The stage of a follower's own maintenance marker.
SETTLED = ("done", "abort")
POLL_S = 2.0
ACKS = {
    "prepare": "prepared",
    "drain": "drained",
    "cutover": "healthy",
    "resume": "resumed",
    "abort": "aborted",
    "rolling": "switched",
    "restart": "restarted",
}
DRAIN_GRACE_S = 20.0


# --------------------------------------------------------------------------- the primary


def _coordinator(service: DeploymentService) -> Coordinator:
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None:
        raise AgentError("cluster_not_configured")
    return coordinator


def check_node_agents(alive: list[JSON], plan: JSON) -> None:
    """Every live node runs what the release needs, before any maintenance.

    A release with a deployment document (#1143) needs its protocol on every node, whatever the
    agent versions (#1145); a release without one keeps one agent version per operation (#689).
    """
    deployment = plan.get("deployment")
    if isinstance(deployment, dict) and deployment.get("source") == "document":
        required = deployment["protocol"]
        refused = [
            node for node in alive if not node.get("agent_protocol") or not _runs(node["agent_protocol"], required)
        ]
        if refused:
            raise AgentError(
                "agent_protocol_unsupported",
                409,
                [
                    {
                        "code": "agent_protocol_unsupported",
                        "component": node["node_id"],
                        "required_protocol": required,
                        "supported": node.get("agent_protocol") or "",
                    }
                    for node in refused[:16]
                ],
            )
        return
    versions = sorted({node["agent_version"] for node in alive if node["agent_version"]})
    if len(versions) > 1:
        # One protocol per operation (#689): update the agents first.
        raise AgentError("agent_versions_differ", 409, [{"code": "agent_version", "found": ", ".join(versions)}])


def _runs(supported: str, required: str) -> bool:
    from skeleton_protocol.deployment import DeploymentDocumentError, protocol_supported

    try:
        return bool(protocol_supported(required, supported))
    except DeploymentDocumentError:
        return False


class Rollout:
    """The primary's side of one operation across the cluster."""

    def __init__(self, service: DeploymentService, operation_id: str, nodes: list[str]) -> None:
        self.service = service
        self.coordinator = _coordinator(service)
        self.operation_id = operation_id
        self.nodes = nodes

    @classmethod
    def begin(
        cls,
        service: DeploymentService,
        operation: JSON,
        record: JSON,
        *,
        mode: str = "window",
        phase: str = "prepare",
    ) -> Rollout | None:
        coordinator = getattr(service, "coordinator", None)
        if coordinator is None:
            return None
        coordinator.assert_primary()
        alive = [node for node in coordinator.nodes() if node["alive"]]
        check_node_agents(alive, record["plan"])
        nodes = sorted(node["node_id"] for node in alive if node["node_id"] != coordinator.settings.node_id)
        plan = record["plan"]
        applied = plan.get("applied_migrations")
        coordinator.begin_rollout(
            operation_id=operation["id"],
            mode=mode,
            release_name=Path(plan["release"]).name,
            release_digest=plan["release_digest"],
            base_generation=plan["generation"],
            target_generation=record["inventory"]["generation"],
            nodes_json=json.dumps(nodes),
            base_applied_json=json.dumps(applied) if applied is not None else None,
            phase=phase,
        )
        return cls(service, operation["id"], nodes)

    @classmethod
    def load(cls, service: DeploymentService, operation_id: str) -> Rollout | None:
        coordinator = getattr(service, "coordinator", None)
        if coordinator is None:
            return None
        row = coordinator.query_one(
            "SELECT nodes FROM skeleton_deploy.rollout WHERE operation_id = %s", (operation_id,)
        )
        if row is None:
            return None
        nodes = row[0] if isinstance(row[0], list) else json.loads(row[0])
        # A node the operator removed with ``cluster forget`` is no longer waited for (#681).
        present = {node["node_id"] for node in coordinator.nodes()}
        return cls(service, operation_id, [node for node in nodes if node in present])

    def phase(self, phase: str) -> None:
        # The answers of the previous round go first: a phase announced again (``recover complete``)
        # never reads the failure of its first round (#681).
        self.coordinator.set_rollout_phase(self.operation_id, phase)

    def wait_node(self, phase: str, node: str, *, timeout: float, code: str, sleep: Any = time.sleep) -> None:
        """One node's turn of a rolling phase: it alone acts while ``current_node`` names it."""
        self.coordinator.set_rollout_phase(self.operation_id, phase, current_node=node)
        expected, deadline = ACKS[phase], time.monotonic() + timeout
        while True:
            self.coordinator.assert_primary()
            answer = self.answers().get(node, "")
            if answer == expected:
                return
            if answer.startswith("failed:"):
                raise AgentError(code, 409, [{"code": answer.removeprefix("failed:"), "component": node}])
            if time.monotonic() >= deadline:
                raise AgentError(code, 409, [{"code": "node_timeout", "component": node}])
            sleep(POLL_S)

    def answers(self) -> dict[str, str]:
        return self.coordinator.rollout_answers(self.operation_id)

    def wait_some(
        self, phase: str, *, timeout: float, nodes: list[str] | None = None, sleep: Any = time.sleep
    ) -> dict[str, str]:
        """Announce ``phase`` and wait for ``nodes`` (all by default); the ones that failed or stayed silent.

        Never raises for a node: after the commit a follower's failure only takes it out of the pool (#1001).
        """
        self.phase(phase)
        waited = self.nodes if nodes is None else nodes
        expected, deadline = ACKS[phase], time.monotonic() + timeout
        while True:
            self.coordinator.assert_primary()
            answers = self.answers()
            failed = {
                node: answers[node].removeprefix("failed:")
                for node in waited
                if answers.get(node, "").startswith("failed:")
            }
            missing = [node for node in waited if node not in failed and answers.get(node) != expected]
            if not missing:
                return failed
            if time.monotonic() >= deadline:
                return {**failed, **dict.fromkeys(missing, "node_timeout")}
            sleep(POLL_S)

    def wait(self, phase: str, *, timeout: float, code: str, sleep: Any = time.sleep) -> None:
        """Announce ``phase`` and wait for every node's answer; ``AgentError(code)`` naming the nodes that failed."""
        self.phase(phase)
        expected = ACKS[phase]
        deadline = time.monotonic() + timeout
        while True:
            self.coordinator.assert_primary()
            answers = self.answers()
            failed = {node: answers[node] for node in self.nodes if answers.get(node, "").startswith("failed:")}
            if failed:
                raise AgentError(
                    code,
                    409,
                    [
                        {"code": value.removeprefix("failed:"), "component": node}
                        for node, value in sorted(failed.items())
                    ],
                )
            missing = [node for node in self.nodes if answers.get(node) != expected]
            if not missing:
                return
            if time.monotonic() >= deadline:
                raise AgentError(code, 409, [{"code": "node_timeout", "component": node} for node in missing])
            sleep(POLL_S)


def begin(service: DeploymentService, operation: JSON, record: JSON, *, mode: str = "window") -> Rollout | None:
    rollout = Rollout.begin(service, operation, record, mode=mode)
    service.rollout = rollout
    return rollout


def release_followers(service: DeploymentService, operation: JSON) -> None:
    """After a failure, settle the rollout of an operation that never stopped a node (#1001)."""
    if "maintenance_entering" in {event["stage"] for event in operation["events"]}:
        return
    try:
        cluster = current(service, operation)
        if cluster is not None:
            cluster.phase("done")
    except Exception as error:  # noqa: BLE001 - the followers only prepared; the next update settles it
        log_internal_error(error)


def abort_followers(service: DeploymentService, operation: JSON) -> dict[str, str]:
    """The primary went back (#999): every follower serves its old release again (#1001).

    Called only after the database is the one before the operation (restored, or never changed).
    The nodes that do not answer keep their marker and converge on their own after ``done``.
    """
    cluster = current(service, operation)
    if cluster is None:
        return {}
    failed = cluster.wait_some("abort", timeout=ABORT_TIMEOUT_S)
    cluster.phase("done")
    return failed


def adopt(service: DeploymentService, follower: Follower | None = None) -> str | None:
    """A new primary settles the window update a lost primary left on the bus (#1001).

    Returns what it did (``done``, ``back``) or None when there was nothing to settle or it must wait;
    the reason to wait stays in ``coordinator.problem``. It takes ``deployment_lock`` without waiting
    and does nothing while an operation or a recovery of this node runs.
    """
    from .storage import deployment_lock

    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or not coordinator.is_primary:
        return None
    row = coordinator.last_rollout()
    if row is None or row["mode"] != "window" or row["phase"] == "done" or row["epoch"] == coordinator.epoch:
        return None
    try:
        with deployment_lock(service.store.root):
            return _adopt(service, coordinator, row, follower)
    except AgentError as error:
        if error.code == "deployment_busy":
            return None  # An operation or a recovery of this node runs: it settles its own rollout.
        raise


def _adopt(service: DeploymentService, coordinator: Coordinator, row: JSON, follower: Follower | None) -> str | None:
    try:
        own = service.store.get("operations", row["operation_id"])
    except AgentError:
        own = None
    if own is not None and own["state"] in ("queued", "running", "interrupted", "failed"):
        return None  # This node's own journal (and backup): rollback_interrupted or recover (#999).
    cluster = coordinator.cluster_release()
    if row["phase"] == "prepare" or (cluster is not None and cluster["release"] == row["release"]):
        outcome = "done"  # Nothing stopped yet, or committed: every node converges to the cluster's release.
    elif row["phase"] == "abort" or (own is not None and own["state"] in ("cancelled", "restored")):
        outcome = "back"
    elif coordinator.migration_running():
        coordinator.problem = "migration_in_progress"
        return None
    else:
        graph = service.backend.probe(service.state()["release"])
        if row["base_applied"] is None or graph["applied"] != row["base_applied"]:
            coordinator.problem = "previous_primary_holds_operation"
            return None
        outcome = "back"  # The one transaction of the migrations rolled back with the lost primary (#1000).
    coordinator.problem = None
    coordinator.set_rollout_phase(row["operation_id"], "done")  # Every node converges on its own.
    if follower is not None:
        follower.converge()  # This node too, when it was drained as a follower.
    return outcome


def current(service: DeploymentService, operation: JSON) -> Rollout | None:
    rollout = getattr(service, "rollout", None)
    if rollout is not None and rollout.operation_id == operation["id"]:
        return rollout
    rollout = Rollout.load(service, operation["id"])
    service.rollout = rollout
    return rollout


# --------------------------------------------------------------------------- node by node


def roll_local(
    service: Any,
    previous: Path,
    release: Path,
    operation_id: str,
    inventory: JSON | None = None,
    *,
    change: Callable[[], None] | None = None,
    undo: Callable[[], None] | None = None,
) -> None:
    """Take this node out of the balancer, stop, switch (when the release changes), start, check (#682).

    ``change`` runs with the services stopped (the node's copy of the configuration, #1528). On any
    failure ``undo`` takes it back, the node goes back to ``previous`` and the error propagates.
    """
    from .execution import health

    marker_path = service.config.get("drain_marker")
    marker = Path(marker_path) if marker_path else None
    backend = service.backend
    try:
        if marker is not None:
            atomic_json(marker, {"operation": operation_id}, 0o644)
            time.sleep(float(service.config.get("drain_grace", DRAIN_GRACE_S)))
        backend.drain(previous, operation_id)
        if release != previous:
            backend.cutover(release)
        if change is not None:
            change()
        backend.start(release, operation_id)
        if marker is not None:
            marker.unlink(missing_ok=True)  # Back in the balancer: the readiness of the check is the real one.
        health(service, inventory or load_json(release / "inventory.json"))
    except Exception:
        if release != previous:
            backend.cutover(previous)
        if undo is not None:
            backend.drain(previous, operation_id)  # Nothing reads the copy while it goes back.
            undo()
        backend.start(previous, operation_id)
        raise
    finally:
        if marker is not None:
            marker.unlink(missing_ok=True)


def _begin_restart(service: Any, operation_id: str, record: JSON, revision: Any) -> tuple[Rollout, Any]:
    """The row of the restart and its configuration, together: a key rotation never starts in between (#1531)."""
    from . import instance_config

    with getattr(service.coordinator, "_lock", None) or nullcontext():
        instance_config.revision_to_apply(service, revision)
        # Never ``prepare``: nobody waits for that answer, and a late failure would pass for the restart's (#1540).
        run = Rollout.begin(service, {"id": operation_id}, record, mode="rolling", phase="restart")
        if run is None:
            raise AgentError("cluster_not_configured")
        try:
            return run, instance_config.Apply.begin(service, operation_id, revision)
        except Exception:
            run.phase("done")  # Left open, it would keep every other operation waiting.
            raise


def restart_cluster(service: Any, *, operation_id: str | None = None, revision: Any = LATEST) -> JSON:
    """``cluster restart`` (#682, #918): the same release, node by node, serialized by ``deployment_lock``.

    In ``replicated`` mode it also applies the configuration: ``instance_config.revision_to_apply`` (#1528).
    """

    from .storage import deployment_lock, now

    coordinator = _coordinator(service)
    coordinator.assert_primary()
    store = getattr(service, "store", None)
    # Already journaled as queued, it waits for whoever holds the lock for a moment instead of failing there.
    lock: Any = nullcontext()
    if store is not None and operation_id is not None:
        lock = deployment_lock(store.root, timeout=QUEUED_LOCK_WAIT_S)
    elif store is not None:
        lock = deployment_lock(store.root)
    try:
        with lock:
            operation: JSON | None = None
            queued = False
            if store is not None and operation_id is not None:
                try:
                    existing = store.get("operations", operation_id)
                except AgentError:
                    existing = None
                if existing is not None and existing.get("action") == "cluster_restart":
                    operation = existing
                    queued = existing.get("state") == "queued"
            if not queued:
                try:
                    service.ensure_available()
                except AgentError as error:
                    if error.code != "recovery_or_operation_pending":
                        raise
                    raise AgentError("cluster_busy", 409) from None
            state = service.state()
            release = Path(state["release"])
            operation_id = operation_id or str(uuid4())
            if store is not None:
                if operation is None:
                    timestamp = now()
                    generation = state["inventory"].get("generation")
                    operation = {
                        "id": operation_id,
                        "operation": "cluster_restart",
                        "action": "cluster_restart",
                        "state": "running",
                        "stage": "restarting",
                        "generation": generation,
                        "expected_generation": generation,
                        "plan": {},
                        "plan_digest": None,
                        "backup": None,
                        "release": str(release),
                        "error": None,
                        "created_at": timestamp,
                        "updated_at": timestamp,
                        "traffic_released": True,
                        "events": [{"stage": "restarting", "at": timestamp}],
                    }
                    store.put("operations", operation_id, operation)
                else:
                    service.stage(operation, "restarting", state="running")
            record = {
                "plan": {
                    "release": str(release),
                    "release_digest": digest(state["owned_files"]),
                    "generation": state["inventory"]["generation"],
                },
                "inventory": state["inventory"],
            }
            try:
                run, apply = _begin_restart(service, operation_id, record, revision)
                try:
                    _restart_nodes(service, run, operation_id, release, state["inventory"], apply)
                except Exception as error:
                    if apply is None:
                        raise
                    _restart_back(service, run, operation_id, release, state["inventory"], apply, error)
                    raise
                if apply is not None:
                    apply.commit()
                run.phase("done")
            except Exception as error:
                if operation is not None:
                    code = error.code if isinstance(error, AgentError) else type(error).__name__
                    service.stage(operation, "failed", state="failed", error=code)
                raise
            if operation is not None:
                service.stage(operation, "ready", state="succeeded")
            return {
                "state": "restarted",
                "operation_id": operation_id,
                "nodes": [coordinator.settings.node_id, *run.nodes],
            }
    except AgentError as error:
        if error.code == "deployment_busy":
            raise AgentError("cluster_busy", 409) from None
        raise


def _restart_here(service: Any, release: Path, operation_id: str, inventory: JSON, apply: Any) -> None:
    from .instance_config import switch_for

    switch = None if apply is None else switch_for(service, apply.current)
    if switch is None:
        roll_local(service, release, release, operation_id, inventory)
    else:
        roll_local(service, release, release, operation_id, inventory, change=switch.apply, undo=switch.undo)


def _restart_nodes(service: Any, run: Rollout, operation_id: str, release: Path, inventory: JSON, apply: Any) -> None:
    """The primary first: a configuration that stops the start never leaves this node."""
    _restart_here(service, release, operation_id, inventory, apply)
    if apply is not None:
        apply.done.append(run.coordinator.settings.node_id)
    for node in run.nodes:
        run.wait_node("restart", node, timeout=CUTOVER_TIMEOUT_S, code="rolling_node_failed")
        if apply is not None:
            apply.done.append(node)


def _restart_back(
    service: Any, run: Rollout, operation_id: str, release: Path, inventory: JSON, apply: Any, error: Exception
) -> None:
    """The configuration was refused by one node (#1528): the ones already on it go back, one by one."""
    own = run.coordinator.settings.node_id
    node, code = own, error.code if isinstance(error, AgentError) else type(error).__name__
    if isinstance(error, AgentError) and isinstance(error.details, list) and error.details:
        detail = error.details[0]
        node, code = str(detail.get("component") or own), str(detail.get("code") or code)

    def back(name: str) -> None:
        if name == own:
            _restart_here(service, release, operation_id, inventory, apply)
        else:
            run.wait_node("restart", name, timeout=CUTOVER_TIMEOUT_S, code="rolling_node_failed")

    try:
        apply.fail(node, code, back)
    finally:
        run.phase("done")  # A node that did not go back converges to the applied revision on its own.


# --------------------------------------------------------------------------- release transfer


def release_archive(service: Any, name: str) -> Path:
    """A tar of a frozen release of this node, for a follower (#681); only known release names."""
    root = Path(service.config["releases_root"])
    release = root / name
    if "/" in name or name.startswith(".") or not release.is_dir() or release.is_symlink():
        raise AgentError("not_found", 404)
    allowed = set()
    try:
        allowed.add(Path(service.state()["release"]).name)
    except AgentError:
        pass
    for _, record, _ in service.store.plans():
        plan = record.get("plan") or {}
        if plan.get("release"):
            allowed.add(Path(plan["release"]).name)
    if name not in allowed:
        raise AgentError("not_found", 404)
    probe = service.store.root / "probe"
    probe.mkdir(exist_ok=True, mode=0o700)
    archive = probe / f"release-{uuid4().hex}.tar"
    with tarfile.open(archive, "w") as tar:
        tar.add(release, arcname=name, recursive=True)
    return archive


_PYTHON_BIN = re.compile(r"^python(\d+(\.\d+)*t?)?$")


def _allowed_python_dirs(service: Any | None = None) -> set[PurePosixPath]:
    """POSIX directories holding this node's configured Python interpreter (#919)."""
    candidates: list[str] = [sys.executable, getattr(sys, "_base_executable", "")]
    if service is not None:
        config = getattr(service, "config", None)
        if isinstance(config, dict) and isinstance(config.get("python"), str):
            candidates.append(config["python"])
    dirs: set[PurePosixPath] = set()
    for raw in candidates:
        if not raw:
            continue
        for candidate in (raw, os.path.realpath(raw)):
            if candidate.startswith("/") and "\\" not in candidate:
                parent = PurePosixPath(candidate).parent
                if ".." not in parent.parts:
                    dirs.add(parent)
    return dirs


def _is_allowed_venv_interpreter_symlink(
    parts: tuple[str, ...], target: str, allowed_python_dirs: Collection[PurePosixPath]
) -> bool:
    """Allow ``<release>/.venv/bin/python*`` -> host Python interpreter, and nothing else."""
    if len(parts) != 4 or parts[1] != ".venv" or parts[2] != "bin" or not _PYTHON_BIN.fullmatch(parts[3]):
        return False
    if not target.startswith("/") or "\\" in target:
        return False
    target_path = PurePosixPath(target)
    if ".." in target_path.parts or not _PYTHON_BIN.fullmatch(target_path.name):
        return False
    return target_path.parent in allowed_python_dirs


def _partition_safe_members(
    tar: tarfile.TarFile,
    name: str,
    *,
    allowed_python_dirs: Collection[PurePosixPath] | None = None,
) -> tuple[list[tarfile.TarInfo], list[tarfile.TarInfo]]:
    """Validate release tar members and separate external ``.venv/bin/python*`` symlinks (#919)."""
    if not name or "/" in name or "\\" in name or name in (".", "..") or name.startswith("."):
        raise AgentError("unsafe_release_archive", 409)
    python_dirs = _allowed_python_dirs() if allowed_python_dirs is None else set(allowed_python_dirs)
    extractable: list[tarfile.TarInfo] = []
    interpreter_symlinks: list[tarfile.TarInfo] = []
    saw_root_dir = False
    for member in tar.getmembers():
        raw_name = member.name
        if not raw_name or raw_name.startswith("/") or "\\" in raw_name:
            raise AgentError("unsafe_release_archive", 409)
        parts = PurePosixPath(raw_name).parts
        if not parts or parts[0] != name or ".." in parts or "." in parts:
            raise AgentError("unsafe_release_archive", 409)
        if not (member.isdir() or member.isreg() or member.issym()):
            raise AgentError("unsafe_release_archive", 409)
        if parts == (name,):
            if not member.isdir():
                raise AgentError("unsafe_release_archive", 409)
            saw_root_dir = True
            extractable.append(member)
        elif member.issym():
            # Symlinks are allowed only inside .venv/: either relative within the release tree
            # or .venv/bin/python* pointing to this node's Python interpreter (#919).
            if len(parts) < 3 or parts[1] != ".venv":
                raise AgentError("unsafe_release_archive", 409)
            target = member.linkname
            if not target or "\\" in target:
                raise AgentError("unsafe_release_archive", 409)
            if target.startswith("/"):
                if not _is_allowed_venv_interpreter_symlink(parts, target, python_dirs):
                    raise AgentError("unsafe_release_archive", 409)
                interpreter_symlinks.append(member)
            else:
                resolved = posixpath.normpath(posixpath.join(*parts[:-1], target))
                if resolved != name and not resolved.startswith(name + "/"):
                    raise AgentError("unsafe_release_archive", 409)
                extractable.append(member)
        else:
            extractable.append(member)
    if not extractable or not saw_root_dir:
        raise AgentError("unsafe_release_archive", 409)
    return extractable, interpreter_symlinks


def _safe_members(
    tar: tarfile.TarFile,
    name: str,
    *,
    allowed_python_dirs: Collection[PurePosixPath] | None = None,
) -> list[tarfile.TarInfo]:
    extractable, interpreter_symlinks = _partition_safe_members(tar, name, allowed_python_dirs=allowed_python_dirs)
    return [*extractable, *interpreter_symlinks]


def _force_remove(function: Any, path: str, error: BaseException) -> None:
    """Remove a refused copy even where its frozen modes forbid it (read-only files on some systems)."""
    try:
        os.chmod(os.path.dirname(path), 0o700)  # A frozen parent forbids removing its entries.
        os.chmod(path, 0o700)
        function(path)
    except OSError:
        pass


def install_release(service: DeploymentService, name: str, release_digest: str) -> Path:
    """An installed release ``name`` that is, file by file, the planned one; never fetched here (#935)."""
    from .releases import owned_snapshot

    target = Path(service.config["releases_root"]) / name
    if target.is_dir():
        owned = load_json(target / "owned-files.json")
        if digest(owned) == release_digest and owned_snapshot(target) == owned:
            return target
    raise AgentError("follower_release_mismatch", 409)


def install_archive(service: DeploymentService, name: str, release_digest: str, archive: Path) -> Path:
    """Extract the primary's frozen release from ``archive``; keep it only if it is, file by file, the planned one."""
    from .releases import freeze, owned_snapshot

    root = Path(service.config["releases_root"])
    target = root / name
    if target.is_dir():
        return install_release(service, name, release_digest)
    incoming = root / f".incoming-{uuid4().hex}"
    incoming.mkdir(mode=0o755)
    try:
        with tarfile.open(archive, "r") as tar:
            extractable, interpreter_symlinks = _partition_safe_members(
                tar, name, allowed_python_dirs=_allowed_python_dirs(service)
            )
            tar.extractall(incoming, members=extractable, filter="data")
        extracted = incoming / name
        if extracted.is_symlink() or not extracted.is_dir():
            raise AgentError("unsafe_release_archive", 409)
        # The primary's release is frozen (0555 directories): moving a directory to another parent
        # needs write permission on it, and so does restoring .venv/bin/python* symlinks or removing
        # a refused copy. freeze() closes it again.
        for directory in (
            extracted,
            *(path for path in extracted.rglob("*") if path.is_dir() and not path.is_symlink()),
        ):
            os.chmod(directory, 0o755)
        for link_member in interpreter_symlinks:
            destination = incoming.joinpath(*PurePosixPath(link_member.name).parts)
            if destination.exists() or destination.is_symlink():
                raise AgentError("unsafe_release_archive", 409)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(link_member.linkname, destination)
        owned = load_json(extracted / "owned-files.json")
        if digest(owned) != release_digest or owned_snapshot(extracted) != owned:
            raise AgentError("follower_release_mismatch", 409)
        os.replace(extracted, target)
        freeze(target)
        return target
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(incoming, onexc=_force_remove)


# --------------------------------------------------------------------------- the follower


class Follower:
    """A follower's (or a non-primary candidate's) side: answer the primary's phases."""

    def __init__(self, service: DeploymentService) -> None:
        self.service = service
        self.coordinator = _coordinator(service)
        # (operation, phase, announcement): a phase announced again (``recover complete``) is a new order.
        self.done: set[tuple[str, str, str]] = set()
        self._round = ""
        self.started_services = False
        self.agent_attempted: str | None = None  # The agent target already tried, once per target (#689).
        self.retry_at = 0.0  # When a node out of the pool tries to converge again (#1001).
        self.config_retry_at = 0.0  # The same for its copy of the configuration (#1528).
        self.config_problem: str | None = None

    def _active(self) -> tuple[Path | None, JSON]:
        try:
            state = self.service.state()
        except AgentError:
            return None, {}
        return Path(state["release"]), dict(state)

    def _answer(self, operation_id: str, phase: str, epoch: int, answer: str) -> None:
        release, state = self._active()
        generation = (state.get("inventory") or {}).get("generation") if state else None
        self.coordinator.acknowledge(operation_id, answer, epoch, release=str(release or ""), generation=generation)
        self.done.add((operation_id, phase, self._round))

    def _stop(self, release: Path | None, operation: str) -> None:
        """Out of the pool: the services stopped, whatever release the pointer names (#1001)."""
        if release is None:
            return
        try:
            self.service.backend.drain(release, operation)
        except Exception as error:  # noqa: BLE001 - the marker stays; the readiness keeps the node out
            log_internal_error(error)

    def drained(self) -> bool:
        """This node holds its own drain marker of a cluster update (``cluster_drain``)."""
        try:
            value = json.loads(Path(self.service.config["maintenance_marker"]).read_text())
        except (OSError, ValueError):
            return False
        return isinstance(value, dict) and value.get("stage") == DRAIN_STAGE

    def converge(self) -> bool:
        """Back into the pool on the release the cluster runs, once every rollout is settled (#1001).

        True when the node serves again. On a failure the services stop, the marker stays and the
        node reports ``out_of_pool``; it tries again after ``OUT_OF_POOL_RETRY_S``.
        """
        if not self.drained():
            return True
        last = self.coordinator.last_rollout()
        cluster = self.coordinator.cluster_release()
        if (last is not None and last["phase"] not in SETTLED) or cluster is None:
            return False  # An update in progress, or one a primary still has to decide: wait.
        now = time.monotonic()
        if now < self.retry_at:
            return False
        active, _ = self._active()
        release: Path | None = active
        try:
            if active is None or active.name != cluster["release"]:
                from .assembly import joined_release

                release = joined_release(self.service, cluster["release"], cluster["release_digest"])
            if release is None:
                raise AgentError("active_release_missing", 409)
            self._switch(release, "cluster-rejoin")
        except Exception as error:  # noqa: BLE001 - reported on the node row, retried later
            if not isinstance(error, AgentError):
                log_internal_error(error)
            self._stop(release, "cluster-rejoin")
            self.retry_at = now + OUT_OF_POOL_RETRY_S
            self.coordinator.agent_problem = ("out_of_pool", cluster["release"])
            return False
        Path(self.service.config["maintenance_marker"]).unlink(missing_ok=True)
        self.started_services = True
        self.retry_at = 0.0
        self.coordinator.agent_problem = None
        return True

    def _switch(self, release: Path, operation: str) -> None:
        from .execution import health

        backend = self.service.backend
        inventory = load_json(release / "inventory.json")
        owned = load_json(release / "owned-files.json")
        backend.cutover(release)
        backend.start(release, operation)
        health(self.service, inventory)
        self.service._write_active(release, inventory, owned)

    def _run(self, row: tuple[Any, ...]) -> None:
        operation_id, epoch, phase, name, release_digest, current_node = row[:6]
        if phase in ("rolling", "restart"):
            # One node at a time (#682): act only on this node's turn, once per operation.
            if current_node != self.coordinator.settings.node_id or (operation_id, phase, self._round) in self.done:
                return
            active, _ = self._active()
            if active is None:
                raise AgentError("active_release_missing", 409)
            target = Path(self.service.config["releases_root"]) / name if phase == "rolling" else active
            switch = None
            if phase == "restart":
                from .instance_config import switch_for

                switch = switch_for(self.service, row[7] if len(row) > 7 else None)
            if switch is None:
                roll_local(self.service, active, target, operation_id)
            else:
                roll_local(self.service, active, target, operation_id, change=switch.apply, undo=switch.undo)
            if target != active:
                self.service._write_active(
                    target, load_json(target / "inventory.json"), load_json(target / "owned-files.json")
                )
            self._answer(operation_id, phase, int(epoch), ACKS[phase])
            return
        if (operation_id, phase, self._round) in self.done or phase == "done":
            return
        marker = Path(self.service.config["maintenance_marker"])
        active, _ = self._active()
        if phase == "prepare":
            from .assembly import local_release

            local_release(self.service, name, release_digest)  # Built here from the plan's inputs (#935).
            answer = "prepared"
        elif phase == "drain":
            atomic_json(marker, {"stage": DRAIN_STAGE, "operation": operation_id}, 0o644)
            if active is not None:
                self.service.backend.drain(active, operation_id)
            answer = "drained"
        elif phase == "cutover":
            target = Path(self.service.config["releases_root"]) / name
            if active is None or active.name != name:
                try:
                    self._switch(target, operation_id)
                except Exception:
                    # Out of the pool (#1001): never back to the old release against the migrated database.
                    self._stop(target, operation_id)
                    raise
            answer = "healthy"
        elif phase == "resume":
            if active is None or active.name != name:
                return  # Its cutover failed: the marker stays until converge() succeeds (#1001).
            marker.unlink(missing_ok=True)
            answer = "resumed"
        elif phase == "abort":
            marker.unlink(missing_ok=True)
            if active is not None:
                self.service.backend.start(active, operation_id)
            answer = "aborted"
        else:
            return
        self._answer(operation_id, phase, int(epoch), answer)

    def _join(self) -> None:
        """No update in progress: install the release the cluster runs, then start the services once."""
        if self.drained():
            self.converge()  # Out of the pool since an update: back on the cluster's release (#1001).
            return
        from .instance_config import converge as converge_config

        if not converge_config(self.service, self):
            return  # Without any copy of the configuration (#1528) no release can start.
        cluster = self.coordinator.cluster_release()
        active, _ = self._active()
        if cluster is not None and (active is None or active.name != cluster["release"]):
            from .assembly import joined_release

            try:
                release = joined_release(self.service, cluster["release"], cluster["release_digest"])
                self._switch(release, "cluster-join")
            except Exception as error:
                # On the node's row (#1530): the Nós page is where whoever included the node looks.
                code = error.code if isinstance(error, AgentError) else "release_not_installed"
                self.coordinator.agent_problem = (code, cluster["release"])
                raise
            self.coordinator.agent_problem = None
            self.started_services = True
            return
        self.ensure_started()  # The launcher waits for the agent (--wait-for-agent).
        self.follow_agent()
        if self.config_problem and self.coordinator.agent_problem is None:
            self.coordinator.agent_problem = (self.config_problem, "")

    def follow_agent(self) -> None:
        """Outside an operation, follow the agent version the primary set (#689), once per target."""
        from . import selfupdate

        target = self.coordinator.agent_target()
        if target is None or target["version"] == selfupdate.agent_version():
            self.coordinator.agent_problem = None  # On the target, or no target: nothing to report (#937).
            return
        problem = self.coordinator.agent_problem
        if problem is not None and problem[1] != target["release"]:
            self.coordinator.agent_problem = None  # A new target: the old problem says nothing about it.
        if target["release"] == self.agent_attempted:
            return
        self.agent_attempted = target["release"]
        try:
            selfupdate.follow_agent_target(self.service)
        except AgentError as error:
            self.coordinator.problem = error.code
            self.coordinator.agent_problem = (error.code, target["release"])
        else:
            if self.coordinator.problem == "agent_update_manual":
                self.coordinator.agent_problem = ("agent_update_manual", target["release"])

    def _held_services(self) -> list[str]:
        """Services whose launcher is waiting for the agent while expected running (#916)."""
        control = self.service.config.get("service_control")
        if not isinstance(control, dict) or not control.get("state_root"):
            return []
        state_root = Path(control["state_root"])
        if not state_root.is_dir():
            return []
        held: list[str] = []
        for entry in sorted(state_root.iterdir()):
            if not entry.is_dir():
                continue
            state = read_control_json(entry / "state.json")
            if state is not None and state.get("state") == "waiting" and state.get("reason") == "agent":
                held.append(entry.name)
        return held

    def ensure_started(self) -> None:
        """Start this node's services on boot and reconcile launchers held under --wait-for-agent (#681, #916)."""
        if self.drained():
            self.converge()  # A primary that was a drained follower (#1001).
            return
        if Path(self.service.config["maintenance_marker"]).exists():
            return
        active, _ = self._active()
        if active is None:
            return
        if not self.started_services or self._held_services():
            self.service.backend.start(active, "cluster-start")
            self.started_services = True

    def tick(self) -> None:
        primary = self.coordinator.primary()
        if primary is None or self.coordinator.is_primary:
            return
        row = self.coordinator.query_one(
            # to_jsonb: the column of version 9 (#1528), read as NULL before a candidate added it.
            "SELECT operation_id, epoch, phase, release, release_digest, current_node, phase_started_at,"
            " (to_jsonb(r) ->> 'config_revision')::bigint FROM skeleton_deploy.rollout r"
            " WHERE epoch = %s ORDER BY started_at DESC LIMIT 1",
            (primary["epoch"],),
        )
        self._round = str(row[6]) if row is not None else ""
        try:
            if row is not None and row[2] not in ("done",):
                self._run(row)
            else:
                self._join()
        except AgentError as error:
            if row is not None and row[2] != "done":
                self._answer(row[0], row[2], int(row[1]), f"failed:{error.code}")
            else:
                raise
        except Exception as error:  # noqa: BLE001 - journaled as the node's answer; the primary decides
            log_internal_error(error)
            if row is not None and row[2] != "done":
                self._answer(row[0], row[2], int(row[1]), f"failed:{type(error).__name__}")
