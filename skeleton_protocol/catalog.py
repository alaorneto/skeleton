"""Signed, expiring release catalogues and their entries."""

import io
import re
import zipfile
from base64 import b64decode, b64encode
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from . import archive as artifacts
from . import limits
from .archive import VerifiedPackage
from .errors import PackageError, _fail
from .limits import CATALOG_VERSIONS, SHA256
from .primitives import (
    _compatibility,
    _identifier,
    _json,
    _object,
    _path,
    _specifier,
    _stable_id,
    _string,
    _timestamp,
    _version,
    canonical_json,
)
from .release import VerifiedRelease, validate_release
from .signing import _private_key, _trusted_key, _verify
from .suite_package import VerifiedSuite, validate_suite_package
from .zipio import read_member

CATALOG_ENTRY_FIELDS = (
    "component_id",
    "kind",
    "version",
    "channel",
    "compatibility",
    "artifact",
    "digest",
    "signature",
    "publisher",
    "notes",
    "migrations",
)


def _catalog_artifact(entry):
    """HTTPS or relative safe artifact reference, digest and signature of one entry."""
    _string(entry["artifact"], 2048)
    url = urlsplit(entry["artifact"])
    if url.scheme:
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.fragment:
            _fail("Catalog artifacts require HTTPS or relative safe paths.")
    else:
        _path(entry["artifact"])
    if not isinstance(entry["digest"], str) or not SHA256.fullmatch(entry["digest"]):
        _fail("Invalid catalog artifact digest.")
    try:
        if len(b64decode(entry["signature"], validate=True)) != 64:
            _fail("Invalid catalog artifact signature.")
    except (ValueError, TypeError) as exc:
        raise PackageError("Invalid catalog artifact signature.") from exc


def _catalog_migrations(value):
    """Catalogue migrations, with its own messages; labels need not be unique (unlike the manifest)."""
    migrations = _object(value, ("leaves", "from_versions", "labels"), ("leaves", "from_versions"))
    if not isinstance(migrations["leaves"], list) or any(
        not isinstance(leaf, str) or not re.fullmatch(r"[A-Za-z0-9_]+", leaf) for leaf in migrations["leaves"]
    ):
        _fail("Invalid catalog migration leaves.")
    if len(set(migrations["leaves"])) != len(migrations["leaves"]):
        _fail("Duplicate catalog migration leaves.")
    _specifier(migrations["from_versions"])
    if "labels" in migrations:
        if not isinstance(migrations["labels"], list):
            _fail("Invalid catalog migration labels.")
        for label in migrations["labels"]:
            _identifier(label)


def _catalog_entry(entry, catalog_version):
    fields = CATALOG_ENTRY_FIELDS
    if catalog_version >= 2:
        # v2 entries carry the dependency contract so previews can suggest releases.
        fields = (*fields, "dependencies", "conflicts")
    _object(entry, fields, fields)
    for relation in ("dependencies", "conflicts"):
        ranges = entry.get(relation, {})
        if not isinstance(ranges, dict):
            _fail("Invalid catalog dependency ranges.")
        for dependency, spec in ranges.items():
            _stable_id(dependency)
            _specifier(spec)
    _stable_id(entry["component_id"])
    _stable_id(entry["publisher"])
    _stable_id(entry["channel"])
    if entry["kind"] not in ("core", "app") or (entry["kind"] == "core" and entry["component_id"] != "django-skeleton"):
        _fail("Invalid catalog component kind.")
    if _version(entry["version"]) != entry["version"]:
        _fail("Catalog version must be normalized.")
    _compatibility(entry["compatibility"])
    _catalog_artifact(entry)
    if not isinstance(entry["notes"], str) or len(entry["notes"]) > 10000:
        _fail("Invalid release notes.")
    _catalog_migrations(entry["migrations"])


SUITE_FIELDS = ("suite_id", "version", "channel", "name", "description", "notes", "members")


