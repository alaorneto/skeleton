"""The stable envelope of package and suite manifests (#1152).

The envelope is the part of a manifest that every release has read the same way: identity,
version, publisher, compatibility, relations, migrations, lifecycle, the signed file inventory
and the wheels. Its rules here are the same ones the core applies, in the same order and with
the same messages: :mod:`skeleton.system.packaging.manifest` and ``suite`` call these
functions and add the closed, version-specific parts (runtime, presentation, configuration).

The envelope keeps the fields it does not know as they are. A reader of the envelope (the
deployment agent) checks the signature and these fields, and leaves the rest to the full
validation of the release that defines it (``plan-check``, #1144). Within a major of this
library a change is only additive: a new optional field, never a new meaning for an old one.
"""

import json
import re
from pathlib import Path

from packaging.markers import InvalidMarker, Marker
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

from . import limits
from .errors import PackageError, _fail
from .limits import (
    BUNDLED_KIND,
    BUNDLED_KINDS,
    BUNDLED_LABEL_PREFIX,
    BUNDLED_LIBRARY_KIND,
    BUNDLED_PACKAGE,
    RESERVED_NAMES,
    SHA256,
    SUITES_CORE_MINIMUM,
)
from .primitives import (
    _compatibility,
    _core_floor_at_least,
    _identifier,
    _object,
    _path,
    _python_version,
    _specifier,
    _stable_id,
    _string,
    _version,
    canonical_json,
)
from .versioning import version_satisfies

APPLICATION_KINDS = ("app", BUNDLED_KIND, BUNDLED_LIBRARY_KIND)
MANIFEST_VERSIONS = (1, 2)
ENVELOPE_REQUIRED = frozenset(
    {
        "manifest_version",
        "kind",
        "name",
        "description",
        "version",
        "publisher",
        "compatibility",
        "dependencies",
        "migrations",
        "files",
        "python_dependencies",
        "lifecycle",
    }
)
APPLICATION_IDENTITY = ("app_id", "app_label", "package_name", "app_config", "runtime")


def validate_header(m):
    """Format, kind and the scalar identity of any manifest, on the canonical copy ``m``."""
    if (
        type(m["manifest_version"]) is not int
        or m["manifest_version"] not in MANIFEST_VERSIONS
        or m["kind"] not in ("app", "core", *BUNDLED_KINDS)
    ):
        _fail("Unsupported manifest format.")
    _string(m["name"], 200)
    _string(m["description"])
    _stable_id(m["publisher"])
    m["version"] = _version(m["version"])
    m["compatibility"] = _compatibility(m["compatibility"])
    return m


def validate_application_identity(m):
    """Label, package and AppConfig namespace of an app; returns (label, prefix, bundled)."""
    bundled = m["kind"] in BUNDLED_KINDS
    if set(APPLICATION_IDENTITY) - set(m) or "component_id" in m:
        _fail("Application identity/runtime is required.")
    _stable_id(m["app_id"])
    label, package = _identifier(m["app_label"]), _identifier(m["package_name"])
    if label.startswith("sk_") or label in RESERVED_NAMES or package in RESERVED_NAMES:
        _fail("Reserved core namespace.")
    # skeleton_* belongs to the first-party apps shipped inside the core wheel (#66).
    if label.startswith(BUNDLED_LABEL_PREFIX) != bundled:
        _fail("The skeleton_ label prefix is reserved to first-party apps of the core.")
    if bundled and (m["files"] or m["python_dependencies"]):
        _fail("First-party apps ship inside the core wheel, without files or wheels of their own.")
    prefix = f"{BUNDLED_PACKAGE}.{package}." if bundled else f"applications.{package}."
    if not isinstance(m["app_config"], str) or not re.fullmatch(
        re.escape(prefix) + r"apps\.[A-Za-z][A-Za-z0-9_]*", m["app_config"]
    ):
        _fail("AppConfig must belong to the managed application namespace.")
    validate_suite_membership(m)
    return label, prefix, bundled


