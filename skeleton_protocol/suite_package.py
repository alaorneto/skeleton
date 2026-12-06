"""The signed suite package (``.sksuite``, #1148): the suite manifest and the digests of its members.

A ``.sksuite`` is a zip like a ``.skapp``: ``manifest.json`` (canonical JSON), ``manifest.sig``
(Ed25519 of the publisher over those bytes) and the files the manifest inventories, which are
the suite's documentation (``documentation_root``) and icon. It never carries the members'
packages: it pins each one by the SHA-256 of its ``.skapp``, so the signature of the suite
covers exactly the members that were published, inside or outside an index (manual upload,
inventory, audit).

``manifest.json``::

    {"suite_package_format": 1, "kind": "suite", "suite_id", "version", "publisher",
     "suite": <the suite manifest>,
     "members": [{"app_id", "version", "sha256", "size", "optional"}, ...],
     "files": [{"path", "size", "sha256", "role"}, ...], "build"?}

Nothing here imports Django: the protocol library of the agent reads this format too.
"""

import hashlib
import io
import stat
import zipfile
from base64 import b64decode
from dataclasses import dataclass, field
from pathlib import Path

from . import limits, zipio
from .contract import current
from .envelope import SUITE_FILE, all_members  # noqa: F401 - SUITE_FILE: part of the format
from .errors import PackageError, _fail
from .primitives import _json, _object, _path, _stable_id, _string, _version, canonical_json
from .signing import _trusted_key, _verify
from .stroke_icons import StrokeIconError, stroke_icon_markup
from .zipio import read_member, zip_members

SUITE_PACKAGE_FORMATS = (1,)
SUITE_PACKAGE_EXTENSION = ".sksuite"
PACKAGE_FIELDS = ("suite_package_format", "kind", "suite_id", "version", "publisher", "suite", "members", "files")
PACKAGE_OPTIONAL = ("build",)
MEMBER_FIELDS = ("app_id", "version", "sha256", "size", "optional")
FILE_ROLES = ("documentation", "icon")
MAX_SUITE_FILES = 256
MAX_SUITE_FILE_BYTES = 4 * 1024 * 1024
MAX_SUITE_PACKAGE_BYTES = 32 * 1024 * 1024
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
ZIP_MODE = (stat.S_IFREG | 0o644) << 16


@dataclass(frozen=True)
class VerifiedSuite:
    """A verified ``.sksuite``: its package manifest, the suite manifest inside it and its digest."""

    manifest: dict
    digest: str
    path: Path
    _public_key: object = field(default=None, repr=False, compare=False)
    _snapshot: bytes = field(default=None, repr=False, compare=False)

    @property
    def suite(self):
        return self.manifest["suite"]

    @property
    def members(self):
        """app_id -> ``{version, sha256, size, optional}``."""
        return {item["app_id"]: {k: v for k, v in item.items() if k != "app_id"} for item in self.manifest["members"]}


def _members(value, suite):
    if not isinstance(value, list):
        _fail("Suite package members must be a list.")
    expected = all_members(suite)
    optional = set(suite["members"]["optional"])
    if [item.get("app_id") if isinstance(item, dict) else None for item in value] != expected:
        _fail("Suite package members must be exactly the suite's members, in its order.")
    for item in value:
        _object(item, MEMBER_FIELDS, MEMBER_FIELDS)
        _stable_id(item["app_id"])
        if item["version"] != suite["version"]:
            _fail("Every member of a suite package carries the suite version.")
        if not isinstance(item["sha256"], str) or not limits.SHA256.fullmatch(item["sha256"]):
            _fail("Invalid suite member digest.")
        if type(item["size"]) is not int or not 0 < item["size"] <= limits.MAX_ARCHIVE_BYTES:
            _fail("Invalid suite member size.")
        if item["optional"] is not (item["app_id"] in optional):
            _fail("Suite member optional flag differs from the suite manifest.")
    return value


def _role(path, suite):
    if path == suite.get("icon"):
        return "icon"
    if path.startswith(suite["documentation_root"].rstrip("/") + "/"):
        return "documentation"
    return None


def _files(value, suite):
    if not isinstance(value, list) or len(value) > MAX_SUITE_FILES:
        _fail("Invalid suite package file inventory.")
    seen = set()
    for item in value:
        _object(item, ("path", "size", "sha256", "role"), ("path", "size", "sha256", "role"))
        path = _path(item["path"])
        if path.casefold() in seen or path in ("manifest.json", "manifest.sig"):
            _fail("Duplicate or reserved suite package file.")
        seen.add(path.casefold())
        if item["role"] not in FILE_ROLES or _role(path, suite) != item["role"]:
            _fail("A suite package holds only its documentation and its icon.")
        if type(item["size"]) is not int or not 0 <= item["size"] <= MAX_SUITE_FILE_BYTES:
            _fail("Invalid suite package file size.")
        if not isinstance(item["sha256"], str) or not limits.SHA256.fullmatch(item["sha256"]):
            _fail("Invalid suite package file hash.")
    if "icon" in suite and suite["icon"] not in {item["path"] for item in value}:
        _fail("The suite icon is missing from the package.")
    return value


