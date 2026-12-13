"""Trusted app publishers registered from the platform page (#1042).

The operator's file (``approved_publishers``) stays the anchor of trust for everything that runs
with the owner credential: the core, the release packages and the agent itself. On top of it, the
platform administrator may register **app** publishers: an id and an Ed25519 public key in PEM,
kept by the agent in ``publishers.json`` in its private storage (0600, written atomically under the
deployment lock, with a bounded history of who changed it and when). Never in the web database.

- A registered publisher signs only ``kind: app`` packages and catalogue entries; a core or release
  package it signs is refused with ``publisher_not_allowed_for_kind`` (upload, source and preview).
- ``"platform_publishers": false`` in the agent file turns the registration off: the page shows the
  list read-only, the agent refuses with ``platform_publishers_disabled`` and ignores the file.
- An id of the agent file can never be registered, replaced or removed here.
- In a cluster, the primary mirrors the public keys on the bus (``skeleton_deploy.publisher``); a
  follower (which does not share ``storage_root``) copies them to its own ``publishers.json``.
  Public keys are not secrets, and each node still applies its own ``platform_publishers``.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .storage import (
    AgentError,
    atomic_json,
    deployment_lock,
    identifier,
    log_internal_error,
    now,
    valid_copy,
    write_with_valid_copy,
)
from .types import JSON

if TYPE_CHECKING:
    from .config import Config
    from .service import DeploymentService

# The alphabet of a package's publisher id (``STABLE_ID`` of the packages), at most 64 characters.
PUBLISHER_ID = re.compile(r"[a-z][a-z0-9._-]{1,63}\Z")
FINGERPRINT = re.compile(r"[0-9a-f]{64}\Z")
MAX_MANAGED_PUBLISHERS = 16
MAX_HISTORY = 100
MAX_PEM_BYTES = 4096
MAX_FILE_BYTES = 1024 * 1024
RECORD_FIELDS = ("id", "public_key_pem", "fingerprint", "added_by", "added_at")
FILE_NAME = "publishers.json"


def enabled(config: "Config | Mapping[str, Any]") -> bool:
    """Whether the operator lets the platform register app publishers (default true)."""
    return config.get("platform_publishers", True) is not False


def _config_publishers(config: "Config | Mapping[str, Any]") -> dict[str, Any]:
    value = config.get("approved_publishers") or {}
    return value if isinstance(value, dict) else {}


def parse_public_key(text: Any) -> tuple[str, str]:
    """``(normalized PEM, SHA-256 fingerprint of the DER public key)`` of an Ed25519 public key.

    The fingerprint is the one ``openssl pkey -pubin -in key.pem -outform DER | sha256sum`` prints.
    A private key is refused by name and never parsed.
    """
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not isinstance(text, str) or not text.strip() or len(text.encode("utf-8")) > MAX_PEM_BYTES:
        raise AgentError("invalid_publisher_key")
    if "PRIVATE KEY" in text.upper():
        raise AgentError("publisher_key_private")
    try:
        key = serialization.load_pem_public_key(text.strip().encode("ascii"))
    except (ValueError, TypeError, UnicodeError, UnsupportedAlgorithm):
        raise AgentError("invalid_publisher_key") from None
    if not isinstance(key, Ed25519PublicKey):
        raise AgentError("publisher_key_not_ed25519")
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    pem = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return pem.decode("ascii"), hashlib.sha256(der).hexdigest()


def _config_fingerprint(value: Any) -> str | None:
    """The fingerprint of a key of the agent file (a PEM path, PEM text or ``{public_key}``), if readable."""
    if isinstance(value, dict):
        value = value.get("public_key")
    try:
        if isinstance(value, str) and "-----BEGIN" not in value:
            path = Path(value)
            if not path.is_absolute() or path.stat().st_size > MAX_PEM_BYTES:
                return None
            value = path.read_text(encoding="ascii")
        return parse_public_key(value)[1]
    except (AgentError, OSError, UnicodeError):
        return None


def _path(root: Any) -> Path:
    return Path(root) / FILE_NAME


def _record(config: "Config | Mapping[str, Any]", value: Any) -> JSON:
    """One stored publisher, checked again; anything wrong fails closed."""
    if not isinstance(value, dict) or set(value) != set(RECORD_FIELDS):
        raise AgentError("invalid_managed_publishers", 409)
    if not isinstance(value["id"], str) or not PUBLISHER_ID.fullmatch(value["id"]):
        raise AgentError("invalid_managed_publishers", 409)
    if value["id"] in _config_publishers(config):
        raise AgentError("invalid_managed_publishers", 409)  # Callers leave shadowed ids out first.
    try:
        pem, fingerprint = parse_public_key(value["public_key_pem"])
    except AgentError:
        raise AgentError("invalid_managed_publishers", 409) from None
    if value["fingerprint"] != fingerprint:
        raise AgentError("invalid_managed_publishers", 409)
    if value["added_by"] is not None and not isinstance(value["added_by"], str):
        raise AgentError("invalid_managed_publishers", 409)
    if not isinstance(value["added_at"], str):
        raise AgentError("invalid_managed_publishers", 409)
    return {**value, "public_key_pem": pem}


def _document(root: Any) -> JSON:
    return _read_document(_path(root))


def _read_document(path: Path) -> JSON:
    if not path.exists():
        return {"version": 1, "publishers": [], "history": []}
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError
        document = json.loads(path.read_bytes())
    except (OSError, ValueError):
        raise AgentError("invalid_managed_publishers", 409) from None
    if (
        not isinstance(document, dict)
        or set(document) != {"version", "publishers", "history"}
        or document["version"] != 1
        or not isinstance(document["publishers"], list)
        or not isinstance(document["history"], list)
        or len(document["publishers"]) > MAX_MANAGED_PUBLISHERS
    ):
        raise AgentError("invalid_managed_publishers", 409)
    return document


def managed_publishers(root: Any, config: "Config | Mapping[str, Any]") -> list[JSON]:
    """The registered publishers, each validated again; any problem raises ``invalid_managed_publishers``.

    One whose id the operator has since put in the agent file is shadowed by it, never an error.
    """
    return _checked(config, _document(root))


def _checked(config: "Config | Mapping[str, Any]", document: JSON) -> list[JSON]:
    configured = _config_publishers(config)
    records = [
        _record(config, value)
        for value in document["publishers"]
        if not (isinstance(value, dict) and value.get("id") in configured)
    ]
    if len({record["id"] for record in records}) != len(records):
        raise AgentError("invalid_managed_publishers", 409)
    return records


def trust_store(root: Any, config: "Config | Mapping[str, Any]") -> dict[str, Any]:
    """The publishers whose signatures this node accepts: the agent file's, then the registered ones.

    A registered publisher's key is the PEM text itself. With ``platform_publishers: false`` or an
    unreadable ``publishers.json``, only the agent file's (the registered ones fail closed).
    """
    trusted = dict(_config_publishers(config))
    if not enabled(config):
        return trusted
    try:
        records = managed_publishers(root, config)
    except AgentError:
        return trusted
    for record in records:
        trusted.setdefault(record["id"], record["public_key_pem"])
    return trusted


def service_trust(service: "DeploymentService") -> dict[str, Any]:
    return trust_store(service.store.root, service.config)


# What a publisher registered on the page may sign (#1042): apps, and suites of apps (#1148).
APP_KINDS = ("app", "suite")


def require_kind(config: "Config | Mapping[str, Any]", manifest: Mapping[str, Any]) -> None:
    """Only a publisher of the agent file signs what is not an app or a suite of apps (core, release)."""
    if manifest.get("kind") not in APP_KINDS and manifest.get("publisher") not in _config_publishers(config):
        raise AgentError("publisher_not_allowed_for_kind", 409)


def entry_allowed(config: "Config | Mapping[str, Any]", entry: Mapping[str, Any]) -> bool:
    """A catalogue entry this node may offer: an app or a suite, or anything of a publisher of the agent file."""
    return entry.get("kind") in APP_KINDS or entry.get("publisher") in _config_publishers(config)


# ---------------------------------------------------------------------------- the page


def _sources_by_publisher(service: "DeploymentService") -> dict[str, list[str]]:
    """Which sources (of the agent file and of the page) name each publisher; never fails."""
    from . import sources

    used: dict[str, list[str]] = {}
    rows = [source for source in sources.config_sources(service) if isinstance(source, dict)]
    try:
        rows += [source for source in sources.raw_sources(service) if isinstance(source, dict)]
    except AgentError:
        pass
    for source in rows:
        publisher, source_id = source.get("publisher"), source.get("id")
        if isinstance(publisher, str) and isinstance(source_id, str):
            used.setdefault(publisher, []).append(source_id)
    return used


def listing(service: "DeploymentService") -> JSON:
    """Publishers for the page: ids, origins, fingerprints and history; never a path of the agent file."""
    used = _sources_by_publisher(service)
    rows = [
        {
            "id": publisher,
            "origin": "config",
            "fingerprint": _config_fingerprint(value),
            "added_by": None,
            "added_at": None,
            "sources": used.get(publisher, []),
        }
        for publisher, value in sorted(_config_publishers(service.config).items())
    ]
    error, history = None, []
    try:
        document = _document(service.store.root)
        history = [entry for entry in document["history"] if isinstance(entry, dict)]
        records = managed_publishers(service.store.root, service.config)
    except AgentError as exc:
        error, records = exc.code, []
    for record in records:
        rows.append(
            {
                "id": record["id"],
                "origin": "managed",
                "fingerprint": record["fingerprint"],
                "added_by": record["added_by"],
                "added_at": record["added_at"],
                "sources": used.get(record["id"], []),
            }
        )
    return {
        "publishers": rows,
        "history": list(reversed(history))[:MAX_HISTORY],
        "enabled": enabled(service.config),
        "limit": MAX_MANAGED_PUBLISHERS,
        "error": error,
    }


def _write(service: "DeploymentService", records: list[JSON], history: list[JSON], entry: JSON) -> None:
    history = [*history, entry][-MAX_HISTORY:]
    write_with_valid_copy(_path(service.store.root), {"version": 1, "publishers": records, "history": history})
    coordinator = getattr(service, "coordinator", None)
    if coordinator is not None and coordinator.is_primary:
        coordinator.set_publishers(mirror(records))  # For the followers' verification (#1042).


def _actor(actor_id: Any) -> str | None:
    return identifier(actor_id) if actor_id is not None else None


def add_publisher(service: "DeploymentService", payload: Any, *, actor_id: Any) -> JSON:
    """Register an app publisher; ``fingerprint`` is the one the administrator confirmed on the page."""
    actor = _actor(actor_id)
    if not isinstance(payload, dict) or set(payload) != {"id", "public_key", "fingerprint"}:
        raise AgentError("invalid_publisher")
    if not enabled(service.config):
        raise AgentError("platform_publishers_disabled", 409)
    publisher_id = payload["id"]
    if not isinstance(publisher_id, str) or not PUBLISHER_ID.fullmatch(publisher_id):
        raise AgentError("invalid_publisher")
    if publisher_id in _config_publishers(service.config):
        raise AgentError("publisher_id_reserved", 409)
    pem, fingerprint = parse_public_key(payload["public_key"])
    if not isinstance(payload["fingerprint"], str) or payload["fingerprint"].lower() != fingerprint:
        raise AgentError("publisher_fingerprint_mismatch", 409)
    with deployment_lock(service.store.root):
        document = _document(service.store.root)
        records = managed_publishers(service.store.root, service.config)
        if any(record["id"] == publisher_id for record in records):
            raise AgentError("publisher_exists", 409)  # A new key is a removal and a new registration.
        if len(records) >= MAX_MANAGED_PUBLISHERS:
            raise AgentError("too_many_publishers", 409)
        record = {
            "id": publisher_id,
            "public_key_pem": pem,
            "fingerprint": fingerprint,
            "added_by": actor,
            "added_at": now(),
        }
        entry = {"at": record["added_at"], "actor_id": actor, "action": "add", "id": publisher_id}
        _write(service, [*records, record], document["history"], {**entry, "fingerprint": fingerprint})
    return listing(service)


def remove_publisher(service: "DeploymentService", publisher_id: Any, *, actor_id: Any) -> JSON:
    """Withdraw a registered publisher: its sources become unavailable, installed apps keep running."""
    actor = _actor(actor_id)
    if not isinstance(publisher_id, str) or not PUBLISHER_ID.fullmatch(publisher_id):
        raise AgentError("invalid_publisher")
    if publisher_id in _config_publishers(service.config):
        raise AgentError("publisher_id_reserved", 409)
    if not enabled(service.config):
        raise AgentError("platform_publishers_disabled", 409)
    with deployment_lock(service.store.root):
        document = _document(service.store.root)
        records = managed_publishers(service.store.root, service.config)
        removed = [record for record in records if record["id"] == publisher_id]
        if not removed:
            raise AgentError("publisher_not_found", 404)
        entry = {
            "at": now(),
            "actor_id": actor,
            "action": "remove",
            "id": publisher_id,
            "fingerprint": removed[0]["fingerprint"],
        }
        _write(service, [record for record in records if record["id"] != publisher_id], document["history"], entry)
    return listing(service)


def restore_publishers(service: "DeploymentService", *, actor_id: Any) -> JSON:
    """Bring back the last valid ``publishers.json`` this agent wrote (#1235); only while it does not validate.

    The copy is one the agent itself validated and wrote: never a key typed elsewhere. The invalid
    file goes to ``quarantine/``. Without a valid copy the list starts empty: the agent file's
    publishers keep working and the app publishers are registered again on the page.
    """
    actor = _actor(actor_id)
    if not enabled(service.config):
        raise AgentError("platform_publishers_disabled", 409)
    with deployment_lock(service.store.root):
        try:
            managed_publishers(service.store.root, service.config)
        except AgentError:
            pass
        else:
            raise AgentError("managed_publishers_valid", 409)
        copy = valid_copy(_path(service.store.root))
        try:
            document = _read_document(copy)
            records = _checked(service.config, document)
            action = "restore" if copy.exists() else "reset"
        except AgentError:
            document, records, action = {"version": 1, "publishers": [], "history": []}, [], "reset"
        path = _path(service.store.root)
        if path.exists():
            service.store.quarantine(path, "invalid_managed_publishers")
        entry = {"at": now(), "actor_id": actor, "action": action, "count": len(records)}
        _write(service, records, document["history"], entry)
    return listing(service)


# ---------------------------------------------------------------------------- the cluster


def mirror(records: list[JSON]) -> list[JSON]:
    """The registered publishers as the bus keeps them: ids, public keys and fingerprints only."""
    return [
        {"id": record["id"], "public_key_pem": record["public_key_pem"], "fingerprint": record["fingerprint"]}
        for record in records
    ]


def publish_mirror(service: Any) -> None:
    """The primary, when it takes the lock, mirrors the registered publishers again; never raises.

    With ``platform_publishers: false`` here, or an unreadable file, it mirrors none: the followers
    then accept only the publishers of their own files.
    """
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or not coordinator.is_primary:
        return
    try:
        records = managed_publishers(service.store.root, service.config) if enabled(service.config) else []
    except AgentError:
        records = []
    try:
        coordinator.set_publishers(mirror(records))
    except Exception as error:  # noqa: BLE001 - the next write or acquisition tries again
        if not isinstance(error, AgentError):
            log_internal_error(error)


def sync_mirror(service: Any) -> None:
    """A follower copies the primary's publishers from the bus to its own ``publishers.json``.

    Only a ``follower`` node: the candidates share ``storage_root`` with the primary, which writes the
    file. A row that does not validate here (bad key, an id of this node's file) is left out; a bus
    that cannot be read keeps the previous copy. Never raises.
    """
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or getattr(getattr(coordinator, "settings", None), "role", None) != "follower":
        return
    try:
        rows = coordinator.publishers()
    except Exception as error:  # noqa: BLE001 - a bus outage keeps the previous copy
        if not isinstance(error, AgentError):
            log_internal_error(error)
        return
    records = []
    for row in rows[:MAX_MANAGED_PUBLISHERS]:
        try:
            record = _record(
                service.config,
                {**row, "added_by": None, "added_at": ""},
            )
        except AgentError:
            continue
        records.append({key: record[key] for key in RECORD_FIELDS})
    path = _path(service.store.root)
    try:
        current = _document(service.store.root)["publishers"]
    except AgentError:
        current = None
    if current == records:
        return
    atomic_json(path, {"version": 1, "publishers": records, "history": []}, 0o600)