def validate_suite_membership(m):
    """``suite`` (#1147): the suite the app belongs to, installed only through it.

    A first-party app ships inside the core wheel and never belongs to a suite. The suite lists
    the app among its members too, so a standalone app is never taken for a member.
    """
    if "suite" not in m:
        return
    if m["kind"] != "app":
        _fail("Only a third-party app (kind app) can belong to a suite.")
    _stable_id(m["suite"])
    if m["suite"] == m["app_id"]:
        _fail("An app cannot be its own suite.")
    if not _core_floor_at_least(m["compatibility"]["skeleton"], SUITES_CORE_MINIMUM):
        _fail("suite requires a core minimum of " + SUITES_CORE_MINIMUM + ".")


def validate_core_identity(m):
    if m.get("component_id") != "django-skeleton" or any(
        k in m for k in ("app_id", "app_label", "package_name", "app_config", "runtime", "suite")
    ):
        _fail("Invalid core component identity.")


def validate_relations(m):
    identity = m.get("app_id", m.get("component_id"))
    if not isinstance(m["dependencies"], dict):
        _fail("Dependencies require an app-ID/version-range mapping.")
    for dependency, spec in m["dependencies"].items():
        _stable_id(dependency)
        if dependency == identity:
            _fail("Self dependency.")
        if m["kind"] in APPLICATION_KINDS and dependency == "django-skeleton":
            _fail("Applications declare the core range in compatibility.skeleton, not dependencies.")
        _specifier(spec)
    conflicts = m.get("conflicts", {})
    if not isinstance(conflicts, dict):
        _fail("Conflicts require an app-ID/version-range mapping.")
    for dependency, spec in conflicts.items():
        _stable_id(dependency)
        _specifier(spec)


def validate_migrations(m):
    """The manifest migrations block. The catalogue keeps its own check and messages (_catalog)."""
    migrations = _object(m["migrations"], ("leaves", "from_versions", "labels"), ("leaves", "from_versions"))
    if not isinstance(migrations["leaves"], list) or len(set(migrations["leaves"])) != len(migrations["leaves"]):
        _fail("Migration leaves must be unique names.")
    for leaf in migrations["leaves"]:
        if not isinstance(leaf, str) or not re.fullmatch(r"[A-Za-z0-9_]+", leaf):
            _fail("Invalid migration leaf.")
    _specifier(migrations["from_versions"])
    if "labels" in migrations:
        if not isinstance(migrations["labels"], list) or len(set(migrations["labels"])) != len(migrations["labels"]):
            _fail("Invalid migration labels.")
        for label in migrations["labels"]:
            _identifier(label)
        if m["kind"] in APPLICATION_KINDS and migrations["labels"] != [m["app_label"]]:
            _fail("Application migrations must use its own label.")


def validate_core_sources(m):
    """A core release is installed over its own line at least: its ranges contain its version (#650).

    Only the syntax of a range is checked elsewhere, so an empty range such as ``>=0.5.0,<=0.3.0``
    would be signed and published. Applications keep their own policy.
    """
    if m["kind"] != "core":
        return
    ranges = {
        "migrations.from_versions": m["migrations"]["from_versions"],
        "compatibility.skeleton": m["compatibility"]["skeleton"],
    }
    for name, spec in ranges.items():
        if not version_satisfies(m["version"], spec):
            _fail(f"Core {name} must contain the core version.")


def validate_lifecycle(m):
    lifecycle = _object(
        m["lifecycle"], ("data_retention", "maintenance", "backup"), ("data_retention", "maintenance", "backup")
    )
    if (
        lifecycle["data_retention"] != "retain"
        or lifecycle["maintenance"] is not True
        or lifecycle["backup"] is not True
    ):
        _fail("Release requires maintenance, backup and retained data.")


def _validate_file(m, item, seen):
    _object(item, ("path", "size", "sha256", "role"), ("path", "size", "sha256", "role"))
    path = _path(item["path"])
    allowed_roots = ("app/", "wheels/") if m["kind"] == "app" else ("wheels/",)
    if not path.startswith(allowed_roots) or path.casefold() in seen:
        _fail("Unowned or duplicate file inventory path.")
    if path in ("app/manifest.json", "app/manifest.sig"):
        _fail("Canonical manifest/signature are installer-owned, not payload files.")
    if m["kind"] == "app" and path.startswith(("app/templates/", "app/static/")):
        prefix = "/".join(path.split("/")[:2]) + "/" + m["app_label"] + "/"
        if not path.startswith(prefix):
            _fail("Static/template files must belong to the app label namespace.")
    seen.add(path.casefold())
    if (
        type(item["size"]) is not int
        or not 0 <= item["size"] <= limits.MAX_FILE_BYTES
        or not isinstance(item["sha256"], str)
        or not SHA256.fullmatch(item["sha256"])
    ):
        _fail("Invalid file size/hash.")
    roles = (
        ("code", "migration", "template", "static", "documentation", "data") if path.startswith("app/") else ("wheel",)
    )
    if item["role"] not in roles:
        _fail("Invalid file role.")


