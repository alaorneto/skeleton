"""The deployment agent's own signed package and the publisher's agent index (#1153).

The agent changes only when it changes: it is published apart from the core, with its own
semantic version whose major is the major of the deployment protocol it runs. An agent package
carries the agent wheel (which bundles this library) and, per target (interpreter and platform),
the hash-locked requirements and the wheels they pin. It is verified with the operator trust
store like every package; who may replace the agent (the core's publisher or ``agent_publishers``)
is the agent's decision, not this module's.

The agent index lists the agent packages of a publisher. It is a signed document of its own
(``skeleton-agent-index.json``), never an entry of the core index: an agent that predates it
refuses an index format it does not know, so the core index keeps serving it unchanged.
"""

import hashlib
import io
import zipfile
from base64 import b64encode
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from packaging.version import Version

from . import limits, zipio
from .archive import _signature
from .deployment import DeploymentDocumentError, parse_protocol
from .errors import PackageError, _fail
from .primitives import _json, _object, _stable_id, _string, _timestamp, _version, canonical_json
from .release import (
    ROLE_DIRECTORIES,
    ZIP_DATE,
    ZIP_MODE,
    _add_member,
    _check_locks,
    _files,
    _payload,
    _targets,
    _wheel_name,
    match_release_target,
)
from .signing import _private_key, _trusted_key, _verify
from .zipio import read_member, zip_members

AGENT_FIELDS = (
    "agent_format",
    "kind",
    "component_id",
    "name",
    "version",
    "publisher",
    "protocol",
    "security",
    "agent",
    "targets",
    "files",
    "release_notes",
    "build",
)
AGENT_REQUIRED = (
    "agent_format",
    "kind",
    "component_id",
    "name",
    "version",
    "publisher",
    "protocol",
    "agent",
    "targets",
    "files",
)
INDEX_FIELDS = ("agent_index", "publisher", "generation", "expires_at", "entries")
ENTRY_FIELDS = ("version", "protocol", "security", "channel", "artifact", "digest", "signature", "notes")


@dataclass(frozen=True)
class VerifiedAgent:
    manifest: dict
    digest: str
    path: Path
    _public_key: object = field(default=None, repr=False, compare=False)
    _snapshot: bytes | None = field(default=None, repr=False, compare=False)


def _protocol(value, version):
    try:
        major, _ = parse_protocol(value)
    except DeploymentDocumentError as exc:
        raise PackageError("Agent protocol must be MAJOR.MINOR.") from exc
    if Version(version).major != major:
        _fail("The agent's major is the major of the protocol it runs.")


def _agent_wheel(value, inventory, version):
    _object(value, ("wheel", "sha256"), ("wheel", "sha256"))
    wheel = value["wheel"]
    if (
        not isinstance(wheel, str)
        or not wheel.startswith("agent/")
        or inventory.get(wheel, {}).get("role") != "agent"
        or inventory[wheel]["sha256"] != value["sha256"]
    ):
        _fail("The agent wheel is not in the signed inventory.")
    if [item for item in inventory.values() if item["role"] == "agent"] != [inventory[wheel]]:
        _fail("An agent package carries exactly one agent wheel.")
    name, wheel_version = _wheel_name(wheel)
    if name != limits.AGENT_DISTRIBUTION or wheel_version != Version(version):
        _fail("The agent wheel must be the agent distribution of the package version.")


def validate_agent_manifest(value):
    _object(value, AGENT_FIELDS, AGENT_REQUIRED)
    if type(value["agent_format"]) is not int or value["agent_format"] not in limits.AGENT_FORMATS:
        _fail("Unsupported agent package format.")
    if value["kind"] != limits.AGENT_KIND or value["component_id"] != limits.AGENT_DISTRIBUTION:
        _fail("Agent packages carry the deployment agent.")
    _string(value["name"], 200)
    _stable_id(value["publisher"])
    if _version(value["version"]) != value["version"]:
        _fail("Agent version must be normalized.")
    _protocol(value["protocol"], value["version"])
    if "security" in value and type(value["security"]) is not bool:
        _fail("Invalid agent security flag.")
    inventory = _files(value["files"])
    if any(item["role"] == "package" for item in inventory.values()):
        _fail("An agent package carries no component package.")
    _agent_wheel(value["agent"], inventory, value["version"])
    _targets(value["targets"], inventory)
    for name in ("release_notes", "build"):
        if name in value and value[name] != "":
            _string(value[name], 10000 if name == "release_notes" else 4096)
    return value


