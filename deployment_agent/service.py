"""Approval-bound durable operations. The journal is authoritative across DB restores."""

import json
import os
import threading
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from threading import Lock
from typing import Any
from uuid import uuid4

from packaging.version import Version

from skeleton_protocol.archive import validate_package
from skeleton_protocol.contract import ENVELOPE
from skeleton_protocol.errors import PackageError
from skeleton_protocol.release import match_release_target, package_kind, read_release_member, validate_release
from skeleton_protocol.suite_package import validate_suite_package

from . import (
    adoption,
    catalogue,
    coordination,
    environments,
    execution,
    planning,
    publishers,
    recipe,
    recovery,
    rescue,
    selfupdate,
    sources,
)
from .backends import backend_for
from .catalogue import NoRedirect  # noqa: F401 - public name, importable from here
from .config import Config
from .execution import APP_ACTIVATION_UPGRADE_CORE  # noqa: F401 - public name, importable from here
from .releases import (
    check_drift,
)
from .storage import (
    AgentError,
    Store,
    atomic_bytes,
    atomic_json,
    canonical,
    deployment_lock,
    digest,
    file_hash,
    identifier,
    load_json,
    log_internal_error,
    now,
)
from .types import JSON, ActiveState, Plan, StrPath


def _cluster_event(event: str, node_id: str, actor_id: Any) -> None:
    """A cluster action asked from the screen (#1239): the node and who asked, nothing else."""
    import sys

    try:
        actor = identifier(actor_id) if actor_id is not None else None
    except AgentError:
        actor = None
    print(
        json.dumps({"event": event, "node_id": node_id, "actor_id": actor}, sort_keys=True), file=sys.stderr, flush=True
    )


