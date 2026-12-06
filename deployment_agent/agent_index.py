"""The agent's own updates from the publishers' agent index (#1153).

A source whose publisher may sign the agent (a publisher of the agent file) may also publish a
signed agent index beside its core index: on GitHub in the newest ``agent-v*`` release, for a URL
or a path the ``skeleton-agent-index.json`` next to the index. The index is optional: without one,
or when it cannot be read, the source keeps working and offers no agent. A verified copy is kept
per source with its generation, which never goes back.

The agent offers a newer agent of the protocol major it runs as an optional patch (recommended
when the package says it fixes a security problem). An agent of a newer protocol major is listed
too, marked, and the platform page offers it only when a core release needs its protocol.
"""

import hashlib
import json
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin
from zipfile import ZipFile

from packaging.version import InvalidVersion, Version

from skeleton_protocol.agent_package import validate_agent_index
from skeleton_protocol.deployment import parse_protocol
from skeleton_protocol.errors import PackageError
from skeleton_protocol.limits import AGENT_INDEX_ASSET, AGENT_TAG_PREFIX

from .github import MAX_INDEX_BYTES, GitHub, find_asset
from .publishers import _config_publishers, service_trust
from .source_tokens import token_file_for
from .storage import AgentError, atomic_json, digest, load_json, now
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

MAX_OFFERS = 16


def cache_path(service: "DeploymentService", source: JSON) -> Path:
    from .catalogue import source_cache

    base = source_cache(service, source)
    return base.with_name("agent-" + base.name)


def _content(service: "DeploymentService", source: JSON) -> bytes | None:
    """The raw agent index of a source, or None when the source publishes none."""
    try:
        if source.get("github"):
            private = bool(source.get("private"))
            github = GitHub(service.config, token_file=token_file_for(service, source))
            release = github.latest_tagged(source["github"], AGENT_TAG_PREFIX, private=private)
            asset = find_asset(release, AGENT_INDEX_ASSET, missing="source_index_missing")
            return github.download_asset(source["github"], asset, limit=MAX_INDEX_BYTES, private=private)
        if source.get("url"):
            return service.fetch_bytes(urljoin(source["url"], AGENT_INDEX_ASSET), MAX_INDEX_BYTES)
        if source.get("path") and Path(source["path"]).is_absolute():
            path = Path(source["path"]).with_name(AGENT_INDEX_ASSET)
            if not path.is_file() or path.is_symlink():
                return None
            if path.stat().st_size > MAX_INDEX_BYTES:
                raise AgentError("catalogue_download_too_large")
            return path.read_bytes()
    except AgentError as error:
        if error.code in ("github_release_not_found", "source_index_missing", "catalogue_unavailable"):
            return None  # Optional: a source without an agent index offers no agent.
        raise
    return None


def _may_sign_agents(service: "DeploymentService", source: JSON) -> bool:
    """Only a publisher of the agent file signs the agent (``publisher_not_allowed_for_kind``)."""
    publisher = source.get("publisher")
    return publisher is None or publisher in _config_publishers(service.config)


def refresh(service: "DeploymentService", source: JSON, checked_at: str) -> str | None:
    """Read, verify and keep a source's agent index; the error code, or None (also without one)."""
    if not _may_sign_agents(service, source):
        return None
    try:
        content = _content(service, source)
        if content is None:
            return None
        cache = cache_path(service, source)
        previous = load_json(cache) if cache.exists() else {"generation": 0}
        envelope = json.loads(content)
        body = validate_agent_index(
            envelope,
            service_trust(service),
            minimum_generation=previous["generation"],
            channels=source.get("channels", ["stable"]),
        )
        if body["publisher"] not in _config_publishers(service.config) or (
            source.get("publisher") and body["publisher"] != source["publisher"]
        ):
            raise AgentError("catalogue_publisher_mismatch")
        if previous.get("generation") == body["generation"] and previous.get("digest") not in (None, digest(envelope)):
            raise AgentError("catalogue_generation_content_changed")
        atomic_json(
            cache,
            {
                "generation": body["generation"],
                "digest": digest(envelope),
                "envelope": envelope,
                "checked_at": checked_at,
            },
        )
    except AgentError as error:
        return error.code
    except (PackageError, ValueError, OSError, KeyError, TypeError):
        return "catalogue_verification_failed"
    return None


