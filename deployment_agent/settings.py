"""The agent's operational settings the screen may change (#1238).

A closed list of keys of ``agent.json`` that the platform administrator adjusts day to day: the
automatic rollback, the backup mode, the recovery paths, the interval of the unattended update
checks and the size limit of the migration rehearsal. Everything else (publishers of the core and
of the agent, credentials, ``allow_version_jumps``, storage paths, cluster) stays in the file.

The screen's values live in ``storage_root/settings.json`` (0600), never in ``agent.json``::

    {"revision": 3, "values": {"auto_rollback": false}, "history": [{key, from, to, actor_id, at}]}

``Config.load`` lays them over the file's values, key by key, each checked first (a bad one is left
out and logged, never stopping the start). A change is checked by the same validation as the file
plus the screen's own rules, written with the revision the screen read (CAS: ``settings_conflict``)
and applied to the running configuration at once: the next operation uses it, without a restart.
``value: null`` gives the key back to the file. In a cluster, the request goes to the primary,
which runs the operations; each node keeps its own file.
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast

from .storage import AgentError, atomic_json, identifier, load_json, now

if TYPE_CHECKING:
    from .service import DeploymentService

JSON = dict[str, Any]
FILE = "settings.json"
EDITABLE = ("auto_rollback", "backup", "recovery_paths", "update_check_interval", "rehearsal_max_bytes")
HISTORY_LIMIT = 50
MAX_RECOVERY_PATHS = 16
CHECK_INTERVAL = (900, 7 * 86400)  # Seconds; 0 turns the checks off.
REHEARSAL_BYTES = (1024**2, 1024**4)
DEFAULTS: JSON = {
    "auto_rollback": True,
    "backup": {"mode": "pg_dump"},
    "recovery_paths": [],
    "update_check_interval": 21600,
    "rehearsal_max_bytes": 2 * 1024**3,
}
# Where a recovery path set on the screen may never point: the agent's own private state and code,
# the releases, and system directories. A restore writes into these paths.
_FORBIDDEN_ROOTS = (
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib64",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/sys",
    "/usr",
    "/var",
)


def _event(event: str, **values: str) -> None:
    """Names and codes only, never a value: a recovery path may say more than it should."""
    print(json.dumps({"event": event, **values}, sort_keys=True), file=sys.stderr, flush=True)


def _path(storage_root: Any) -> Path:
    return Path(storage_root) / FILE


def _read(storage_root: Any) -> JSON:
    path = _path(storage_root)
    if not path.exists():
        return {"revision": 0, "values": {}, "history": []}
    value = load_json(path)
    if (
        not isinstance(value, dict)
        or type(value.get("revision")) is not int
        or not isinstance(value.get("values"), dict)
        or not isinstance(value.get("history", []), list)
    ):
        raise AgentError("invalid_settings_file")
    return value


def _inside(path: str, root: Any) -> bool:
    if not isinstance(root, str) or not root:
        return False
    candidate, base = PurePosixPath(path), PurePosixPath(root)
    return candidate == base or base in candidate.parents


def check(values: JSON, key: str, value: Any) -> None:
    """Refuse ``value`` for ``key`` with the code that says why; ``values`` is the configuration it joins."""
    from .config import _validate_optional

    if key not in EDITABLE:
        raise AgentError("setting_not_editable", 403)
    if key == "auto_rollback" and not isinstance(value, bool):
        raise AgentError("invalid_auto_rollback")
    if key == "update_check_interval" and (
        type(value) is not int or (value != 0 and not CHECK_INTERVAL[0] <= value <= CHECK_INTERVAL[1])
    ):
        raise AgentError("invalid_update_check_interval")
    if key == "rehearsal_max_bytes" and (
        type(value) is not int or not REHEARSAL_BYTES[0] <= value <= REHEARSAL_BYTES[1]
    ):
        raise AgentError("invalid_rehearsal_max_bytes")
    if key == "recovery_paths":
        if not isinstance(value, list) or len(value) > MAX_RECOVERY_PATHS:
            raise AgentError("invalid_recovery_path")
        protected = [
            values.get(name) for name in ("storage_root", "releases_root", "project_root", "agent_root", "python")
        ] + [str(Path(str(values.get(name))).parent) for name in ("token_file", "runtime_env_file") if values.get(name)]
        for item in value:
            if not isinstance(item, str) or "\x00" in item or not item.startswith("/"):
                raise AgentError("invalid_recovery_path")
            normal = os.path.normpath(item)
            if normal != (item.rstrip("/") or "/") or ".." in PurePosixPath(item).parts:
                raise AgentError("invalid_recovery_path")
            if normal in _FORBIDDEN_ROOTS or any(
                _inside(normal, root) or _inside(str(root), normal) for root in protected if root
            ):
                raise AgentError("recovery_path_forbidden")
        if len(set(value)) != len(value):
            raise AgentError("invalid_recovery_path")
    if key == "backup":
        if not isinstance(value, dict) or set(value) - {"mode", "acknowledge_continuous_backup", "restore_point"}:
            raise AgentError("invalid_backup_config")
    merged = copy.deepcopy(values)
    merged[key] = value
    _validate_optional(merged)


def overlay(values: JSON) -> JSON:
    """The file's values with the screen's laid over them, each checked; called by ``Config.load``."""
    storage = values.get("storage_root")
    if not isinstance(storage, str):
        return values
    try:
        stored = _read(storage)["values"]
    except AgentError as error:
        _event("agent.settings_ignored", code=error.code)
        return values
    result = values
    for key, value in stored.items():
        try:
            check(result, key, value)
        except AgentError as error:
            _event("agent.settings_ignored", key=str(key)[:40], code=error.code)
            continue
        result = {**result, key: value}
    return result


def _file_values(service: DeploymentService) -> JSON:
    """``agent.json`` as written, without the screen's values: the origin of each key."""
    path = getattr(service.config, "path", None)
    if path is None:
        return {}
    try:
        value = json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _shown(key: str, value: Any) -> Any:
    if key == "backup" and isinstance(value, dict):
        return {
            name: value[name] for name in ("mode", "restore_point", "acknowledge_continuous_backup") if name in value
        }
    return value