def validate_files(m):
    if not isinstance(m["files"], list) or len(m["files"]) > limits.MAX_MEMBERS - 2:
        _fail("Invalid file inventory.")
    seen = set()
    for item in m["files"]:
        _validate_file(m, item, seen)


def _validate_python_dependency(m, dependency, wheel_paths, wheel_names):
    _object(dependency, ("name", "version", "wheel", "sha256", "marker"), ("name", "version", "wheel", "sha256"))
    path = _path(dependency["wheel"])
    if not path.startswith("wheels/") or "/" in path[7:] or not path.endswith(".whl") or path in wheel_paths:
        _fail("Only individually declared wheels are supported.")
    try:
        name, version, _, _ = parse_wheel_filename(Path(path).name)
    except Exception as exc:
        raise PackageError("Invalid wheel filename.") from exc
    if (
        canonicalize_name(_string(dependency["name"])) != name
        or version != _python_version(dependency["version"])
        or name in wheel_names
    ):
        _fail("Wheel identity or version mismatch.")
    if "marker" in dependency:
        try:
            Marker(dependency["marker"])
        except (InvalidMarker, TypeError) as exc:
            raise PackageError("Invalid wheel marker.") from exc
    wheel_paths.add(path)
    wheel_names.add(name)
    item = next((i for i in m["files"] if i["path"] == path), None)
    if item is None or item["sha256"] != dependency["sha256"]:
        _fail("Wheel inventory/hash mismatch.")
    if m["kind"] == "core" and name == "django-skeleton":
        if Version(dependency["version"]) != Version(m["version"]) or "marker" in dependency:
            _fail("Core manifest version must match its unconditional core wheel.")


def validate_python_dependencies(m):
    if not isinstance(m["python_dependencies"], list):
        _fail("Python dependencies require a wheel list.")
    wheel_paths = set()
    wheel_names = set()
    for dependency in m["python_dependencies"]:
        _validate_python_dependency(m, dependency, wheel_paths, wheel_names)
    if {i["path"] for i in m["files"] if i["path"].startswith("wheels/")} != wheel_paths:
        _fail("Unlisted wheel dependency.")
    if m["kind"] == "core" and "django-skeleton" not in wheel_names and m["files"]:
        _fail("Core artifact requires its core wheel.")


def _validate_envelope(value):
    if not isinstance(value, dict) or ENVELOPE_REQUIRED - set(value):
        _fail("Manifest fields are invalid or missing.")
    m = validate_header(json.loads(canonical_json(value)))
    if m["kind"] in APPLICATION_KINDS:
        validate_application_identity(m)
        if not isinstance(m["runtime"], dict):
            _fail("Application identity/runtime is required.")
    else:
        validate_core_identity(m)
    validate_relations(m)
    validate_migrations(m)
    validate_core_sources(m)
    validate_lifecycle(m)
    validate_files(m)
    validate_python_dependencies(m)
    return m


def validate_envelope(value):
    """The canonical copy of a package manifest checked on its envelope; other fields are kept."""
    try:
        return _validate_envelope(value)
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("Invalid manifest field type or value.") from exc


# Suite manifests (#1147): the same split. The core adds the closed set of fields and the
# configuration of the suite (``skeleton.system.packaging.suite``).

SUITE_FILE = "suite.json"
SUITE_REQUIRED = (
    "manifest_version",
    "kind",
    "suite_id",
    "name",
    "description",
    "version",
    "publisher",
    "compatibility",
    "members",
    "dependencies",
    "documentation_root",
)
MAX_SUITE_TEXT = 4096
SUITE_COMPATIBILITY = ("skeleton", "python")


def all_members(suite):
    """Required members first, then optional ones, in the order the manifest lists them."""
    return [*suite["members"]["required"], *suite["members"]["optional"]]