def cached(service: "DeploymentService", source: JSON) -> JSON | None:
    """A source's agent index, verified again; None when absent or no longer valid."""
    if not _may_sign_agents(service, source):
        return None
    cache = cache_path(service, source)
    if not cache.exists():
        return None
    try:
        saved = load_json(cache)
        body = validate_agent_index(
            saved["envelope"],
            service_trust(service),
            minimum_generation=saved["generation"],
            channels=source.get("channels", ["stable"]),
        )
    except (PackageError, AgentError, KeyError, OSError, ValueError, TypeError):
        return None
    if body["publisher"] not in _config_publishers(service.config):
        return None
    if source.get("publisher") and body["publisher"] != source["publisher"]:
        return None
    return body


def offers(service: "DeploymentService") -> list[JSON]:
    """The agent versions newer than this agent in the verified agent indexes, newest first.

    ``patch`` marks an agent of the protocol major this agent runs (an optional update; a 0.x
    transition agent that runs protocol 1 is offered 1.x so); ``security`` a package that says it
    fixes a security problem. Without a known version (a source checkout) nothing is offered.
    """
    from .recipe import AGENT_PROTOCOL
    from .selfupdate import agent_version

    running = parse_protocol(AGENT_PROTOCOL)[0]
    current = agent_version()
    try:
        installed = Version(current) if current else None
    except InvalidVersion:
        installed = None
    if installed is None:
        return []
    rows: dict[str, JSON] = {}
    for source in service.catalogue_sources():
        body = cached(service, source)
        if body is None:
            continue
        for entry in body["entries"]:
            version = Version(entry["version"])
            if version <= installed or entry["version"] in rows:
                continue
            rows[entry["version"]] = {
                "version": entry["version"],
                "protocol": entry["protocol"],
                "security": entry["security"],
                "patch": parse_protocol(entry["protocol"])[0] == running,
                "source_id": source["id"],
                "publisher": body["publisher"],
                "notes": entry["notes"][:2000],
            }
    return sorted(rows.values(), key=lambda row: Version(row["version"]), reverse=True)[:MAX_OFFERS]


def fetch(service: "DeploymentService", version: str, source_id: str) -> JSON:
    """Download, verify and keep one agent package of a source's agent index (``POST /catalog/fetch``)."""
    from .catalogue import _artifact_content

    if not isinstance(version, str) or not isinstance(source_id, str):
        raise AgentError("invalid_catalogue_selection")
    sources = [source for source in service.catalogue_sources() if source["id"] == source_id]
    if len(sources) != 1:
        raise AgentError("invalid_catalogue_selection")
    source = sources[0]
    body = cached(service, source)
    entries = [entry for entry in body["entries"] if entry["version"] == version] if body else []
    if body is None or len(entries) != 1:
        raise AgentError("catalogue_release_not_unique", 409)
    entry = {**entries[0], "publisher": body["publisher"]}
    content, origin = _artifact_content(service, source, entry)
    if hashlib.sha256(content).hexdigest() != entry["digest"]:
        raise AgentError("catalogue_artifact_digest_mismatch", 409)  # The agent never accepts other bytes.
    result = service.upload(content, origin=origin)
    if result.get("kind") != "agent" or result["manifest"]["version"] != version:
        raise AgentError("catalogue_artifact_identity_conflict", 409)
    if result["manifest"]["publisher"] != body["publisher"]:
        raise AgentError("catalogue_publisher_mismatch", 409)
    with ZipFile(service.store.path("uploads", result["digest"])) as archive:
        if archive.read("manifest.sig").decode("ascii") != entry["signature"]:
            raise AgentError("catalogue_artifact_signature_conflict", 409)
    return {**result, "fetched_at": now()}