def _catalog_suite(suite, identities):
    """One suite of a v3 catalogue (#1088): a named set of this catalogue's app releases.

    A suite has no artifact or signature of its own: the catalogue signature covers it, so its
    publisher is always the catalogue's. ``identities`` are the ``(component_id, version,
    channel)`` of the catalogue's app entries; every member must be one of them.
    """
    _object(suite, SUITE_FIELDS, SUITE_FIELDS)
    _stable_id(suite["suite_id"])
    _stable_id(suite["channel"])
    if _version(suite["version"]) != suite["version"]:
        _fail("Suite version must be normalized.")
    _string(suite["name"], 200)
    for name, maximum in (("description", 2000), ("notes", 10000)):
        if not isinstance(suite[name], str) or len(suite[name]) > maximum or "\x00" in suite[name]:
            _fail("Invalid suite text.")
    members = suite["members"]
    if not isinstance(members, dict) or not 1 <= len(members) <= limits.MAX_SUITE_MEMBERS:
        _fail("Invalid suite members.")
    for app_id, version in members.items():
        _stable_id(app_id)
        if not isinstance(version, str) or _version(version) != version:
            _fail("Suite member versions must be normalized.")
        if (app_id, version, suite["channel"]) not in identities:
            _fail("Suite member is not an app release of this catalog.")


SUITE_COMPONENT_FIELDS = (
    "suite_id",
    "kind",
    "version",
    "channel",
    "name",
    "description",
    "notes",
    "compatibility",
    "artifact",
    "digest",
    "signature",
    "publisher",
    "dependencies",
    "conflicts",
    "members",
)
SUITE_MEMBER_FIELDS = ("version", "digest", "optional")


def _catalog_suite_component(suite, apps):
    """One suite of a v4 catalogue (#1148): a component with its own signed ``.sksuite``.

    ``apps`` maps ``(component_id, version, channel)`` of the catalogue's app entries to the
    entry. Every member must be one of them, at the suite version, with the digest the suite
    pins and the suite's publisher.
    """
    _object(suite, SUITE_COMPONENT_FIELDS, SUITE_COMPONENT_FIELDS)
    if suite["kind"] != limits.SUITE_KIND:
        _fail("Invalid catalog suite kind.")
    _stable_id(suite["suite_id"])
    _stable_id(suite["channel"])
    _stable_id(suite["publisher"])
    if _version(suite["version"]) != suite["version"]:
        _fail("Suite version must be normalized.")
    _string(suite["name"], 200)
    for name, maximum in (("description", 4096), ("notes", 10000)):
        if not isinstance(suite[name], str) or len(suite[name]) > maximum or "\x00" in suite[name]:
            _fail("Invalid suite text.")
    compatibility = _object(suite["compatibility"], ("skeleton", "python"), ("skeleton", "python"))
    for spec in compatibility.values():
        _specifier(spec)
    _catalog_artifact(suite)
    for relation in ("dependencies", "conflicts"):
        if not isinstance(suite[relation], dict):
            _fail("Invalid catalog dependency ranges.")
        for identity, spec in suite[relation].items():
            _stable_id(identity)
            _specifier(spec)
    members = suite["members"]
    if not isinstance(members, dict) or not 1 <= len(members) <= limits.MAX_SUITE_MEMBERS:
        _fail("Invalid suite members.")
    if all(member.get("optional") is True for member in members.values() if isinstance(member, dict)):
        _fail("A suite has at least one required member.")
    for app_id, member in members.items():
        _stable_id(app_id)
        _object(member, SUITE_MEMBER_FIELDS, SUITE_MEMBER_FIELDS)
        if member["version"] != suite["version"] or type(member["optional"]) is not bool:
            _fail("Suite members carry the suite version.")
        entry = apps.get((app_id, member["version"], suite["channel"]))
        if entry is None:
            _fail("Suite member is not an app release of this catalog.")
        if entry["digest"] != member["digest"]:
            _fail("Suite member digest differs from the catalog entry.")
        if entry["publisher"] != suite["publisher"]:
            _fail("Suite member is published by another publisher.")


