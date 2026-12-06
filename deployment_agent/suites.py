"""Suites installed as one unit (#1140): the ``suites`` section of the inventory and its members.

A plan touches a suite only through a **directive**: ``{"suite_id", "artifact", "optional",
"keep"}`` installs or updates it from its verified ``.sksuite`` (the members it pins must be in
the target at the pinned version and digest), ``{"suite_id", "remove": true}`` takes it out with
every member. A member package, a member removal or a member update without the directive of
its suite is refused with ``suite_member``: the CLI, the upload and the catalogue all pass here.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any
from zipfile import BadZipFile, ZipFile

from packaging.version import InvalidVersion, Version

from skeleton_protocol.contract import ENVELOPE
from skeleton_protocol.errors import PackageError
from skeleton_protocol.suite_package import validate_suite_package

from .storage import AgentError
from .types import JSON

if TYPE_CHECKING:
    from skeleton_protocol.suite_package import VerifiedSuite

    from .config import Config
    from .storage import Store

DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_SUITE_DIRECTIVES = 16
MAX_SUITE_CHOICES = 64
DIRECTIVE_FIELDS = frozenset({"suite_id", "artifact", "optional", "keep"})


def suite_package(store: "Store", config: "Config", artifact: str) -> "VerifiedSuite | None":
    """The kept ``.sksuite`` ``artifact`` verified again, or None when the upload is not a suite."""
    from .publishers import require_kind, trust_store

    path = store.path("uploads", artifact)
    try:
        with ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
    except (OSError, KeyError, ValueError, BadZipFile):
        return None
    if not isinstance(manifest, dict) or "suite_package_format" not in manifest:
        return None
    try:
        package = validate_suite_package(path, trust_store(store.root, config), contract=ENVELOPE)
    except PackageError:
        raise AgentError("suite_signature_invalid", 409) from None
    require_kind(config, package.manifest)
    return package


def _names(value: object) -> list[str]:
    if value is None:
        return []
    if (
        not isinstance(value, list)
        or len(value) > MAX_SUITE_CHOICES
        or not all(isinstance(item, str) and 0 < len(item) <= 128 for item in value)
        or len(value) != len(set(value))
    ):
        raise AgentError("invalid_suite_plan")
    return sorted(value)


def directives(value: object) -> list[JSON]:
    """The closed shape of the suite directives of a plan; [] when it has none."""
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_SUITE_DIRECTIVES:
        raise AgentError("invalid_suite_plan")
    result: list[JSON] = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("suite_id"), str) or not item["suite_id"]:
            raise AgentError("invalid_suite_plan")
        if item.get("remove") is True and set(item) == {"suite_id", "remove"}:
            result.append({"suite_id": item["suite_id"], "remove": True})
            continue
        if not set(item) <= DIRECTIVE_FIELDS or not isinstance(item.get("artifact"), str):
            raise AgentError("invalid_suite_plan")
        if not DIGEST.fullmatch(item["artifact"]):
            raise AgentError("invalid_suite_plan")
        result.append(
            {
                "suite_id": item["suite_id"],
                "artifact": item["artifact"],
                "optional": _names(item.get("optional")),
                "keep": _names(item.get("keep")),
            }
        )
    if len({item["suite_id"] for item in result}) != len(result):
        raise AgentError("invalid_suite_plan")
    return result


def member_refusal(suite_id: str, component: str, suites: Mapping[str, JSON]) -> AgentError:
    """``suite_member``: the component moves only with its suite (#1140)."""
    name = (suites.get(suite_id) or {}).get("name") or suite_id
    return AgentError("suite_member", 409, details={"suite_id": suite_id, "name": name, "component": component})


def apply_suites(
    store: "Store",
    config: "Config",
    inventory: JSON,
    entries: JSON,
    plan: Sequence[JSON],
    removals: Iterable[str],
    changed: Iterable[str],
) -> JSON:
    """The ``suites`` section once the plan applies; marks each member entry with ``suite_id``.

    ``entries`` (app_id -> inventory entry) already carry the plan's packages and removals.
    """
    from .digest_overrides import lookup

    suites: JSON = {key: dict(value) for key, value in (inventory.get("suites") or {}).items()}
    covered = {item["suite_id"] for item in plan}
    removed = set(removals)
    before = {entry["manifest"]["app_id"]: entry.get("suite_id") for entry in inventory.get("apps", [])}
    for app_id in sorted(set(changed) & set(entries)):
        suite_id = entries[app_id]["manifest"].get("suite") or before.get(app_id)
        if suite_id and suite_id not in covered:
            raise member_refusal(suite_id, app_id, suites)
    for app_id in sorted(removed):
        suite_id = (entries.get(app_id) or {}).get("suite_id")
        if suite_id and suite_id not in covered:
            raise member_refusal(suite_id, app_id, suites)
    for item in plan:
        suite_id = item["suite_id"]
        if item.get("remove"):
            if suites.pop(suite_id, None) is None:
                raise AgentError("suite_not_installed", 409, details={"suite_id": suite_id})
            for app_id, entry in entries.items():
                if entry.get("suite_id") != suite_id:
                    continue
                if app_id not in removed:
                    raise AgentError("suite_member_kept", 409, details={"suite_id": suite_id, "component": app_id})
                entry.pop("suite_id")
            continue
        suites[suite_id] = _install(store, config, suites.get(suite_id), entries, item, removed)
        override = lookup(store, item["artifact"])
        if override is not None:
            suites[suite_id]["digest_override"] = override
    return suites


def _install(
    store: "Store", config: "Config", previous: JSON | None, entries: JSON, item: JSON, removed: set[str]
) -> JSON:
    suite_id = item["suite_id"]
    package = suite_package(store, config, item["artifact"])
    if package is None:
        raise AgentError("invalid_suite_plan")
    manifest = package.manifest
    if manifest["suite_id"] != suite_id:
        raise AgentError("suite_identity_conflict", 409)
    if previous is not None and _version(manifest["version"]) < _version(previous["version"]):
        raise AgentError("downgrade_forbidden", 409)
    members = package.members
    optional = set(item.get("optional") or ())
    if not optional <= {app_id for app_id, member in members.items() if member["optional"]}:
        raise AgentError("invalid_suite_plan")
    wanted = {app_id for app_id, member in members.items() if not member["optional"]} | optional
    for app_id in sorted(wanted):
        entry = entries.get(app_id)
        details = {"suite_id": suite_id, "component": app_id}
        if entry is None or entry["state"] != "installed":
            raise AgentError("suite_member_missing", 409, details=details)
        if entry["manifest"].get("suite") != suite_id:
            raise AgentError("suite_member_not_declared", 409, details=details)
        if (
            entry["manifest"]["version"] != members[app_id]["version"]
            or entry.get("digest") != members[app_id]["sha256"]
        ):
            raise AgentError("suite_member_digest_mismatch", 409, details=details)
        entry["suite_id"] = suite_id
    keep = set(item.get("keep") or ())
    leaving = {app_id for app_id, entry in entries.items() if entry.get("suite_id") == suite_id} - wanted
    if not keep <= leaving:
        raise AgentError("invalid_suite_plan")
    for app_id in sorted(leaving):
        if app_id not in removed and app_id not in keep:
            raise AgentError("suite_member_dropped", 409, details={"suite_id": suite_id, "component": app_id})
        entries[app_id].pop("suite_id")
    suite = manifest["suite"]
    record = {
        "version": manifest["version"],
        "digest": item["artifact"],
        "publisher": manifest["publisher"],
        "name": suite["name"],
        # What the core shows and configures (#1149): never a path of the package.
        "description": suite["description"],
        "documentation_root": suite["documentation_root"],
        "configuration": list(suite.get("configuration") or []),
        "compatibility": dict(suite["compatibility"]),
        "dependencies": dict(suite.get("dependencies") or {}),
        "conflicts": dict(suite.get("conflicts") or {}),
        # In the order of the suite manifest, which the core keeps for menus and lists.
        "members": {
            "required": [app_id for app_id, member in members.items() if not member["optional"]],
            "optional": [app_id for app_id, member in members.items() if member["optional"] and app_id in optional],
        },
        "origin": "installed",
    }
    icon = _icon(package)
    if icon:
        record["icon"] = icon
    return record


def _icon(package: "VerifiedSuite") -> str | None:
    """The rebuilt geometry of the suite icon (never its original bytes), checked at upload."""
    from skeleton_protocol.stroke_icons import stroke_icon_markup
    from skeleton_protocol.suite_package import read_suite_package_member

    name = package.suite.get("icon")
    if not name:
        return None
    try:
        return stroke_icon_markup(read_suite_package_member(package, name))
    except (PackageError, ValueError):
        raise AgentError("suite_signature_invalid", 409) from None


def _version(value: str) -> Version:
    try:
        return Version(value)
    except InvalidVersion:
        raise AgentError("invalid_suite_plan") from None


def preview_suites(
    store: "Store",
    config: "Config",
    inventory: JSON,
    packages: Sequence[tuple[str, JSON]],
    removals: Sequence[str],
    plan: Sequence[JSON],
) -> JSON:
    """The verdict of ``apply_suites`` before any copy: the target ``suites`` or its refusal."""
    entries = {entry["manifest"]["app_id"]: dict(entry) for entry in inventory.get("apps", [])}
    changed = set()
    for artifact, manifest in packages:
        if manifest["kind"] != "app":
            continue
        entries[manifest["app_id"]] = {"manifest": manifest, "digest": artifact, "state": "installed"}
        changed.add(manifest["app_id"])
    for app_id in removals:
        if app_id in entries:
            entries[app_id]["state"] = "schema_retained"
    return apply_suites(store, config, inventory, entries, plan, removals, changed)


def suite_relations(suites: Mapping[str, Any]) -> dict[str, JSON]:
    """``{suite_id: {version, dependencies, conflicts}}`` for the dependency resolution."""
    return {
        suite_id: {
            "version": record["version"],
            "dependencies": record.get("dependencies") or {},
            "conflicts": record.get("conflicts") or {},
        }
        for suite_id, record in suites.items()
    }
