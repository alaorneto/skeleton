"""Each node of a cluster obtains the packages and builds its own release (#935).

The primary records, on the bus (``skeleton_deploy``), **where** every package of a plan comes from
(``artifact``: a GitHub release asset, an HTTPS URL of a source, or a blob for a package sent from
the platform page) and the **inputs** of every release it builds (``release_inputs``: the artifacts,
the removed apps, the base generation, its ``infrastructure.json`` and ``inventory.json`` and, in a
blob, its ``owned-files.json``). Those are only directions. Trust stays on each node: a follower
fetches the bytes itself, checks their SHA-256 against the digest, and passes them to its own
``service.upload``, which checks the signature against **its** ``approved_publishers`` plus the app
publishers registered on the page, copied from the bus (#1042) unless its own file turns them off
(``platform_publishers: false``); a package the primary accepted and this node does not is refused
here. It then builds the release in the same
path with the same code as the primary (the build is reproducible, #934), writes the two files only
the owner credential can produce, and keeps the release only if its ``owned_snapshot`` is, file by
file, the primary's (``follower_release_mismatch`` otherwise, and the partial release is removed).

A node can build only on top of the release the plan started from (the project files and retained
apps come from it). A node that joins later, or a new node, gets the release instead from the
primary as a tar in a blob of the bus (``release_blob``), checked the same way file by file and with
each package of its inputs verified locally.

Origins never carry a token, a key or a local path; a follower downloads only from a source of its
own ``catalogue_sources`` or of the bus mirror of the platform page's sources (``source``), with the
token of its own configuration. A package of a private source registered on the page, whose token
only the primary keeps (#1043), is recorded as a blob instead: the follower never needs the token.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from .storage import AgentError, atomic_bytes, atomic_json, digest, load_json
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService


def _cluster(service: DeploymentService) -> Any:
    """The coordinator of a cluster node; every function here runs only in a cluster."""
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None:
        raise AgentError("cluster_not_configured", 409)
    return coordinator


def referenced_artifacts(service: Any) -> set[str]:
    """Digests still needed by the cluster: referenced by a plan, the active state or the agent target."""
    allowed: set[str] = set()
    for _, record, _ in service.store.plans():
        plan = record.get("plan") or {}
        allowed.update(item for item in plan.get("artifacts", []) if isinstance(item, str))
        allowed.update(item for item in record.get("artifacts", []) if isinstance(item, str))
        # The .sksuite of each suite directive (#1140).
        allowed.update(
            item["artifact"]
            for item in plan.get("suites") or ()
            if isinstance(item, dict) and isinstance(item.get("artifact"), str)
        )
    try:
        inventory = service.state()["inventory"]
    except AgentError:
        inventory = {}
    coordinator = getattr(service, "coordinator", None)
    target = coordinator.agent_target() if coordinator is not None else None
    if target is not None:
        allowed.add(target["release"])  # The agent version the cluster follows (#689).
    suites = inventory.get("suites") or {}
    for entry in (inventory.get("core") or {}, *(inventory.get("apps") or []), *suites.values()):
        for key in ("digest", "release_package"):
            if isinstance(entry.get(key), str):
                allowed.add(entry[key])
    return {item for item in allowed if re.fullmatch(r"[0-9a-f]{64}", item)}


# ------------------------------------------------------------------ the primary records


def record_upload(service: DeploymentService, data: bytes, result: JSON, origin: JSON | None) -> None:
    """After an upload on the primary: where its digests come from, for the other nodes."""
    coordinator = getattr(service, "coordinator", None)
    bus = getattr(service, "bus", None)
    if coordinator is None or not coordinator.is_primary:
        return
    package = hashlib.sha256(data).hexdigest()
    if origin is None:
        if bus is None:
            return
        bus.put_blob(data, "artifact")  # A package sent from the page, or from a local path source.
        origin = {"type": "blob"}
    origin = {**origin, "package": package}
    kind = str(result.get("kind") or "")
    digests = {str(result["digest"]): kind}
    core = result.get("core")
    if isinstance(core, dict) and isinstance(core.get("digest"), str):
        digests[core["digest"]] = "core"  # The core package inside a release package.
    for value, value_kind in digests.items():
        coordinator.record_artifact(value, value_kind, origin, len(data))


def ensure_recorded(service: DeploymentService, value: str, path: Path) -> None:
    """A package the primary keeps but whose origin it never recorded (uploaded before #935): a blob."""
    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or not coordinator.is_primary or coordinator.artifact(value) is not None:
        return
    data = path.read_bytes()
    record_upload(service, data, {"digest": value, "kind": "release"}, None)


def record_inputs(
    service: DeploymentService,
    release: Path,
    *,
    artifacts: list[str],
    app_ids: list[str],
    base_generation: int,
    skipped_versions: Sequence[str] = (),
    suites: Sequence[JSON] = (),
) -> None:
    """After the primary built ``release``: what another node needs to build the same one."""
    coordinator = getattr(service, "coordinator", None)
    bus = getattr(service, "bus", None)
    if coordinator is None or bus is None or not coordinator.is_primary:
        return
    owned = (release / "owned-files.json").read_bytes()
    inputs: JSON = {
        "artifacts": list(artifacts),
        "app_ids": list(app_ids),
        "base_generation": base_generation,
        "infrastructure_json": (release / "infrastructure.json").read_text(encoding="utf-8"),
        "inventory_json": (release / "inventory.json").read_text(encoding="utf-8"),
        "owned_files_digest": bus.put_blob(owned, "release"),
    }
    if skipped_versions:
        inputs["skipped_versions"] = list(skipped_versions)
    if suites:  # The suite directives and their .sksuite (#1140).
        inputs["suites"] = [dict(item) for item in suites]
    coordinator.record_release_inputs(release.name, inputs)


def source_mirror(sources: list[JSON]) -> list[JSON]:
    """The platform page's sources as the bus keeps them: never a token, a key or a path."""
    return [
        {
            "id": source["id"],
            "github": source.get("github") or "",
            "url": source.get("url") or "",
            "publisher": source.get("publisher") or "",
            "channels": list(source.get("channels") or []),
            "private": bool(source.get("private")),
        }
        for source in sources
        if isinstance(source, dict) and isinstance(source.get("id"), str)
    ]


# ------------------------------------------------------------------ a node obtains a package


def _known_source(service: DeploymentService, origin: JSON) -> JSON:
    """The source an origin names, from this node's own configuration or the bus mirror."""
    configured = service.config.get("catalogue_sources", []) or []
    mirrored = _cluster(service).sources()
    for source in [*configured, *mirrored]:
        if isinstance(source, dict) and source.get("id") == origin.get("source"):
            return source
    raise AgentError("artifact_source_unknown", 409)


def fetch_origin(service: DeploymentService, origin: JSON) -> bytes:
    """The bytes of a package from where the primary got it; the caller checks them."""
    from .catalogue import find_asset
    from .github import GitHub

    maximum = service.config.get("max_upload_bytes", 128 * 1024 * 1024)
    kind = origin.get("type")
    try:
        if kind == "blob":
            return bytes(service.bus.read_blob(origin["package"]))
        source = _known_source(service, origin)
        if kind == "github":
            if source.get("github") != origin.get("repository"):
                raise AgentError("artifact_source_unknown", 409)
            github, private = GitHub(service.config), bool(source.get("private"))
            release = github.release_by_tag(origin["repository"], origin["tag"], private=private)
            asset = find_asset(release, origin["asset"], missing="github_asset_missing")
            return bytes(github.download_asset(origin["repository"], asset, limit=maximum, private=private))
        if kind == "url":
            base, location = urlsplit(source.get("url") or ""), urlsplit(origin.get("url") or "")
            if not base.hostname or (base.scheme, base.hostname, base.port) != (
                location.scheme,
                location.hostname,
                location.port,
            ):
                raise AgentError("artifact_source_unknown", 409)
            return bytes(service.fetch_bytes(origin["url"], maximum, origin=(base.scheme, base.hostname, base.port)))
    except AgentError as error:
        if error.code in ("artifact_source_unknown", "github_token_missing", "package_verification_failed"):
            raise
        raise AgentError("artifact_source_unreachable", 503) from None
    raise AgentError("artifact_source_unknown", 409)


def ensure_artifact(service: DeploymentService, value: str) -> None:
    """Make ``uploads/<value>`` exist on this node, fetched and verified here, never trusted from the bus."""
    from .storage import file_hash

    stored = service.store.path("uploads", value)
    if stored.is_file() and file_hash(stored) == value:
        return
    row = _cluster(service).artifact(value)
    if row is None:
        raise AgentError("artifact_unavailable", 409)
    origin = row["origin"]
    data = fetch_origin(service, origin)
    if hashlib.sha256(data).hexdigest() != origin.get("package"):
        raise AgentError("package_verification_failed", 409)
    from .publishers import sync_mirror

    sync_mirror(service)  # The app publishers registered on the primary, as they are now (#1042).
    service.upload(data)  # Signature and publisher checked against this node's publishers.
    if not (stored.is_file() and file_hash(stored) == value):
        raise AgentError("package_verification_failed", 409)


# ------------------------------------------------------------------ a node builds a release


def local_release(service: DeploymentService, name: str, release_digest: str) -> Path:
    """Build the release ``name`` here from its inputs; keep it only if it is the primary's, file by file."""
    from .releases import create_release, freeze, owned_snapshot, remove_release

    root = Path(service.config["releases_root"])
    target = root / name
    if target.is_dir():
        owned = load_json(target / "owned-files.json")
        if digest(owned) == release_digest and owned_snapshot(target) == owned:
            return target
        raise AgentError("follower_release_mismatch", 409)
    inputs = _cluster(service).release_inputs(name)
    if inputs is None:
        raise AgentError("release_inputs_missing", 409)
    state = service.state()
    if state["inventory"].get("generation") != inputs["base_generation"]:
        raise AgentError("follower_base_mismatch", 409)  # Built only on top of the plan's base release.
    from .suites import directives

    suites = directives(inputs.get("suites"))
    for value in [*inputs["artifacts"], *(item["artifact"] for item in suites if "artifact" in item)]:
        ensure_artifact(service, value)
    owned = json.loads(service.bus.read_blob(inputs["owned_files_digest"]))
    if digest(owned) != release_digest:
        raise AgentError("follower_release_mismatch", 409)
    skipped = [value for value in inputs.get("skipped_versions") or () if isinstance(value, str)]
    create_kwargs: dict[str, Any] = {"skipped_versions": skipped} if skipped else {}
    if suites:
        create_kwargs["suites"] = suites
    try:
        create_release(
            service.config,
            service.store,
            service.backend,
            state["inventory"],
            inputs["artifacts"],
            inputs["app_ids"],
            target,
            **create_kwargs,
        )
        # Produced by the owner profile, which a follower never has: the primary's bytes.
        atomic_bytes(target / "infrastructure.json", inputs["infrastructure_json"].encode("utf-8"), 0o644)
        atomic_bytes(target / "inventory.json", inputs["inventory_json"].encode("utf-8"), 0o644)
        atomic_json(target / "owned-files.json", owned, 0o644)
        if owned_snapshot(target) != owned:
            raise AgentError("follower_release_mismatch", 409)
        freeze(target)
        return target
    except BaseException:
        if target.exists():
            remove_release(target)
        raise


def joined_release(service: DeploymentService, name: str, release_digest: str) -> Path:
    """A late or new node: the primary's frozen release from a blob, with its packages verified here."""
    from .rollout import install_archive

    root = Path(service.config["releases_root"])
    target = root / name
    inputs = _cluster(service).release_inputs(name)
    for value in (inputs or {}).get("artifacts", []):
        ensure_artifact(service, value)
    if target.is_dir():
        from .rollout import install_release

        return install_release(service, name, release_digest)
    answer = service.bus.forward("POST", "/cluster/release-archive", {"release": name})
    archive = service.store.root / "probe" / f"incoming-{name}.tar"
    archive.parent.mkdir(exist_ok=True, mode=0o700)
    try:
        service.bus.read_blob_to_file(answer["digest"], archive)
        return install_archive(service, name, release_digest, archive)
    finally:
        archive.unlink(missing_ok=True)


def release_archive_blob(service: DeploymentService, name: str) -> JSON:
    """The primary puts the tar of a frozen release in a blob for a node that joins (#935)."""
    from .rollout import release_archive

    coordinator = getattr(service, "coordinator", None)
    if coordinator is None or not coordinator.is_primary:
        raise AgentError("not_primary", 409)
    archive = release_archive(service, name)
    try:
        value = service.bus.put_blob_file(archive, "release")
    finally:
        archive.unlink(missing_ok=True)
    return {"digest": value}
