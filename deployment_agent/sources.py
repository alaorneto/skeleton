"""Release sources registered from the platform page (#499).

The page chooses only *where to look*: a GitHub ``owner/name`` on the API host fixed in the agent
file, and one of the approved publishers: the agent file's (``approved_publishers``) or an app
publisher registered on the page (#1042, ``publishers.py``). Keys, URLs and paths are never
registered here. The list lives in ``sources.json`` in the agent's private storage, written
atomically under the deployment lock, with a bounded history of who changed it and when.

A source whose publisher is no longer approved (withdrawn on the page, or removed from the agent
file) stays listed, marked ``publisher_not_approved``, and is never read: the other sources keep
working.

A private source may carry its own read token (#1043, ``source_tokens.py``): typed once on the
page, kept by the agent in ``source-tokens/<id>`` and never returned; ``sources.json`` keeps only
when it changed and by whom (``tokens``). Without one, ``github.token_file`` applies.

Every write also keeps ``sources.valid.json`` (#1235): when ``sources.json`` stops validating, the
page offers to bring that copy back (``restore``); the unreadable file goes to ``quarantine/``.
"""

import json
import re
from typing import TYPE_CHECKING, Any

from . import source_tokens
from .github import REPOSITORY
from .storage import AgentError, deployment_lock, identifier, load_json, now, valid_copy, write_with_valid_copy
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

SOURCE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
CHANNEL = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
MAX_MANAGED_SOURCES = 16
MAX_HISTORY = 100
FIELDS = ("id", "github", "publisher", "channels", "private")
MAX_FILE_BYTES = 1024 * 1024


def _path(service: "DeploymentService") -> Any:
    return service.store.root / "sources.json"


def config_sources(service: "DeploymentService") -> list[JSON]:
    sources = service.config.get("catalogue_sources", [])
    return sources if isinstance(sources, list) else []


_config_sources = config_sources  # The spelling before #1042.


def _config_ids(service: "DeploymentService") -> set[str]:
    return {str(source.get("id")) for source in _config_sources(service) if isinstance(source, dict)}


def approved_publishers(service: "DeploymentService") -> set[str]:
    """The publisher ids a source may name: the agent file's and the registered app publishers."""
    from .publishers import service_trust

    return set(service_trust(service))


def _default_token(service: "DeploymentService") -> bool:
    return bool((service.config.get("github") or {}).get("token_file"))


def _validated(
    service: "DeploymentService", payload: Any, *, error: str | None = None, own_token: bool = False
) -> JSON:
    """One registered source, in the order of the rules; ``error`` replaces every code (file reads).

    A file read (``error`` given) does not check the publisher nor the token: they are checked where
    the source is used, so a withdrawn publisher (#1042) or a missing token (#1043) makes only that
    source unavailable. ``own_token``: the source has, or is getting, a token of its own.
    """

    def fail(code: str, status: int = 400) -> AgentError:
        return AgentError(error or code, 409 if error else status)

    if not isinstance(payload, dict) or set(payload) - set(FIELDS) or not {"id", "github", "publisher"} <= set(payload):
        raise fail("invalid_source")
    if not isinstance(payload["id"], str) or not SOURCE_ID.fullmatch(payload["id"]):
        raise fail("invalid_source")
    if payload["id"] in _config_ids(service):
        raise fail("source_id_reserved", 409)
    if not isinstance(payload["github"], str) or not REPOSITORY.fullmatch(payload["github"]):
        raise fail("invalid_source")
    if not isinstance(payload["publisher"], str):
        raise fail("invalid_source")
    if error is None and payload["publisher"] not in approved_publishers(service):
        raise fail("publisher_not_approved", 409)
    channels = payload.get("channels", ["stable"])
    if (
        not isinstance(channels, list)
        or not 1 <= len(channels) <= 4
        or len(set(channels)) != len(channels)
        or not all(isinstance(channel, str) and CHANNEL.fullmatch(channel) for channel in channels)
    ):
        raise fail("invalid_source")
    private = payload.get("private", False)
    if not isinstance(private, bool):
        raise fail("invalid_source")
    if error is None and private and not (own_token or _default_token(service)):
        raise fail("github_token_missing", 409)
    return {
        "id": payload["id"],
        "github": payload["github"],
        "publisher": payload["publisher"],
        "channels": list(channels),
        "private": private,
    }