def validate_suite_package_manifest(value, contract=None):
    """The canonical copy of a ``.sksuite`` manifest."""
    try:
        _object(value, (*PACKAGE_FIELDS, *PACKAGE_OPTIONAL), PACKAGE_FIELDS)
        if (
            type(value["suite_package_format"]) is not int
            or value["suite_package_format"] not in SUITE_PACKAGE_FORMATS
            or value["kind"] != limits.SUITE_KIND
        ):
            _fail("Unsupported suite package format.")
        suite = current(contract).suite(value["suite"])
        if (_stable_id(value["suite_id"]), _version(value["version"]), _stable_id(value["publisher"])) != (
            suite["suite_id"],
            suite["version"],
            suite["publisher"],
        ):
            _fail("Suite package identity differs from its suite manifest.")
        manifest = {
            "suite_package_format": value["suite_package_format"],
            "kind": value["kind"],
            "suite_id": suite["suite_id"],
            "version": suite["version"],
            "publisher": suite["publisher"],
            "suite": suite,
            "members": _members(value["members"], suite),
            "files": _files(value["files"], suite),
        }
        if "build" in value:
            manifest["build"] = _string(value["build"], 200)
        return manifest
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("Invalid suite package manifest field type or value.") from exc


def _signature(archive, files):
    signature = read_member(archive, files["manifest.sig"], 256)
    try:
        if len(b64decode(signature, validate=True)) != 64:
            _fail("Invalid suite package signature encoding.")
    except (ValueError, TypeError) as exc:
        raise PackageError("Invalid suite package signature encoding.") from exc
    return signature


def validate_suite_archive(path, trust_store=None, *, contract=None):
    """Verify a ``.sksuite``; the signature only when ``trust_store`` is given (inspection)."""
    path = Path(path)
    snapshot = zipio.protected_snapshot(path, MAX_SUITE_PACKAGE_BYTES)
    digest = hashlib.sha256(snapshot).hexdigest()
    try:
        with zipfile.ZipFile(io.BytesIO(snapshot)) as archive:
            files = zip_members(archive)
            if not {"manifest.json", "manifest.sig"} <= files.keys():
                _fail("Signed manifest is required.")
            raw = read_member(archive, files["manifest.json"], limits.MAX_METADATA_BYTES)
            manifest = validate_suite_package_manifest(_json(raw), contract)
            if raw != canonical_json(manifest):
                _fail("Suite package manifest must use canonical JSON and normalized versions/ranges.")
            signature = _signature(archive, files)
            key = _trusted_key(manifest["publisher"], trust_store) if trust_store is not None else None
            if key is not None:
                _verify(key, signature, raw)
            inventory = {item["path"]: item for item in manifest["files"]}
            if files.keys() != inventory.keys() | {"manifest.json", "manifest.sig"}:
                _fail("Archive files differ from the complete signed inventory.")
            for name, item in inventory.items():
                data = read_member(archive, files[name], MAX_SUITE_FILE_BYTES)
                if len(data) != item["size"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
                    _fail("Payload hash or size mismatch.")
                if item["role"] == "icon":
                    try:
                        stroke_icon_markup(data)
                    except StrokeIconError as exc:
                        raise PackageError(f"Suite icon is not a valid stroke icon: {exc}") from exc
    except (zipfile.BadZipFile, RuntimeError, OSError, KeyError) as exc:
        raise PackageError("Invalid suite package archive.") from exc
    return VerifiedSuite(manifest, digest, path.absolute(), key, snapshot)


def validate_suite_package(path, trust_store, *, contract=None):
    if trust_store is None:
        _fail("Trusted publisher configuration is required.")
    return validate_suite_archive(path, trust_store, contract=contract)


def inspect_suite_package(path, trust_store=None, *, contract=None):
    """What a ``.sksuite`` holds: trust, digest, the suite manifest, the pinned members and the files."""
    verified = validate_suite_archive(path, trust_store, contract=contract)
    return {
        "trusted": trust_store is not None,
        "digest": verified.digest,
        "kind": limits.SUITE_KIND,
        "manifest": verified.manifest,
    }


def read_suite_package_member(verified, name):
    """Bytes of one inventoried file (documentation or icon), from the verified snapshot."""
    if not isinstance(verified, VerifiedSuite) or verified._snapshot is None:
        _fail("Only verified suite packages may be read.")
    inventory = {item["path"]: item for item in verified.manifest["files"]}
    if name not in inventory:
        _fail("Suite package member is not in the signed inventory.")
    with zipfile.ZipFile(io.BytesIO(verified._snapshot)) as archive:
        data = read_member(archive, archive.getinfo(name), MAX_SUITE_FILE_BYTES)
    if hashlib.sha256(data).hexdigest() != inventory[name]["sha256"]:
        _fail("Suite package member changed after verification.")
    return data


def check_member_package(members, suite_id, version, manifest, digest):
    """The problem code of one member package against the suite that pins it, or None.

    ``members`` maps app_id -> ``{sha256, ...}`` (:attr:`VerifiedSuite.members`); ``manifest``
    and ``digest`` are the verified ``.skapp``'s. The codes are distinct so the refusal says
    what differs: ``suite_member_extra`` (not a member), ``suite_member_digest_mismatch`` (other
    bytes than the pinned ones), ``suite_member_not_declared`` (no ``suite`` or another one)
    and ``suite_member_version_mismatch``.
    """
    pinned = members.get(manifest.get("app_id"))
    if pinned is None:
        return "suite_member_extra"
    if digest != pinned["sha256"]:
        return "suite_member_digest_mismatch"
    if manifest.get("suite") != suite_id:
        return "suite_member_not_declared"
    if manifest.get("version") != version:
        return "suite_member_version_mismatch"
    return None
