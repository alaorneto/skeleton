"""What can be done about updates now (#1242): the agent decides, the screen only draws.

``GET /updates/advice`` answers in a closed, versioned shape:

- ``format``: ``FORMAT``; a screen that does not know it treats the advice as unavailable.
- ``state``: ``needs_recovery`` (an operation to recover or the maintenance gate closed), ``busy``
  (an operation or a preparation runs), ``agent_first`` (a newer agent of the verified sources
  is installed before any plan, #1241) or ``idle``.
- ``agent``: the running agent (``version``, ``protocol``, ``self_update``).
- ``agent_first``: the agent to install before preparing, or None: ``{version, source_id,
  package: agent|release, security}``. Only an agent of the major this one runs: a new major
  still waits for a core release that needs its protocol (#1153).
- ``paths``: the update paths of the catalogue, as ``/updates/status`` has them (targets, steps,
  required and optional apps, skipped versions and blocks), from verified indexes only.
- ``blocks``: what stops a path or a source, as codes.
- ``actions``: what the operator may do now, each with what it needs (``ACTIONS``).

The answer is kept a short while and computed again when the catalogue, the installation or the
journal change, so a page can ask for it inside its time budget.
"""

from __future__ import annotations

import copy
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version

from .storage import AgentError

if TYPE_CHECKING:
    from .service import DeploymentService

JSON = dict[str, Any]

FORMAT = 1
STATES = ("idle", "busy", "needs_recovery", "agent_first")
ACTIONS = ("prepare", "update_agent", "recover", "upload_package", "check_sources")
# What an action needs beyond the operator's capability: a closed vocabulary.
REQUIREMENTS = ("recent_authentication", "self_update", "image_update", "rescue_console")
CACHE_S = 30.0
CORE = "django-skeleton"
_CACHE = "_advice_cache"


def advice(service: DeploymentService) -> JSON:
    """The advice, from the cache while nothing it depends on changed."""
    holder = service.__dict__.setdefault(_CACHE, {"lock": threading.Lock(), "key": None, "at": 0.0, "value": None})
    key = _key(service)
    with holder["lock"]:
        if holder["value"] is not None and holder["key"] == key and time.monotonic() - holder["at"] < CACHE_S:
            return copy.deepcopy(holder["value"])
    value = compute(service)
    with holder["lock"]:
        holder.update(key=key, at=time.monotonic(), value=value)
    return copy.deepcopy(value)


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def _key(service: DeploymentService) -> tuple[Any, ...]:
    """What the advice depends on: the catalogue, the installation, the journal and the gate."""
    root = service.store.root
    states = tuple(sorted(service.store.operation_states().items()))
    preparing = tuple(
        sorted(plan_id for plan_id, record, _ in service.store.plans() if record.get("state") == "preparing")
    )
    return (
        _mtime(root / "catalogue-status.json"),
        _mtime(root / "catalogue"),
        _mtime(root / "active.json"),
        states,
        preparing,
        Path(service.config["maintenance_marker"]).exists(),
    )


def _version(value: Any) -> Version | None:
    try:
        return Version(value) if isinstance(value, str) else None
    except InvalidVersion:
        return None


def _pending(service: DeploymentService) -> tuple[str, str | None]:
    """``(state, operation_id)``: what is in flight or left to recover, before anything else."""
    states = service.store.operation_states()
    marker = Path(service.config["maintenance_marker"]).exists()
    stuck = sorted(op for op, state in states.items() if state == "interrupted")
    if stuck:
        return "needs_recovery", stuck[-1]
    if any(state in ("queued", "running") for state in states.values()):
        return "busy", None
    if any(record.get("state") == "preparing" for _, record, _ in service.store.plans()):
        return "busy", None
    worker = getattr(service, "worker", None)
    if worker is not None and worker.is_alive():
        return "busy", None
    if marker:
        # The gate is closed: the last failed operation if there is one, else the console alone.
        failed = [row for row in service.store.operations(limit=50) if row.get("state") == "failed"]
        return "needs_recovery", (failed[0].get("id") if failed else None)
    return "idle", None