def suite_members(value):
    """``{"required": [...], "optional": [...]}``: distinct app ids, at least one required."""
    _object(value, ("required", "optional"), ("required", "optional"))
    required, optional = value["required"], value["optional"]
    for group in (required, optional):
        if not isinstance(group, list) or not all(isinstance(member, str) for member in group):
            _fail("Suite members.required and members.optional must be lists of app ids.")
        for member in group:
            _stable_id(member)
        if len(group) != len(set(group)):
            _fail("A suite member is listed twice.")
    if not required:
        _fail("A suite needs at least one required member.")
    if set(required) & set(optional):
        _fail("A suite member is either required or optional, never both.")
    if len(required) + len(optional) > limits.MAX_SUITE_MEMBERS:
        _fail(f"A suite has at most {limits.MAX_SUITE_MEMBERS} members.")
    return {"required": list(required), "optional": list(optional)}


def suite_relations(value, name, suite_id, members):
    """``dependencies`` and ``conflicts``: other suites or apps outside the suite, by range."""
    if not isinstance(value, dict):
        _fail(f"Suite {name} require an id/version-range mapping.")
    for identity, spec in value.items():
        _stable_id(identity)
        if identity == suite_id or identity in members:
            _fail(f"Suite {name} name other suites or apps outside the suite.")
        if identity == "django-skeleton":
            _fail("A suite declares the core range in compatibility.skeleton, not in its relations.")
        _specifier(spec)
    return dict(value)


def suite_icon(value):
    _path(value)
    if not value.endswith(".svg") or value.split("/")[0] in {"migrations", "templates", "wheels"}:
        _fail("Suite icon must be an .svg file of the suite, outside migrations, templates or wheels.")
    return value


def suite_envelope(value):
    """Identity, members, relations, documentation and icon of a suite, as the core checks them.

    Returns the checked fields; the caller decides what happens to the others.
    """
    if (
        type(value["manifest_version"]) is not int
        or value["manifest_version"] not in limits.SUITE_MANIFEST_VERSIONS
        or value["kind"] != limits.SUITE_KIND
    ):
        _fail('Unsupported suite manifest format: manifest_version 1 and kind "suite".')
    suite = {
        "manifest_version": value["manifest_version"],
        "kind": value["kind"],
        "suite_id": _stable_id(value["suite_id"]),
        "name": _string(value["name"], 200),
        "description": value["description"],
        "version": _version(value["version"]),
        "publisher": _stable_id(value["publisher"]),
    }
    if not suite["name"].strip():
        _fail("Suite name must be 1-200 characters.")
    if not isinstance(suite["description"], str) or len(suite["description"]) > MAX_SUITE_TEXT:
        _fail("Invalid suite description.")
    compatibility = _object(value["compatibility"], SUITE_COMPATIBILITY, SUITE_COMPATIBILITY)
    suite["compatibility"] = {key: _specifier(compatibility[key]) for key in SUITE_COMPATIBILITY}
    if not _core_floor_at_least(suite["compatibility"]["skeleton"], limits.SUITES_CORE_MINIMUM):
        _fail("A suite requires a core minimum of " + limits.SUITES_CORE_MINIMUM + ".")
    suite["members"] = suite_members(value["members"])
    if suite["suite_id"] in all_members(suite):
        _fail("The suite id cannot be the app_id of one of its members.")
    members = set(all_members(suite))
    suite["dependencies"] = suite_relations(value["dependencies"], "dependencies", suite["suite_id"], members)
    suite["conflicts"] = suite_relations(value.get("conflicts", {}), "conflicts", suite["suite_id"], members)
    if set(suite["dependencies"]) & set(suite["conflicts"]):
        _fail("A suite cannot depend on and conflict with the same component.")
    suite["documentation_root"] = _path(value["documentation_root"])
    if "icon" in value:
        suite["icon"] = suite_icon(value["icon"])
    return suite


def validate_suite_envelope(value):
    """A suite manifest checked on its envelope; the fields it does not check are kept as they are."""
    try:
        if not isinstance(value, dict) or set(SUITE_REQUIRED) - set(value):
            _fail("Suite manifest fields are invalid or missing.")
        checked = suite_envelope(value)
        if "release_notes" in value:
            checked["release_notes"] = _string(value["release_notes"])
        return {**json.loads(canonical_json(value)), **checked}
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("Invalid suite manifest field type or value.") from exc