def _document(service: "DeploymentService") -> JSON:
    return _read_document(_path(service))


def _read_document(path: Any) -> JSON:
    if not path.exists():
        return {"version": 1, "sources": [], "history": []}
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError
        document = json.loads(path.read_bytes())
    except (OSError, ValueError):
        raise AgentError("invalid_managed_sources", 409) from None
    if (
        not isinstance(document, dict)
        or not {"version", "sources", "history"} <= set(document) <= {"version", "sources", "history", "tokens"}
        or not isinstance(document.get("tokens", {}), dict)
        or document["version"] != 1
        or not isinstance(document["sources"], list)
        or not isinstance(document["history"], list)
        or len(document["sources"]) > MAX_MANAGED_SOURCES
    ):
        raise AgentError("invalid_managed_sources", 409)
    return document


def raw_sources(service: "DeploymentService") -> list[Any]:
    """The rows of ``sources.json`` as stored, unchecked (only for counting who uses a publisher)."""
    return list(_document(service)["sources"])


def managed_sources(service: "DeploymentService") -> list[JSON]:
    """The registered sources, each validated again; any problem fails closed."""
    return _checked(service, _document(service))


def _checked(service: "DeploymentService", document: JSON) -> list[JSON]:
    sources = [_validated(service, source, error="invalid_managed_sources") for source in document["sources"]]
    if len({source["id"] for source in sources}) != len(sources):
        raise AgentError("invalid_managed_sources", 409)
    return sources


def _last_checks(service: "DeploymentService") -> dict[str, JSON]:
    """How each source answered the last check (``catalogue-status.json``), by id; never fails."""
    path = service.store.root / "catalogue-status.json"
    try:
        status = load_json(path) if path.exists() else {}
    except AgentError:
        return {}
    checked_at = status.get("checked_at") if isinstance(status, dict) else None
    result = {}
    for entry in status.get("sources", []) if isinstance(status, dict) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            result[entry["id"]] = {
                "state": entry.get("state"),
                "error_code": entry.get("error_code"),
                "checked_at": checked_at,
            }
    return result


def _token_state(service: "DeploymentService", source: JSON, metadata: Any) -> JSON | None:
    """Whether a private source has a token, which one applies and when it changed; never the value."""
    if not source.get("private"):
        return None
    own = source.get("origin") == "managed" and source_tokens.has_token(service.store.root, source["id"])
    changed = metadata if own and isinstance(metadata, dict) else {}
    return {
        "own": own,
        "uses": "source" if own else "default" if _default_token(service) else None,
        "changed_at": changed.get("changed_at"),
        "changed_by": changed.get("changed_by"),
    }