def listing(service: DeploymentService) -> JSON:
    """Each editable key: the value in force, where it comes from (``screen``, ``file``, ``default``)."""
    stored = _read(service.config["storage_root"])
    file_values = _file_values(service)
    rows = []
    for key in EDITABLE:
        if key in stored["values"]:
            origin = "screen"
        elif key in file_values:
            origin = "file"
        else:
            origin = "default"
        rows.append({"key": key, "value": _shown(key, service.config.get(key, DEFAULTS[key])), "origin": origin})
    history = [row for row in stored.get("history", []) if isinstance(row, dict)][-HISTORY_LIMIT:]
    return {"revision": stored["revision"], "settings": rows, "history": list(reversed(history))}


def update(service: DeploymentService, key: str, value: Any, *, revision: Any, actor_id: Any) -> JSON:
    """Set ``key`` from the screen (``None`` gives it back to the file); CAS on ``revision``."""
    from .storage import deployment_lock

    if key not in EDITABLE:
        raise AgentError("setting_not_editable", 403)
    if type(revision) is not int:
        raise AgentError("invalid_settings_revision")
    actor = identifier(actor_id) if actor_id is not None else None
    storage = service.config["storage_root"]
    with deployment_lock(storage, timeout=10):
        stored = _read(storage)
        if stored["revision"] != revision:
            raise AgentError("settings_conflict", 409)
        file_values = _file_values(service)
        if value is None:
            if key not in stored["values"]:
                raise AgentError("setting_not_overridden", 409)
            new = file_values.get(key, DEFAULTS[key])
        else:
            new = value
        running = cast("dict[str, Any]", getattr(service.config, "values", service.config))
        check(dict(running), key, new)
        before = service.config.get(key, DEFAULTS[key])
        values = dict(stored["values"])
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
        entry = {"key": key, "from": _shown(key, before), "to": _shown(key, new), "actor_id": actor, "at": now()}
        history = ([row for row in stored.get("history", []) if isinstance(row, dict)] + [entry])[-HISTORY_LIMIT:]
        atomic_json(_path(storage), {"revision": revision + 1, "values": values, "history": history})
        running[key] = new  # The next operation reads it: no restart (#1238).
    _event("agent.setting_changed", key=key)
    return listing(service)