def _catalog_suites(value):
    """The suites of a v3 or v4 catalogue; v1 and v2 never carry the key (#1088, #1148)."""
    if value["catalog_version"] < limits.SUITES_CATALOG_VERSION:
        if "suites" in value:
            _fail("Only a v3 or v4 catalog declares suites.")
        return
    suites = value.get("suites")
    if not isinstance(suites, list) or len(suites) > limits.MAX_SUITES:
        _fail("Invalid catalog suites.")
    apps = {(e["component_id"], e["version"], e["channel"]): e for e in value["entries"] if e["kind"] == "app"}
    components = {entry["component_id"] for entry in value["entries"]} | {"django-skeleton"}
    seen = set()
    for suite in suites:
        if value["catalog_version"] >= limits.SUITE_COMPONENTS_CATALOG_VERSION:
            _catalog_suite_component(suite, apps)
        else:
            _catalog_suite(suite, apps)
        if suite["suite_id"] in components:
            _fail("Suite id collides with a component id.")
        identity = (suite["suite_id"], suite["version"], suite["channel"])
        if identity in seen:
            _fail("Duplicate catalog suite identity.")
        seen.add(identity)


def _catalog(value):
    required = ("catalog_version", "publisher", "generation", "expires_at", "entries")
    with_suites = isinstance(value, dict) and value.get("catalog_version") in (
        limits.SUITES_CATALOG_VERSION,
        limits.SUITE_COMPONENTS_CATALOG_VERSION,
    )
    _object(value, (*required, "suites"), (*required, "suites") if with_suites else required)
    if (
        type(value["catalog_version"]) is not int
        or value["catalog_version"] not in CATALOG_VERSIONS
        or type(value["generation"]) is not int
        or value["generation"] < 1
    ):
        _fail("Invalid catalog format/generation.")
    _stable_id(value["publisher"])
    _timestamp(value["expires_at"])
    if not isinstance(value["entries"], list) or len(value["entries"]) > limits.MAX_MEMBERS:
        _fail("Invalid release catalog entries.")
    identities = set()
    for entry in value["entries"]:
        _catalog_entry(entry, value["catalog_version"])
        identity = (entry["component_id"], entry["version"], entry["channel"])
        if identity in identities:
            _fail("Duplicate catalog release identity.")
        identities.add(identity)
    _catalog_suites(value)
    return value


def build_catalog(entries, output_path, private_key_path, *, publisher, generation, expires_at, suites=()):
    """Sign and write a catalogue: v4 with signed suites, v3 with the former suites, otherwise v2.

    Agents refuse an index version they do not know, so an index without suites stays v2 and
    keeps serving them unchanged (#1088). A v4 suite has its own ``.sksuite`` (#1148); a v3
    suite is only republished from a previous index, and never beside a v4 one.
    """
    suites = list(suites)
    signed = [suite for suite in suites if isinstance(suite, dict) and "artifact" in suite]
    if signed and len(signed) != len(suites):
        _fail(
            "A suite without its signed package cannot be republished beside a signed one; build it with build-suite."
        )
    version = limits.SUITE_COMPONENTS_CATALOG_VERSION if signed else limits.SUITES_CATALOG_VERSION if suites else 2
    body = {
        "catalog_version": version,
        "publisher": publisher,
        "generation": generation,
        "expires_at": expires_at,
        "entries": entries,
    }
    if suites:
        body["suites"] = suites
    catalog = _catalog(body)
    if _timestamp(expires_at) <= datetime.now(UTC):
        _fail("Cannot publish an already expired catalog.")
    signature = b64encode(_private_key(private_key_path).sign(canonical_json(catalog))).decode("ascii")
    output = Path(output_path)
    with output.open("xb") as handle:
        handle.write(canonical_json({"catalog": catalog, "signature": signature}))
    return output


def validate_catalog(
    path_or_dict, trust_store, *, minimum_generation=0, channels=("stable",), now=None, allow_expired=False
):
    """Verified catalogue body; ``allow_expired`` only for republishing it (#494), never to install."""
    if isinstance(path_or_dict, dict):
        envelope = path_or_dict
    else:
        path = Path(path_or_dict)
        if path.stat().st_size > limits.MAX_METADATA_BYTES:
            _fail("Catalog size limit exceeded.")
        envelope = _json(path.read_bytes())
    _object(envelope, ("catalog", "signature"), ("catalog", "signature"))
    catalog = _catalog(envelope["catalog"])
    _verify(_trusted_key(catalog["publisher"], trust_store), envelope["signature"], canonical_json(catalog))
    if not allow_expired and _timestamp(catalog["expires_at"]) <= (now or datetime.now(UTC)):
        _fail("Release catalog is expired.")
    if catalog["generation"] < minimum_generation:
        _fail("Release catalog generation rollback.")
    return {
        **catalog,
        "entries": [e for e in catalog["entries"] if e["channel"] in channels],
        # Always present for the reader: [] for v1 and v2 (#1088).
        "suites": [s for s in catalog.get("suites", []) if s["channel"] in channels],
    }