def listing(service: "DeploymentService") -> JSON:
    """Sources for the page: identities only, never keys, tokens, paths or URLs."""
    rows = []
    checks = _last_checks(service)
    for source in _config_sources(service):
        kind = "github" if source.get("github") else "url" if source.get("url") else "path"
        rows.append(
            {
                "id": source.get("id"),
                "type": kind,
                "github": source.get("github") if kind == "github" else None,
                "publisher": source.get("publisher") if kind == "github" else None,
                "channels": list(source.get("channels", ["stable"])),
                "private": bool(source.get("private")) if kind == "github" else False,
                "origin": "config",
                "problem": None,
            }
        )
        rows[-1]["token"] = _token_state(service, rows[-1], None)
        rows[-1]["last_check"] = checks.get(str(source.get("id")))
    approved = approved_publishers(service)
    error = None
    try:
        tokens = _document(service).get("tokens", {})
        managed = managed_sources(service)
    except AgentError as exc:
        # The page still opens (#1235): the agent file's sources, the error and "restaurar".
        error, tokens, managed = exc.code, {}, []
    for source in managed:
        row = {**source, "type": "github", "origin": "managed"}
        token = _token_state(service, row, tokens.get(source["id"]))
        problem = None if source["publisher"] in approved else "publisher_not_approved"
        if problem is None and token is not None and token["uses"] is None:
            problem = "github_token_missing"
        rows.append({**row, "problem": problem, "token": token, "last_check": checks.get(source["id"])})
    return {
        "sources": rows,
        "publishers": sorted(approved),
        # A private source can always get a token of its own (#1043); the agent file's is the default.
        "private_available": True,
        "default_token": _default_token(service),
        "limit": MAX_MANAGED_SOURCES,
        "error": error,
    }


def _write(
    service: "DeploymentService", sources: list[JSON], document: JSON, entry: JSON, tokens: JSON | None = None
) -> None:
    history = [*document["history"], entry][-MAX_HISTORY:]
    tokens = dict(document.get("tokens", {}) if tokens is None else tokens)
    ids = {source["id"] for source in sources}
    tokens = {key: value for key, value in tokens.items() if key in ids}
    write_with_valid_copy(_path(service), {"version": 1, "sources": sources, "history": history, "tokens": tokens})
    coordinator = getattr(service, "coordinator", None)
    if coordinator is not None and coordinator.is_primary:
        from .assembly import source_mirror

        coordinator.set_sources(source_mirror(sources))  # For the other nodes' downloads (#935).


def _actor(actor_id: Any) -> str | None:
    return identifier(actor_id) if actor_id is not None else None


def set_source(
    service: "DeploymentService",
    payload: Any,
    *,
    actor_id: Any,
    token: str | None = None,
    remove_token: bool = False,
) -> JSON:
    """Register or replace a source; ``token`` (write-only) replaces its token, ``remove_token`` drops it.

    The token is never returned nor recorded: the history and ``tokens`` keep only that it changed.
    A source that stops being private loses its token.
    """
    actor = _actor(actor_id)
    if not isinstance(remove_token, bool) or (token is not None and remove_token):
        raise AgentError("invalid_source")
    token = source_tokens.valid_token(token) if token is not None else None
    with deployment_lock(service.store.root):
        source_id = payload.get("id") if isinstance(payload, dict) else None
        kept = (
            isinstance(source_id, str)
            and SOURCE_ID.fullmatch(source_id) is not None
            and not remove_token
            and source_tokens.has_token(service.store.root, source_id)
        )
        source = _validated(service, payload, own_token=token is not None or kept)
        if token is not None and not source["private"]:
            raise AgentError("invalid_source")  # A token is only ever sent for a private source.
        document = _document(service)
        sources = managed_sources(service)
        if source["id"] not in {item["id"] for item in sources} and len(sources) >= MAX_MANAGED_SOURCES:
            raise AgentError("too_many_sources", 409)
        replaced = [source if item["id"] == source["id"] else item for item in sources]
        if source not in replaced:
            replaced.append(source)
        entry = {
            "at": now(),
            "actor_id": actor,
            "action": "set",
            **{key: source[key] for key in ("id", "github", "publisher")},
        }
        tokens = dict(document.get("tokens", {}))
        if token is not None:
            source_tokens.write_token(service.store.root, source["id"], token)
            tokens[source["id"]] = {"changed_at": entry["at"], "changed_by": actor}
            entry["token"] = "replaced"  # noqa: S105 - that it changed, never the value
        elif (remove_token or not source["private"]) and source_tokens.has_token(service.store.root, source["id"]):
            source_tokens.remove_token(service.store.root, source["id"])
            tokens.pop(source["id"], None)
            entry["token"] = "removed"  # noqa: S105 - that it changed, never the value
        _write(service, replaced, document, entry, tokens)
    return listing(service)


