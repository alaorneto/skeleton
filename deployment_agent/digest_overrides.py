"""Divergent catalogue digests the platform administrator accepted (#1139).

A package whose bytes do not match the digest of the signed index is refused, unless its
signature, publisher and identity check and the administrator accepted that exact digest for
that one fetch. The acceptance is never a rule of the source: it names one digest, and is kept
here only so the inventory entry of the installed component can say it (``digest_override``)
and the history can tell who accepted what, and when.
"""

from typing import TYPE_CHECKING, Any

from .storage import AgentError, atomic_json, deployment_lock, identifier, load_json, now
from .types import JSON

if TYPE_CHECKING:
    from pathlib import Path

    from .service import DeploymentService
    from .storage import Store

FILE = "digest-overrides.json"
MAX_RECORDS = 256
MAX_HISTORY = 200


def _path(root: "Path") -> "Path":
    return root / FILE


def _document(root: "Path") -> JSON:
    path = _path(root)
    if not path.exists():
        return {"records": {}, "history": []}
    document = load_json(path)
    records = document.get("records") if isinstance(document, dict) else None
    history = document.get("history") if isinstance(document, dict) else None
    return {
        "records": records if isinstance(records, dict) else {},
        "history": history if isinstance(history, list) else [],
    }


def record(
    service: "DeploymentService",
    *,
    digests: list[str],
    expected: str,
    accepted: str,
    component_id: str,
    version: str,
    source_id: str,
    publisher: str,
    actor_id: Any,
) -> JSON:
    """Keep the acceptance of ``accepted`` for the stored ``digests`` (the package, and a release's core)."""
    actor = identifier(actor_id) if actor_id is not None else None
    override = {"expected": expected, "accepted": accepted, "actor_sysid": actor, "at": now()}
    with deployment_lock(service.store.root, timeout=30):
        document = _document(service.store.root)
        records = document["records"]
        for value in digests:
            records[value] = {
                **override,
                "component_id": component_id,
                "version": version,
                "source_id": source_id,
                "publisher": publisher,
            }
        while len(records) > MAX_RECORDS:
            records.pop(next(iter(records)))
        history = [*document["history"], {**override, "component_id": component_id, "version": version}]
        atomic_json(_path(service.store.root), {"records": records, "history": history[-MAX_HISTORY:]})
    return override


def lookup(store: "Store | None", value: str) -> JSON | None:
    """``{expected, accepted, actor_sysid, at}`` for a stored digest accepted divergent, or None."""
    if store is None:
        return None
    try:
        found = _document(store.root)["records"].get(value)
    except (AgentError, OSError, ValueError):
        return None
    if not isinstance(found, dict):
        return None
    return {key: found.get(key) for key in ("expected", "accepted", "actor_sysid", "at")}