def agent_first(status: JSON, agent: JSON) -> JSON | None:
    """The newer agent to install before any plan (#1241), or None.

    An agent of the major this one runs, from the verified agent indexes; for a transition agent
    (major 0, #1209) without one, the newest available core release, whose package carries the
    agent built with it, the only one sure to accept that release's packages.
    """
    current = _version(agent.get("version"))
    if current is None:
        return None  # A source checkout: nothing to compare with.
    for row in status.get("agents") or ():
        if isinstance(row, dict) and row.get("patch") is True:
            candidate = _version(row.get("version"))
            if candidate is not None and candidate > current and isinstance(row.get("source_id"), str):
                return {
                    "version": row["version"],
                    "source_id": row["source_id"],
                    "package": "agent",
                    "security": row.get("security") is True,
                }
    if current.major != 0:
        return None
    best: tuple[Version, JSON] | None = None
    for row in status.get("releases") or ():
        if not isinstance(row, dict) or row.get("component_id") != CORE or row.get("state") != "available":
            continue
        candidate = _version(row.get("version"))
        if candidate is None or candidate <= current or not isinstance(row.get("source_id"), str):
            continue
        if best is None or candidate > best[0]:
            best = (
                candidate,
                {"version": row["version"], "source_id": row["source_id"], "package": "release", "security": False},
            )
    return best[1] if best is not None else None


def _blocks(status: JSON) -> list[JSON]:
    blocks: list[JSON] = []
    for path in status.get("paths") or ():
        if isinstance(path, dict) and isinstance(path.get("blocked"), str):
            blocks.append({"component_id": path.get("component_id"), "code": path["blocked"]})
    for source in status.get("sources") or ():
        if isinstance(source, dict) and isinstance(source.get("error_code"), str):
            blocks.append({"source_id": source.get("id"), "code": source["error_code"]})
    return blocks[:64]


def _actions(state: str, operation_id: str | None, first: JSON | None, agent: JSON, status: JSON) -> list[JSON]:
    if state == "needs_recovery":
        needs = ["recent_authentication"] + (["rescue_console"] if operation_id is None else [])
        return [{"action": "recover", "operation_id": operation_id, "requires": needs}]
    if state == "busy":
        return []
    actions: list[JSON] = []
    if first is not None:
        actions.append(
            {
                "action": "update_agent",
                "version": first["version"],
                "requires": ["recent_authentication", "self_update" if agent["self_update"] else "image_update"],
            }
        )
    if any(isinstance(path, dict) and path.get("steps") for path in status.get("paths") or ()):
        actions.append({"action": "prepare", "requires": ["recent_authentication"]})
    actions.append({"action": "check_sources", "requires": []})
    actions.append({"action": "upload_package", "requires": ["recent_authentication"]})
    return actions


def compute(service: DeploymentService) -> JSON:
    """The advice, computed now; a catalogue that cannot be read becomes a block, never a failure."""
    from . import catalogue, recipe, selfupdate

    agent = {
        "version": selfupdate.agent_version(),
        "protocol": recipe.AGENT_PROTOCOL,
        "self_update": bool(service.config.get("agent_root")),
    }
    state, operation_id = _pending(service)
    try:
        status = catalogue.update_status(service)
    except AgentError as error:
        status = {"paths": [], "releases": [], "agents": [], "sources": [{"id": None, "error_code": error.code}]}
    first = agent_first(status, agent) if state == "idle" else None
    if state == "idle" and first is not None and agent["self_update"]:
        state = "agent_first"
    return {
        "format": FORMAT,
        "state": state,
        "operation_id": operation_id,
        "agent": agent,
        "agent_first": first,
        "paths": status.get("paths") or [],
        "blocks": _blocks(status),
        "actions": _actions(state, operation_id, first, agent, status),
    }