def remove_source(service: "DeploymentService", source_id: Any, *, actor_id: Any) -> JSON:
    """Remove a registered source; its index cache stays, so its generation floor survives."""
    actor = _actor(actor_id)
    if not isinstance(source_id, str) or not SOURCE_ID.fullmatch(source_id):
        raise AgentError("invalid_source")
    with deployment_lock(service.store.root):
        if source_id in _config_ids(service):
            raise AgentError("source_id_reserved", 409)
        document = _document(service)
        sources = managed_sources(service)
        removed = [item for item in sources if item["id"] == source_id]
        if not removed:
            raise AgentError("source_not_found", 404)
        entry = {
            "at": now(),
            "actor_id": actor,
            "action": "remove",
            **{key: removed[0][key] for key in ("id", "github", "publisher")},
        }
        _write(service, [item for item in sources if item["id"] != source_id], document, entry)
        source_tokens.remove_token(service.store.root, source_id)  # A secret, not a record of the instance.
    return listing(service)


def restore_sources(service: "DeploymentService", *, actor_id: Any) -> JSON:
    """Bring back the last valid ``sources.json`` the agent wrote (#1235); only while it does not validate.

    The invalid file goes to ``quarantine/``, never deleted. Without a valid copy (a file broken before
    copies existed) the list starts empty: the agent file's sources keep working, and the managed ones
    are registered again. Tokens of sources that are not in the restored list are removed.
    """
    actor = _actor(actor_id)
    with deployment_lock(service.store.root):
        try:
            managed_sources(service)
        except AgentError:
            pass
        else:
            raise AgentError("managed_sources_valid", 409)
        try:
            document = _read_document(valid_copy(_path(service)))
            sources = _checked(service, document)
            action = "restore" if valid_copy(_path(service)).exists() else "reset"
        except AgentError:
            document, sources, action = {"version": 1, "sources": [], "history": []}, [], "reset"
        path = _path(service)
        if path.exists():
            service.store.quarantine(path, "invalid_managed_sources")
        ids = {source["id"] for source in sources} | _config_ids(service)  # The agent file's keep theirs.
        token_dir = service.store.root / source_tokens.TOKEN_DIR
        for token in sorted(token_dir.iterdir()) if token_dir.is_dir() else ():
            if token.name not in ids and SOURCE_ID.fullmatch(token.name):
                source_tokens.remove_token(service.store.root, token.name)
        entry = {"at": now(), "actor_id": actor, "action": action, "count": len(sources)}
        _write(service, sources, document, entry)
    return listing(service)


def probe_source(service: "DeploymentService", source_id: Any) -> JSON:
    """Whether a GitHub source can be read now, with its token: its latest release and index (#1043).

    Reads only release metadata, keeps nothing and never reveals the token: ``{id, state, error_code}``.
    """
    from .catalogue import catalogue_sources
    from .github import INDEX_ASSET, GitHub, find_asset

    if not isinstance(source_id, str) or not SOURCE_ID.fullmatch(source_id):
        raise AgentError("invalid_source")
    matches = [source for source in catalogue_sources(service) if source.get("id") == source_id]
    if len(matches) != 1:
        raise AgentError("source_not_found", 404)
    source = matches[0]
    if not source.get("github"):
        raise AgentError("invalid_source")
    try:
        if source.get("publisher") not in approved_publishers(service):
            raise AgentError("publisher_not_approved", 409)
        github = GitHub(service.config, token_file=source_tokens.token_file_for(service, source))
        release = github.latest_release(source["github"], private=bool(source.get("private")))
        find_asset(release, INDEX_ASSET, missing="source_index_missing")
    except AgentError as error:
        return {"id": source_id, "state": "unavailable", "error_code": error.code}
    return {"id": source_id, "state": "available", "error_code": None}