def _validate_agent_archive(path, trust_store):
    path = Path(path)
    snapshot = zipio.protected_snapshot(path, limits.MAX_ARCHIVE_BYTES)
    digest = hashlib.sha256(snapshot).hexdigest()
    try:
        with zipfile.ZipFile(io.BytesIO(snapshot)) as archive:
            files = zip_members(archive)
            if not {"manifest.json", "manifest.sig"} <= files.keys():
                _fail("Signed manifest is required.")
            raw = read_member(archive, files["manifest.json"], limits.MAX_METADATA_BYTES)
            manifest = validate_agent_manifest(_json(raw))
            if raw != canonical_json(manifest):
                _fail("Manifest must use canonical JSON and normalized versions.")
            signature = _signature(archive, files)
            key = None
            if trust_store is not None:
                key = _trusted_key(manifest["publisher"], trust_store)
                _verify(key, signature, raw)
            inventory = {item["path"]: item for item in manifest["files"]}
            if files.keys() != inventory.keys() | {"manifest.json", "manifest.sig"}:
                _fail("Archive files differ from the complete signed inventory.")
            contents, total = {}, len(raw) + len(signature)
            for name, item in inventory.items():
                member_max = limits.MAX_METADATA_BYTES if item["role"] == "lock" else limits.MAX_FILE_BYTES
                data = read_member(archive, files[name], min(member_max, limits.MAX_TOTAL_BYTES - total))
                total += len(data)
                if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                    _fail("Payload hash or size mismatch.")
                if item["role"] == "lock":
                    contents[name] = data
            _check_locks(manifest, contents)
    except (zipfile.BadZipFile, RuntimeError, OSError, KeyError) as exc:
        raise PackageError("Invalid package archive.") from exc
    return VerifiedAgent(manifest, digest, path.absolute(), key, snapshot)


def validate_agent_package(path, trust_store):
    if trust_store is None:
        _fail("Trusted publisher configuration is required.")
    return _validate_agent_archive(path, trust_store)


def inspect_agent_package(path, trust_store=None):
    verified = _validate_agent_archive(path, trust_store)
    return {"trusted": trust_store is not None, "digest": verified.digest, "manifest": verified.manifest}


def read_agent_member(verified, name):
    """Bytes of one inventory file, from the verified snapshot (never the path again)."""
    if not isinstance(verified, VerifiedAgent) or verified._snapshot is None:
        _fail("Only verified agent packages may be read.")
    inventory = {item["path"]: item for item in verified.manifest["files"]}
    if name not in inventory:
        _fail("Agent member is not in the signed inventory.")
    try:
        with zipfile.ZipFile(io.BytesIO(verified._snapshot)) as archive:
            data = read_member(archive, archive.getinfo(name))
    except (zipfile.BadZipFile, RuntimeError, OSError, KeyError) as exc:
        raise PackageError("Invalid package archive.") from exc
    if hashlib.sha256(data).hexdigest() != inventory[name]["sha256"]:
        _fail("Agent member changed after verification.")
    return data


def agent_target(verified, environment):
    """The target of ``environment`` (its four keys), or None."""
    return match_release_target(verified.manifest, environment)