def catalog_entry(package, *, artifact, channel="stable", notes=""):
    if not isinstance(package, VerifiedPackage) or package._public_key is None:
        _fail("Catalog requires trusted verified packages.")
    fresh = artifacts.validate_package(package.path, {package.manifest["publisher"]: package._public_key})
    if fresh.digest != package.digest or fresh.manifest != package.manifest:
        _fail("Catalog artifact changed after verification.")
    with zipfile.ZipFile(io.BytesIO(fresh._snapshot)) as archive:
        signature = read_member(archive, archive.getinfo("manifest.sig"), limits.MAX_METADATA_BYTES).decode("ascii")
    m = fresh.manifest
    return {
        "component_id": m.get("app_id", m.get("component_id")),
        "kind": m["kind"],
        "version": m["version"],
        "channel": channel,
        "compatibility": m["compatibility"],
        "artifact": artifact,
        "digest": package.digest,
        "signature": signature,
        "publisher": m["publisher"],
        "notes": notes or m.get("release_notes", ""),
        "migrations": m["migrations"],
        "dependencies": m["dependencies"],
        "conflicts": m.get("conflicts", {}),
    }


def release_catalog_entry(release, *, artifact, channel="stable", notes=""):
    """Catalogue entry of the core for a verified release package (#494).

    For whoever reads the index, the release package is the core of that version: the identity
    and signature are the release package's, the contract (compatibility, migrations,
    dependencies) is the embedded core's.
    """
    if not isinstance(release, VerifiedRelease) or release._public_key is None:
        _fail("Catalog requires trusted verified packages.")
    fresh = validate_release(release.path, {release.manifest["publisher"]: release._public_key})
    if fresh.digest != release.digest or fresh.manifest != release.manifest:
        _fail("Catalog artifact changed after verification.")
    with zipfile.ZipFile(io.BytesIO(fresh._snapshot)) as archive:
        signature = read_member(archive, archive.getinfo("manifest.sig"), limits.MAX_METADATA_BYTES).decode("ascii")
    m, core = fresh.manifest, fresh.core_manifest
    return {
        "component_id": "django-skeleton",
        "kind": "core",
        "version": m["version"],
        "channel": channel,
        "compatibility": core["compatibility"],
        "artifact": artifact,
        "digest": fresh.digest,
        "signature": signature,
        "publisher": m["publisher"],
        "notes": notes or m.get("release_notes", ""),
        "migrations": core["migrations"],
        "dependencies": core["dependencies"],
        "conflicts": core.get("conflicts", {}),
    }


def suite_catalog_entry(verified, *, artifact, channel="stable", notes=""):
    """The v4 catalogue entry of a verified ``.sksuite`` (#1148): the suite as a component."""
    if not isinstance(verified, VerifiedSuite) or verified._public_key is None:
        _fail("Catalog requires trusted verified packages.")
    fresh = validate_suite_package(verified.path, {verified.manifest["publisher"]: verified._public_key})
    if fresh.digest != verified.digest or fresh.manifest != verified.manifest:
        _fail("Catalog artifact changed after verification.")
    with zipfile.ZipFile(io.BytesIO(fresh._snapshot)) as archive:
        signature = read_member(archive, archive.getinfo("manifest.sig"), limits.MAX_METADATA_BYTES).decode("ascii")
    suite = fresh.suite
    return {
        "suite_id": suite["suite_id"],
        "kind": limits.SUITE_KIND,
        "version": suite["version"],
        "channel": channel,
        "name": suite["name"],
        "description": suite["description"],
        "notes": notes or suite.get("release_notes", ""),
        "compatibility": suite["compatibility"],
        "artifact": artifact,
        "digest": fresh.digest,
        "signature": signature,
        "publisher": suite["publisher"],
        "dependencies": suite["dependencies"],
        "conflicts": suite["conflicts"],
        "members": {
            app_id: {"version": member["version"], "digest": member["sha256"], "optional": member["optional"]}
            for app_id, member in fresh.members.items()
        },
    }
