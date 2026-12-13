"""Keep the container's configuration in step with its variables on every start (#1237).

The first start writes ``agent.json`` and the environment files from the container's variables
(``bootstrap.container_config``). Before #1237 nothing changed them afterwards: a new database
password in the infrastructure did not reach the agent. Now every start computes them again and
rewrites what came from the environment, keeping what someone changed by hand::

    /agent/private/
      agent.json             the configuration (#491)
      runtime.env ...        the environment files
      config-origin.json     the SHA-256 of each value and file the environment last wrote
      config-reconcile.json  what the last start changed or kept: names only, read by the inventory

A key or file is the environment's while its content is what the environment last wrote (or what
it writes now); anything else was edited by hand and stays. An ``agent.json`` from before #1237 has
no origin record: its keys that differ from the environment count as edited by hand, and the
environment files, which nobody writes by hand (docs/deployment.md), are the environment's.

A value the environment cannot give (a missing or malformed variable) or a result the agent's own
configuration check refuses keeps the previous files as they were, and the inventory says which
variable. The event ``agent.config_reconciled`` and the record carry names only, never a value.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .fs import atomic_write
from .storage import AgentError, now

ORIGIN_FILE = "config-origin.json"
RECORD_FILE = "config-reconcile.json"
# Keys the start never rewrites: the interpreter is the image's at the first start, and the volume's
# agent would otherwise write its own virtualenv there (#772); agent_root has its own rule.
FIXED_KEYS = ("python", "agent_root")
_NAME_LIMIT = 64


def _digest(value: Any) -> str:
    if isinstance(value, bytes):
        payload = value
    else:
        payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes() if path.is_file() and not path.is_symlink() else None
    except OSError:
        return None


def _log(event: str, **values: object) -> None:
    print(json.dumps({"event": event, **values}, sort_keys=True), file=sys.stderr, flush=True)


def _record(private: Path, **values: object) -> None:
    """What this start did, for the inventory; never raises."""
    try:
        atomic_write(private / RECORD_FILE, json.dumps({"at": now(), **values}, sort_keys=True), 0o600)
    except OSError:
        pass


def refused(private: Path, error: AgentError) -> None:
    """The environment cannot give a configuration: the previous one stays; the variable is named."""
    variable = (error.details or {}).get("variable") if isinstance(error.details, dict) else None
    variable = variable if isinstance(variable, str) and variable.isidentifier() else None
    _log("agent.config_reconcile_failed", error=error.code, variable=variable)
    _record(private, changed=[], kept=[], error=error.code, variable=variable)


def reconcile(config_path: Path, values: dict[str, Any], files: dict[str, str]) -> dict[str, list[str]]:
    """Rewrite what came from the environment; ``{"changed", "kept"}`` (names). Never raises.

    The result is checked with the agent's own configuration loader before it stays: refused, the
    previous files are put back.
    """
    private = config_path.parent
    current = _read(config_path)
    if not isinstance(current, dict):
        return {"changed": [], "kept": []}  # Config.load says what is wrong with it.
    origin = _read(private / ORIGIN_FILE)
    legacy = not isinstance(origin, dict)
    last_keys = origin.get("keys") if not legacy and isinstance(origin.get("keys"), dict) else {}
    last_files = origin.get("files") if not legacy and isinstance(origin.get("files"), dict) else {}
    merged = dict(current)
    record: dict[str, dict[str, str]] = {"keys": {}, "files": {}}
    changed: list[str] = []
    kept: list[str] = []
    for key, value in sorted(values.items()):
        if key in FIXED_KEYS:
            continue
        wanted = _digest(value)
        if key not in current:
            merged[key] = value
            changed.append(key)
            record["keys"][key] = wanted
            continue
        have = _digest(current[key])
        if have == wanted:
            record["keys"][key] = wanted
        elif not legacy and have == last_keys.get(key):
            merged[key] = value
            changed.append(key)
            record["keys"][key] = wanted
        else:
            kept.append(key)  # Edited by hand (or before #1237): it stays.
    for key, last in sorted(last_keys.items()):
        # The environment no longer gives a key it wrote and nobody changed: it goes.
        if key not in values and key in current and key not in FIXED_KEYS and _digest(current[key]) == last:
            del merged[key]
            changed.append(key)
    writes: dict[Path, bytes] = {}
    for name, content in sorted(files.items()):
        payload = content.encode("utf-8")
        wanted = _digest(payload)
        have_bytes = _bytes(private / name)
        have_file = _digest(have_bytes) if have_bytes is not None else None
        if have_file == wanted:
            record["files"][name] = wanted
        elif have_file is None or legacy or have_file == last_files.get(name):
            writes[private / name] = payload
            changed.append(name)
            record["files"][name] = wanted
        else:
            kept.append(name)
    if changed:
        previous = {path: _bytes(path) for path in [*writes, config_path]}
        try:
            for path, payload in writes.items():
                atomic_write(path, payload, 0o600)
            if merged != current:
                atomic_write(config_path, json.dumps(merged, indent=2, sort_keys=True), 0o600)
            from .config import Config

            Config.load(config_path)
        except (AgentError, OSError) as error:
            for path, saved in previous.items():
                try:
                    if saved is None:
                        path.unlink(missing_ok=True)
                    else:
                        atomic_write(path, saved, 0o600)
                except OSError:
                    pass
            code = getattr(error, "code", None) or "config_write_failed"
            _log("agent.config_reconcile_failed", error=code, changed=changed[:_NAME_LIMIT])
            _record(
                private, changed=[], kept=kept[:_NAME_LIMIT], error=code, variable=None, refused=changed[:_NAME_LIMIT]
            )
            return {"changed": [], "kept": kept}
    try:
        atomic_write(private / ORIGIN_FILE, json.dumps(record, indent=2, sort_keys=True), 0o600)
    except OSError:
        pass
    if changed or kept:
        _log("agent.config_reconciled", changed=changed[:_NAME_LIMIT], kept=kept[:_NAME_LIMIT])
    _record(private, changed=changed[:_NAME_LIMIT], kept=kept[:_NAME_LIMIT], error=None, variable=None)
    return {"changed": changed, "kept": kept}


def written(config_path: Path, values: dict[str, Any], files: dict[str, str]) -> None:
    """The first start wrote everything from the environment: remember it as the environment's."""
    record = {
        "keys": {key: _digest(value) for key, value in values.items() if key not in FIXED_KEYS},
        "files": {name: _digest(content.encode("utf-8")) for name, content in files.items()},
    }
    try:
        atomic_write(config_path.parent / ORIGIN_FILE, json.dumps(record, indent=2, sort_keys=True), 0o600)
    except OSError:
        pass


def last_reconcile(config: Any) -> dict[str, Any] | None:
    """What the last start did (#1237), names only, for the inventory; None without a record."""
    runtime = config.get("runtime_env_file") if hasattr(config, "get") else None
    if not runtime:
        return None
    value = _read(Path(runtime).parent / RECORD_FILE)
    if not isinstance(value, dict):
        return None

    def names(items: Any) -> list[str]:
        return [
            item
            for item in (items if isinstance(items, list) else [])[:_NAME_LIMIT]
            if isinstance(item, str) and 0 < len(item) <= 64 and all(ch.isalnum() or ch in "._-" for ch in item)
        ]

    error = value.get("error")
    variable = value.get("variable")
    return {
        "at": value.get("at") if isinstance(value.get("at"), str) else None,
        "changed": names(value.get("changed")),
        "kept": names(value.get("kept")),
        "refused": names(value.get("refused")),
        "error": error if isinstance(error, str) and error.replace("_", "").isalnum() and len(error) <= 100 else None,
        "variable": variable if isinstance(variable, str) and variable.isidentifier() and len(variable) <= 64 else None,
    }