def build_agent_package(
    agent_wheel,
    output_path,
    private_key_path,
    *,
    publisher,
    protocol,
    targets,
    security=False,
    name="Skeleton deployment agent",
    release_notes="",
    build="",
):
    """Sign one agent package: the agent wheel and, per target, its lock and the wheels it pins."""
    key = _private_key(private_key_path)
    output = Path(output_path)
    if output.exists():
        _fail("Output already exists; agent packages are immutable.")
    contents = {}
    member = "agent/" + Path(agent_wheel).name
    _add_member(contents, member, _payload(agent_wheel))
    _, version = _wheel_name(member)
    declared = []
    for target in targets:
        if not isinstance(target, dict) or not isinstance(target.get("id"), str):
            _fail("Invalid agent targets.")
        wheels = []
        for wheel in target.get("wheels", ()):
            path = "wheels/" + Path(wheel).name
            _add_member(contents, path, _payload(wheel))
            wheels.append(path)
        lock = "locks/" + target["id"] + ".txt"
        _add_member(contents, lock, _payload(target["lock"]))
        declared.append(
            {"id": target["id"], "environment": target.get("environment"), "lock": lock, "wheels": sorted(wheels)}
        )
    files = [
        {
            "path": path,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "role": ROLE_DIRECTORIES[path.split("/", 1)[0]],
        }
        for path, data in sorted(contents.items())
    ]
    manifest = {
        "agent_format": limits.AGENT_FORMATS[-1],
        "kind": limits.AGENT_KIND,
        "component_id": limits.AGENT_DISTRIBUTION,
        "name": name,
        "version": str(version),
        "publisher": publisher,
        "protocol": protocol,
        "agent": {"wheel": member, "sha256": hashlib.sha256(contents[member]).hexdigest()},
        "targets": declared,
        "files": files,
    }
    if security:
        manifest["security"] = True
    if release_notes:
        manifest["release_notes"] = release_notes
    if build:
        manifest["build"] = build
    manifest = validate_agent_manifest(manifest)
    raw = canonical_json(manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with output.open("xb") as handle:
            created = True
            with zipfile.ZipFile(handle, "w") as archive:
                members = [
                    ("manifest.json", raw),
                    ("manifest.sig", b64encode(key.sign(raw))),
                    *sorted(contents.items()),
                ]
                for path, data in members:
                    info = zipfile.ZipInfo(path, date_time=ZIP_DATE)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = ZIP_MODE
                    info.create_system = 3
                    archive.writestr(info, data)
        validate_agent_package(output, {publisher: key.public_key()})
    except Exception:
        if created:
            output.unlink(missing_ok=True)
        raise
    return output


def _index_entry(entry):
    _object(entry, ENTRY_FIELDS, ENTRY_FIELDS)
    if _version(entry["version"]) != entry["version"]:
        _fail("Agent index versions must be normalized.")
    _protocol(entry["protocol"], entry["version"])
    if type(entry["security"]) is not bool:
        _fail("Invalid agent security flag.")
    _stable_id(entry["channel"])
    from .catalog import _catalog_artifact

    _catalog_artifact(entry)
    if not isinstance(entry["notes"], str) or len(entry["notes"]) > 10000:
        _fail("Invalid release notes.")


def _index(value):
    _object(value, INDEX_FIELDS, INDEX_FIELDS)
    if type(value["agent_index"]) is not int or value["agent_index"] not in limits.AGENT_INDEX_VERSIONS:
        _fail("Unsupported agent index format.")
    if type(value["generation"]) is not int or value["generation"] < 1:
        _fail("Invalid agent index generation.")
    _stable_id(value["publisher"])
    _timestamp(value["expires_at"])
    if not isinstance(value["entries"], list) or len(value["entries"]) > limits.MAX_MEMBERS:
        _fail("Invalid agent index entries.")
    seen = set()
    for entry in value["entries"]:
        _index_entry(entry)
        identity = (entry["version"], entry["channel"])
        if identity in seen:
            _fail("Duplicate agent index identity.")
        seen.add(identity)
    return value


def agent_index_entry(verified, *, artifact, channel="stable", notes=""):
    """The index entry of a verified agent package, signed again by its own publisher's key."""
    if not isinstance(verified, VerifiedAgent) or verified._public_key is None:
        _fail("The agent index requires trusted verified packages.")
    fresh = validate_agent_package(verified.path, {verified.manifest["publisher"]: verified._public_key})
    if fresh.digest != verified.digest or fresh.manifest != verified.manifest:
        _fail("Agent package changed after verification.")
    with zipfile.ZipFile(io.BytesIO(fresh._snapshot)) as archive:
        signature = read_member(archive, archive.getinfo("manifest.sig"), limits.MAX_METADATA_BYTES).decode("ascii")
    manifest = fresh.manifest
    return {
        "version": manifest["version"],
        "protocol": manifest["protocol"],
        "security": manifest.get("security", False),
        "channel": channel,
        "artifact": artifact,
        "digest": fresh.digest,
        "signature": signature,
        "notes": notes or manifest.get("release_notes", ""),
    }


def build_agent_index(entries, output_path, private_key_path, *, publisher, generation, expires_at):
    body = _index(
        {
            "agent_index": limits.AGENT_INDEX_VERSIONS[-1],
            "publisher": publisher,
            "generation": generation,
            "expires_at": expires_at,
            "entries": list(entries),
        }
    )
    if _timestamp(expires_at) <= datetime.now(UTC):
        _fail("Cannot publish an already expired agent index.")
    signature = b64encode(_private_key(private_key_path).sign(canonical_json(body))).decode("ascii")
    output = Path(output_path)
    with output.open("xb") as handle:
        handle.write(canonical_json({"index": body, "signature": signature}))
    return output


def validate_agent_index(
    envelope, trust_store, *, minimum_generation=0, channels=("stable",), now=None, allow_expired=False
):
    """The verified body of an agent index (a parsed envelope or a path)."""
    if not isinstance(envelope, dict):
        path = Path(envelope)
        if path.stat().st_size > limits.MAX_METADATA_BYTES:
            _fail("Agent index size limit exceeded.")
        envelope = _json(path.read_bytes())
    _object(envelope, ("index", "signature"), ("index", "signature"))
    body = _index(envelope["index"])
    _verify(_trusted_key(body["publisher"], trust_store), envelope["signature"], canonical_json(body))
    if not allow_expired and _timestamp(body["expires_at"]) <= (now or datetime.now(UTC)):
        _fail("Agent index is expired.")
    if body["generation"] < minimum_generation:
        _fail("Agent index generation rollback.")
    return {**body, "entries": [entry for entry in body["entries"] if entry["channel"] in channels]}