class DeploymentService:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.store = Store(config["storage_root"])
        (self.store.root / "probe").mkdir(exist_ok=True, mode=0o700)
        Path(config["releases_root"]).mkdir(parents=True, exist_ok=True, mode=0o755)
        Path(config["maintenance_marker"]).parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        self.backend = backend_for(config, self.store)
        self.worker: threading.Thread | None = None
        self._drift: tuple[str, float, str, str | None] | None = None
        self._drift_lock, self._drift_hashing = Lock(), Lock()
        self.drift_wake: threading.Event | None = None  # Set by the drift loop (#1164).
        # Cluster of agents (#678): None on a single node, which works exactly as before.
        self.coordinator = coordination.coordinator_for(
            config, agent_version=selfupdate.agent_version() or "", agent_protocol=recipe.AGENT_PROTOCOL
        )
        self.bus: Any = None  # The bus between agents in PostgreSQL, started by serve (#933).
        self.rollout: Any = None  # The operation in flight across the cluster (#681).
        self.request_restart: Any = None  # Set by serve(): restart outside a request (#689).

    def assert_primary(self) -> None:
        """In a cluster, only the primary migrates and changes the shared state (#678)."""
        coordinator = getattr(self, "coordinator", None)
        if coordinator is not None:
            coordinator.assert_primary()

    def cluster_status(self) -> JSON:
        coordinator = getattr(self, "coordinator", None)
        if coordinator is None:
            return {"mode": "single"}
        return coordinator.snapshot()  # Built by the coordination loop (#1164): no query here.

    def publish_cluster_release(self) -> None:
        """The primary records the release the cluster runs, for the nodes that join (#681)."""
        coordinator = getattr(self, "coordinator", None)
        if coordinator is None or not coordinator.is_primary:
            return
        try:
            state = self.state()
        except AgentError:
            return
        coordinator.publish_release(state["release"], state["inventory"]["generation"], digest(state["owned_files"]))

    def _cluster_nodes(self, node_id: Any) -> tuple[Any, JSON, dict[str, JSON]]:
        """The primary's coordinator, the node named and every node; refused like the CLI, and while busy."""
        from .coordination import NODE_ID

        coordinator = getattr(self, "coordinator", None)
        if coordinator is None:
            raise AgentError("cluster_not_configured", 409)
        coordinator.assert_primary()
        if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
            raise AgentError("invalid_node_id")
        try:
            self.ensure_available()
        except AgentError as error:
            if error.code != "recovery_or_operation_pending":
                raise
            raise AgentError("cluster_busy", 409) from None
        nodes = {node["node_id"]: node for node in coordinator.nodes()}
        if node_id not in nodes:
            raise AgentError("node_not_found", 404)
        return coordinator, nodes[node_id], nodes

    def cluster_forget(self, node_id: Any, *, actor_id: Any = None) -> JSON:
        """Take a node that left off the list (#1239): only one without a heartbeat for FORGET_AFTER_S."""
        from . import joins
        from .coordination import FORGET_AFTER_S

        coordinator, node, _nodes = self._cluster_nodes(node_id)
        if node["heartbeat_age_s"] < FORGET_AFTER_S:
            raise AgentError("node_recently_seen", 409)
        joins.forget(coordinator, node_id)
        _cluster_event("agent.cluster_node_forgotten", node_id, actor_id)
        return {"state": "forgotten", "node_id": node_id}

    def cluster_handover(self, node_id: Any, *, actor_id: Any = None) -> JSON:
        """Give the primary's role to ``node_id`` (#1239): an alive candidate on the same release, no problem."""
        coordinator, node, nodes = self._cluster_nodes(node_id)
        primary = coordinator.primary()
        current = nodes.get(primary["node_id"]) if primary else None
        if current is not None and (
            node["release"] != current["release"] or node["generation"] != current["generation"]
        ):
            raise AgentError("handover_target_behind", 409)
        if node.get("problem"):
            raise AgentError("handover_target_invalid", 409)
        result = coordinator.request_handover(node_id, busy=False)
        _cluster_event("agent.cluster_handover_requested", node_id, actor_id)
        return result

    def cluster_restart(self, **revision: Any) -> JSON:
        """Restart every node with the same release, one at a time, in the background (#682, #918).

        ``revision``: the configuration to apply (``instance_config.revision_to_apply``).
        """
        from contextlib import nullcontext

        from . import instance_config, rollout
        from .storage import deployment_lock

        coordinator = getattr(self, "coordinator", None)
        if coordinator is None:
            raise AgentError("cluster_not_configured")
        coordinator.assert_primary()
        store = getattr(self, "store", None)
        lock = deployment_lock(store.root) if store is not None else nullcontext()
        try:
            with lock:
                try:
                    self.ensure_available()
                except AgentError as error:
                    if error.code != "recovery_or_operation_pending":
                        raise
                    raise AgentError("cluster_busy", 409) from None  # An operation or a recovery is in flight.
                instance_config.revision_to_apply(self, **revision)  # Said to the person now, not in the journal.
                operation_id = str(uuid4())
                if store is not None:
                    state = self.state()
                    timestamp = now()
                    generation = state["inventory"].get("generation")
                    store.put(
                        "operations",
                        operation_id,
                        {
                            "id": operation_id,
                            "operation": "cluster_restart",
                            "action": "cluster_restart",
                            "state": "queued",
                            "stage": "queued",
                            "generation": generation,
                            "expected_generation": generation,
                            "plan": {},
                            "plan_digest": None,
                            "backup": None,
                            "release": state["release"],
                            "error": None,
                            "created_at": timestamp,
                            "updated_at": timestamp,
                            "traffic_released": True,
                            "events": [{"stage": "queued", "at": timestamp}],
                        },
                    )
        except AgentError as error:
            if error.code == "deployment_busy":
                raise AgentError("cluster_busy", 409) from None
            raise
        self.worker = threading.Thread(
            target=rollout.restart_cluster,
            args=(self,),
            kwargs={"operation_id": operation_id, **revision},
            daemon=False,
            name=f"deployment-{operation_id}",
        )
        self.worker.start()
        return {"state": "started", "operation_id": operation_id}

    def describe_node(self) -> JSON:
        """The active release of this node, for the heartbeat."""
        from .coordination import read_services

        services = read_services((self.config.get("service_control") or {}).get("state_root"))
        try:
            state = self.state()
        except AgentError:
            return {"release": "", "generation": None, "services": services}
        return {"release": state["release"], "generation": state["inventory"].get("generation"), "services": services}

    def state(self) -> ActiveState:
        path = self.store.root / "active.json"
        if not path.exists():
            raise AgentError("deployment_not_initialized", 409)
        return load_json(path)

    def _write_active(self, release: StrPath, inventory: JSON, owned_files: JSON) -> None:
        """The active release changed: record it and drop the inventory's drift cache (#281)."""
        atomic_json(
            self.store.root / "active.json",
            {"release": str(release), "inventory": inventory, "owned_files": owned_files},
        )
        self._drift = None
        self.wake_drift_check()  # The loop hashes the new release now, not the next inventory (#1164).

    def _drift_init(self) -> None:
        if not hasattr(self, "_drift_hashing"):  # Services built without __init__ (tests).
            self._drift, self._drift_lock, self._drift_hashing = getattr(self, "_drift", None), Lock(), Lock()

    def drift_status(self, state: ActiveState, *, max_age: float) -> tuple[str | None, str]:
        """``(error code or None, checked_at)``, hashing the release when the last result is older than ``max_age``.

        Only the drift loop and an inventory with ``drift_check_interval`` 0 call it (#281, #1164).
        One hash at a time; readers of the last result never wait for it. preview, execute,
        finish, recover and reconcile_interrupted keep calling check_drift themselves.
        """
        if str(self.backend.active()) != state["release"]:
            return "active_pointer_conflict", now()
        self._drift_init()

        def recent() -> tuple[str | None, str] | None:
            cached = self._drift
            if max_age and cached and cached[0] == state["release"] and time.monotonic() - cached[1] < max_age:
                return cached[3], cached[2]
            return None

        if (hit := recent()) is not None:
            return hit
        with self._drift_hashing:
            if (hit := recent()) is not None:  # Hashed by another thread while this one waited.
                return hit
            try:
                check_drift(state["release"], state["owned_files"])
                error = None
            except AgentError as exc:
                error = exc.code
            result = (state["release"], time.monotonic(), now(), error)
            with self._drift_lock:
                self._drift = result
            return error, result[2]

    def drift_snapshot(self, state: ActiveState) -> tuple[str | None, str | None]:
        """The last drift result of the active release for inventory(), never hashing it (#1164).

        The drift loop renews it before ``drift_check_interval`` runs out; a missing or old result
        wakes the loop and is answered as it is (``checked_at`` None when there is none yet). With
        the interval at 0 the operator turned the snapshot off: the request hashes, as before.
        """
        if str(self.backend.active()) != state["release"]:
            return "active_pointer_conflict", now()
        interval = self.config.get("drift_check_interval", 300)
        if not interval:
            return self.drift_status(state, max_age=0)
        self._drift_init()
        with self._drift_lock:
            cached = self._drift
        if cached and cached[0] == state["release"]:
            if time.monotonic() - cached[1] >= interval:
                self.wake_drift_check()
            return cached[3], cached[2]
        self.wake_drift_check()
        return None, None

    def wake_drift_check(self) -> None:
        wake = getattr(self, "drift_wake", None)
        if wake is not None:
            wake.set()

    def refresh_drift(self) -> None:
        """One pass of the drift loop (#1164): hash the active release when its result is about to expire."""
        interval = self.config.get("drift_check_interval", 300)
        if not interval:
            return
        try:
            state = self.state()
        except AgentError:
            return  # deployment_not_initialized: nothing to check yet.
        self.drift_status(state, max_age=interval * 0.8)

    def inventory(self) -> JSON:
        state = self.state()
        result = json.loads(canonical(state["inventory"]))
        rows = self.store.operations(limit=50)
        result["operations"] = [self.public_operation(row, include_plan=False) for row in rows]
        result["maintenance"] = Path(self.config["maintenance_marker"]).exists()
        error, checked_at = self.drift_snapshot(state)
        if error:
            result["error"] = error
        result["drift_checked_at"] = checked_at
        quarantine = self.store.recent_quarantine()
        if quarantine:
            # Unreadable state files set aside lately (#1235): how many and when, never names or content.
            result["quarantine"] = {"count": len(quarantine), "last_at": quarantine[-1].get("at")}
        result["agent"] = {
            "version": selfupdate.agent_version(),
            "self_update": bool(self.config.get("agent_root")),
            "protocol": recipe.AGENT_PROTOCOL,  # The deployment protocol this agent runs (#1143).
            # What this agent offers beyond the routes every agent has (#1228): a closed list.
            "features": list(rescue.FEATURES),
        }
        previous = selfupdate.previous_version(self.config)
        if previous is not None:
            result["agent"]["previous"] = previous  # What "voltar o agente" returns to (#1231).
        fallback = selfupdate.entry_fallback(self.config)
        if fallback is not None:
            # The volume's version never served three times: this is the image's agent (#1002).
            result["agent"]["fallback"] = fallback
        from .reconcile import last_reconcile

        reconciled = last_reconcile(self.config)
        if reconciled is not None and (reconciled["error"] or reconciled["kept"] or reconciled["changed"]):
            # What the last start changed in, kept from or refused of the environment (#1237): names only.
            result["config_reconcile"] = reconciled
        boot_error = selfupdate.boot_error(self.config)
        if boot_error is not None:
            # Why that version did not stay up (#1236): class, code and reason, never a message.
            result["agent"]["boot_error"] = boot_error
        from .coordination import read_services

        # web, worker and scheduler of this node, as the launchers last wrote them (#939): never a pid.
        result["services"] = read_services((self.config.get("service_control") or {}).get("state_root"))
        if not result["agent"]["self_update"]:
            # What the screen tells the operator to do by hand (#775): only paths, never content.
            result["agent"]["manual_update"] = selfupdate.manual_update(self.config, self.store.root)
        return result

    def upload(self, data: bytes, *, origin: JSON | None = None) -> JSON:
        """Verify and keep a package; on the primary of a cluster, also record where it came from (#935)."""
        result = self._upload(data)
        from .assembly import record_upload

        record_upload(self, data, result, origin)
        return result

    def _upload(self, data: bytes) -> JSON:
        maximum = self.config.get("max_upload_bytes", 128 * 1024 * 1024)
        if not isinstance(data, bytes) or not data or len(data) > maximum:
            raise AgentError("invalid_upload_size", 413)
        temporary = self.store.root / "uploads" / f".{uuid4()}.upload"
        atomic_bytes(temporary, data)
        try:
            try:
                kind = package_kind(temporary)
                if kind == "release":
                    return self._upload_release(temporary)
                if kind == "suite":
                    return self._upload_suite(temporary)
                if kind == "agent":
                    return self._upload_agent(temporary)
                package = validate_package(temporary, publishers.service_trust(self), contract=ENVELOPE)
            except PackageError:
                raise AgentError("package_verification_failed") from None
            # A publisher registered on the page signs only apps, never the core (#1042).
            publishers.require_kind(self.config, package.manifest)
            self._store_upload(temporary, package.digest)
            return {"digest": package.digest, "kind": package.manifest["kind"], "manifest": package.manifest}
        finally:
            temporary.unlink(missing_ok=True)

    def _store_upload(self, temporary: Path, artifact: str) -> None:
        """Keep a verified artifact in uploads/ under its digest, read-only; reuse an identical one."""
        destination = self.store.path("uploads", artifact)
        if destination.exists():
            if file_hash(destination) != artifact:
                raise AgentError("stored_artifact_corrupted", 409)
        else:
            os.replace(temporary, destination)
            os.chmod(destination, 0o400)

    def _upload_suite(self, temporary: Path) -> JSON:
        """A suite package (#1148): its signature and its manifest; the members come apart."""
        suite = validate_suite_package(temporary, publishers.service_trust(self), contract=ENVELOPE)
        publishers.require_kind(self.config, suite.manifest)
        self._store_upload(temporary, suite.digest)
        return {"digest": suite.digest, "kind": "suite", "manifest": suite.manifest}

    def _upload_agent(self, temporary: Path) -> JSON:
        """The agent's own package (#1153): kept by digest; the agent decides on ``POST /agent/update``."""
        from skeleton_protocol.agent_package import validate_agent_package

        verified = validate_agent_package(temporary, publishers.service_trust(self))
        publishers.require_kind(self.config, verified.manifest)  # Agent packages: the agent file only.
        self._store_upload(temporary, verified.digest)
        manifest = verified.manifest
        offer = self._agent_offer({"version": manifest["version"]})
        offer.update(protocol=manifest["protocol"], security=manifest.get("security", False))
        return {"digest": verified.digest, "kind": "agent", "manifest": manifest, "agent": offer}

    def _release_target(self, manifest: JSON) -> JSON | None:
        try:
            environment = self.backend.target_environment()
        except Exception:  # noqa: BLE001 - an unknown target means no publisher environment, not a failed upload
            return None
        return match_release_target(manifest, environment)

    def _upload_release(self, temporary: Path) -> JSON:
        """A release package (#495): keep it and its core package, and record the target's environment."""
        verified = validate_release(temporary, publishers.service_trust(self), contract=ENVELOPE)
        publishers.require_kind(self.config, verified.manifest)  # Release packages: the agent file only.
        target = self._release_target(verified.manifest)
        core = read_release_member(verified, verified.manifest["core"]["path"])
        if target is not None:
            environments.check(self.store, verified)  # A conflict refuses the upload before anything is kept.
        self._store_upload(temporary, verified.digest)
        core_temporary = self.store.root / "uploads" / f".{uuid4()}.upload"
        atomic_bytes(core_temporary, core)
        try:
            self._store_upload(core_temporary, verified.core_digest)
        finally:
            core_temporary.unlink(missing_ok=True)
        if target is not None:
            environments.record(self.store, verified, target["id"])
        return {
            "digest": verified.digest,
            "kind": "release",
            "manifest": verified.manifest,
            "core": {"digest": verified.core_digest, "manifest": verified.core_manifest},
            "target": target["id"] if target else None,
            "agent": self._agent_offer(verified.manifest.get("agent"), self._protocol(verified.core_digest)),
        }

    def _protocol(self, core_digest: str) -> JSON | None:
        """The deployment protocol the release's core requires and whether this agent runs it (#1145).

        ``None`` for a core released before the deployment document (#1143), where the line rule
        decides, and for an unreadable document, which the preview refuses.
        """
        from skeleton_protocol.archive import core_deployment_document
        from skeleton_protocol.deployment import protocol_supported

        from .planning import documented
        from .releases import verified

        package = verified(self.store, self.config, core_digest)
        if not documented(package.manifest["version"]):
            return None
        try:
            document = core_deployment_document(package)
        except PackageError:
            return None
        if document is None:
            return None
        required = document["protocol"]
        return {
            "required": required,
            "agent": recipe.AGENT_PROTOCOL,
            "supported": protocol_supported(required, recipe.AGENT_PROTOCOL),
        }

    @staticmethod
    def _agent_offer(agent: JSON | None, protocol: JSON | None = None) -> JSON:
        """The agent a release package brings, whether it is newer (#497), and the protocol (#1145)."""
        version = (agent or {}).get("version")
        current = selfupdate.agent_version()
        newer = bool(version and current and Version(version) > Version(current))
        offer: JSON = {"version": version, "update_required": newer}
        if protocol is not None:
            offer["protocol"] = protocol
        return offer

    def update_agent(self, release: str, *, actor_id: str | None = None) -> JSON:
        return selfupdate.update(self, release, actor_id=actor_id)

    def initialize(
        self, inventory_path: StrPath, *, core_package: StrPath, app_packages: Iterable[StrPath] = ()
    ) -> JSON:
        return adoption.initialize(self, inventory_path, core_package=core_package, app_packages=app_packages)

    def ensure_available(self, *, ignore_plan: str | None = None) -> None:
        coordinator = getattr(self, "coordinator", None)
        if coordinator is not None and not coordinator.is_primary:
            raise AgentError("not_primary", 409)
        if Path(self.config["maintenance_marker"]).exists() or any(
            state in ("queued", "running", "interrupted") for state in self.store.operation_states().values()
        ):
            raise AgentError("recovery_or_operation_pending", 409)
        # One preparation at a time (#298); prepare() ignores its own record.
        if any(
            record.get("state") == "preparing" and plan_id != ignore_plan for plan_id, record, _ in self.store.plans()
        ):
            raise AgentError("recovery_or_operation_pending", 409)

    def ensure_agent_changeable(self) -> None:
        """Update, rollback or restart of this node's agent (#1231): refused only while something runs.

        Unlike ``ensure_available``, a failed or interrupted operation and the maintenance marker
        never refuse it: an agent that left the site in maintenance must be replaceable by a fixed
        one, and the new start reconciles and rolls back again. An operation in flight, a plan in
        preparation and a live worker thread still do.
        """
        if any(state in ("queued", "running") for state in self.store.operation_states().values()):
            raise AgentError("recovery_or_operation_pending", 409)
        if any(record.get("state") == "preparing" for _, record, _ in self.store.plans()):
            raise AgentError("recovery_or_operation_pending", 409)
        worker = getattr(self, "worker", None)
        if worker is not None and worker.is_alive():
            raise AgentError("deployment_busy", 409)

    def plan_status(self, plan_id: str) -> JSON:
        return planning.plan_status(self, plan_id)

    def preview(self, action: str, artifacts: list[str] | None = None, app_ids: list[str] | None = None) -> JSON:
        """Validate quickly, record the plan as ``preparing`` and build it in a thread (#298).

        The web request no longer waits for the release copy, pip, checks and image build:
        it receives ``{id, state}`` and follows ``GET /plans/<id>``.
        """
        plan_id = planning.request_preview(self, action, artifacts, app_ids)
        # The lock is released before the thread starts; prepare() takes it again and rechecks.
        self.worker = threading.Thread(target=self.prepare, args=(plan_id,), daemon=False, name=f"preview-{plan_id}")
        self.worker.start()
        return {"id": plan_id, "state": "preparing"}

    def preview_set(self, body: JSON) -> JSON:
        """A plan chosen from the catalogue (#1091): recorded now, fetched and built in a thread."""
        plan_id = planning.request_set_preview(self, body)
        self.worker = threading.Thread(target=self.prepare, args=(plan_id,), daemon=False, name=f"preview-{plan_id}")
        self.worker.start()
        return {"id": plan_id, "state": "preparing"}

    def prepare(self, plan_id: str) -> Plan | None:
        return planning.prepare(self, plan_id)

    def submit(
        self,
        plan_id: str,
        plan_digest: str,
        generation: int,
        operation_id: str,
        actor_id: str,
        request_id: str,
        mode: str | None = None,
        source: str | None = None,
    ) -> JSON:
        operation, created = execution.queue_operation(
            self, plan_id, plan_digest, generation, operation_id, actor_id, request_id, mode=mode, source=source
        )
        if not created:
            return self.public_operation(operation)
        operation_id = operation["id"]
        self.worker = threading.Thread(
            target=self.execute, args=(operation_id,), daemon=False, name=f"deployment-{operation_id}"
        )
        self.worker.start()
        return self.public_operation(operation)

    def public_operation(self, operation: Mapping[str, Any], include_plan: bool = True) -> JSON:
        keys = (
            "id",
            "operation",
            "action",
            "state",
            "stage",
            "generation",
            "expected_generation",
            "plan_digest",
            "backup",
            "release",
            "error",
            "rollback",
            "rollback_error",
            "out_of_pool",
            "created_at",
            "updated_at",
            "traffic_released",
        )
        result = {key: operation.get(key) for key in keys}
        if include_plan:
            # When each stage happened (#1492): the stage and its moment only, never the log's name.
            result["steps"] = [
                {"stage": event["stage"], "at": event["at"]}
                for event in operation.get("events") or ()
                if isinstance(event.get("stage"), str) and isinstance(event.get("at"), str)
            ]
            result["plan"] = operation["plan"]
        return result

    def operation(self, operation_id: str) -> JSON:
        return self.public_operation(self.store.get("operations", identifier(operation_id)))

    def stage(self, operation: JSON, stage: str, *, log: str | None = None, **changes: Any) -> None:
        operation.update(changes)
        operation["stage"] = stage
        operation["updated_at"] = now()
        event = {"stage": stage, "at": operation["updated_at"]}
        if log:
            event["log"] = (
                log  # Only the file name under logs/<operation>/ (#244), its content leaves only redacted (#1232).
            )
        operation["events"].append(event)
        self.store.put("operations", operation["id"], operation)
        self.publish_status(operation)

    def publish_status(self, operation: JSON) -> None:
        """What the maintenance page of the web container shows (#1006): never an error code or a path.

        ``<service_control.control_root>/status.json``, which the application containers mount
        read-only; a failure to write it never fails the operation.
        """
        control = self.config.get("service_control")
        if not isinstance(control, dict) or not control.get("control_root"):
            return
        value = {
            "stage": operation["stage"],
            "state": operation["state"],
            "rollback": operation.get("rollback"),
            "updated_at": operation["updated_at"],
        }
        try:
            atomic_json(Path(control["control_root"]) / "status.json", value, 0o644)
        except OSError as error:
            log_internal_error(error)

    def settle(self, operation: JSON, **changes: Any) -> None:
        """Change the operation's fields, such as its state, without a new stage in its events.

        The public status follows (#1244): a failure that waits for the administrator must turn the
        maintenance page from "in progress" to "waits for a decision", and offer the console.
        """
        operation.update(changes)
        operation["updated_at"] = now()
        self.store.put("operations", operation["id"], operation)
        self.publish_status(operation)

    def maintain(self, operation: JSON) -> None:
        atomic_json(
            self.config["maintenance_marker"], {"operation": operation["id"], "stage": operation["stage"]}, 0o644
        )

    def execute(self, operation_id: str) -> None:
        return execution.execute(self, operation_id)

    def finish(self, operation: JSON, record: JSON) -> None:
        return execution.finish(self, operation, record)

    def health(self, inventory: JSON) -> None:
        return execution.health(self, inventory)

    def reconcile_interrupted(self) -> None:
        return recovery.reconcile_interrupted(self)

    def rollback_automatically(self, operation: JSON, record: JSON) -> bool:
        return recovery.rollback_automatically(self, operation, record)

    def rollback_interrupted(self) -> None:
        return recovery.rollback_interrupted(self)

    @staticmethod
    def _recoverable(operation: JSON, record: JSON, state: ActiveState) -> bool:
        return recovery.recoverable(operation, record, state)

    def prune(self, *, plan_days: float = 7, backup_days: float | None = None, apply: bool = False) -> JSON:
        return recovery.prune(self, plan_days=plan_days, backup_days=backup_days, apply=apply)

    def recover(
        self, operation_id: str, action: str, *, acknowledge_new_writes: bool = False, external_restored: bool = False
    ) -> JSON:
        return recovery.recover(
            self,
            operation_id,
            action,
            acknowledge_new_writes=acknowledge_new_writes,
            external_restored=external_restored,
        )

    def journal(self) -> JSON:
        return {"operations": [self.public_operation(row) for row in self.store.operations()]}

    def recover_online(
        self, operation_id: str, action: str, *, acknowledge_new_writes: bool = False, external_restored: bool = False
    ) -> JSON:
        """``recover`` through the daemon (#1005): refused at once, or run in a thread.

        What ``recover`` would refuse before doing anything is refused here, synchronously; the
        recovery itself (minutes, for a restore) runs in ``self.worker`` and its outcome is in the
        journal (``restored``, ``aborted``, ``ready`` or ``recovery_failed``).
        """
        if action not in ("restore", "complete", "abort"):
            raise AgentError("invalid_recovery_action")
        operation = self.store.get("operations", identifier(operation_id))
        if operation["state"] not in ("failed", "interrupted"):
            raise AgentError("operation_not_recoverable", 409)
        record = self.store.get("plans", operation["binding"]["plan_id"])
        if not recovery.recoverable(operation, record, self.state()):
            raise AgentError("operation_superseded", 409)
        if any(
            row["id"] != operation["id"] and row["state"] in ("queued", "running", "interrupted")
            for row in self.store.operations()
        ):
            raise AgentError("recovery_or_operation_pending", 409)
        worker = getattr(self, "worker", None)
        if worker is not None and worker.is_alive():
            raise AgentError("deployment_busy", 409)
        with deployment_lock(self.store.root):
            pass  # Free now; recover takes it again in the thread.

        def run() -> None:
            try:
                self.recover(
                    operation["id"],
                    action,
                    acknowledge_new_writes=acknowledge_new_writes,
                    external_restored=external_restored,
                )
            except Exception as error:  # noqa: BLE001 - recover journals recovery_failed; the class only here
                if not isinstance(error, AgentError):
                    log_internal_error(error)

        self.worker = threading.Thread(target=run, daemon=False, name=f"recovery-{operation['id']}")
        self.worker.start()
        return {**self.public_operation(operation, include_plan=False), "recovery": action}

    def catalogue_suggestions(self, dependency: str, required: str, target: JSON, *, limit: int = 3) -> list[JSON]:
        return catalogue.catalogue_suggestions(self, dependency, required, target, limit=limit)

    def catalogue_sources(self) -> list[JSON]:
        return catalogue.catalogue_sources(self)

    def fetch_bytes(
        self, location: str, maximum: int, *, origin: tuple[str, str | None, int | None] | None = None
    ) -> bytes:
        return catalogue.fetch_bytes(self, location, maximum, origin=origin)

    def check_updates(self) -> JSON:
        return catalogue.check_updates(self)

    def start_catalogue_check(self) -> JSON:
        return catalogue.start_check(self)

    def update_status(self) -> JSON:
        return catalogue.update_status(self)

    def sources(self) -> JSON:
        return sources.listing(self)

    def set_source(
        self, payload: JSON, actor_id: str | None = None, *, token: str | None = None, remove_token: bool = False
    ) -> JSON:
        return sources.set_source(self, payload, actor_id=actor_id, token=token, remove_token=remove_token)

    def probe_source(self, source_id: str) -> JSON:
        return sources.probe_source(self, source_id)

    def remove_source(self, source_id: str, actor_id: str | None = None) -> JSON:
        return sources.remove_source(self, source_id, actor_id=actor_id)

    def operation_logs(self, run_id: str, step: str | None = None) -> JSON:
        from . import oplogs

        return oplogs.listing(self, run_id, step)

    def diagnostics(self) -> JSON:
        """The checks of this installation (#1233): codes, severities, remedies and numbers."""
        from . import diagnostics

        return diagnostics.run(self)

    def repairs(self) -> JSON:
        from . import repair

        return repair.history(self)

    def prune_listing(self) -> JSON:
        from . import repair

        return repair.prune_listing(self)

    def repair(self, kind: str, *, actor_id: str | None = None, plan_id: str | None = None) -> JSON:
        """One repair of #1234 by its kind; each is recorded with who asked."""
        from . import repair

        if kind == "cancel_preparation":
            return repair.cancel_preparation(self, plan_id, actor_id=actor_id)
        actions = {
            "prune": repair.prune,
            "restart_services": repair.restart_services,
            "repair_release": repair.repair_release,
        }
        if kind not in actions:
            raise AgentError("not_found", 404)
        # Minutes, for a rebuild: refused at once when something runs, else in self.worker; the
        # outcome is in the repairs' history (GET /repairs).
        worker = getattr(self, "worker", None)
        if worker is not None and worker.is_alive():
            raise AgentError("recovery_or_operation_pending", 409)
        repair.ensure_free(self)

        def run() -> None:
            try:
                actions[kind](self, actor_id=actor_id)
            except AgentError:
                pass  # Recorded in the history by the repair itself.
            except Exception as error:  # noqa: BLE001 - a repair never takes the daemon down
                log_internal_error(error)
                repair.record(self, kind, actor_id, "repair_failed")

        self.worker = threading.Thread(target=run, daemon=False, name=f"repair-{kind}")
        self.worker.start()
        return {"state": "started", "kind": kind}

    def restore_sources(self, actor_id: str | None = None) -> JSON:
        return sources.restore_sources(self, actor_id=actor_id)

    def publishers(self) -> JSON:
        return publishers.listing(self)

    def restore_publishers(self, actor_id: str | None = None) -> JSON:
        return publishers.restore_publishers(self, actor_id=actor_id)

    def add_publisher(self, payload: JSON, actor_id: str | None = None) -> JSON:
        return publishers.add_publisher(self, payload, actor_id=actor_id)

    def remove_publisher(self, publisher_id: str, actor_id: str | None = None) -> JSON:
        return publishers.remove_publisher(self, publisher_id, actor_id=actor_id)

    def fetch_release(
        self,
        component_id: str,
        version: str,
        source_id: str,
        *,
        accept_digest: str | None = None,
        actor_id: str | None = None,
    ) -> JSON:
        return catalogue.fetch_release(
            self, component_id, version, source_id, accept_digest=accept_digest, actor_id=actor_id
        )

    def fetch_suite(
        self,
        suite_id: str,
        version: str,
        source_id: str,
        *,
        accept_digest: str | None = None,
        actor_id: str | None = None,
    ) -> JSON:
        """Download and verify the signed package of a suite and the digests it pins (#1148)."""
        return catalogue.fetch_suite(self, suite_id, version, source_id, accept_digest=accept_digest, actor_id=actor_id)
