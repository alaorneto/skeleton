"""Suites of apps developed, versioned and installed together (#1132, #1147).

A suite repository holds ``suite.json`` at its root and one directory per app, each with its
``manifest.json`` (the layout of ``skeleton_startsuite``). ``suite.json`` is the suite manifest,
a closed format of its own (``kind: "suite"``): identity, version, publisher, compatibility,
required and optional members, dependencies and conflicts, documentation, icon and the
configuration fields of the suite. Every member declares ``suite`` in its own manifest and
carries the suite version: the link goes both ways, so a standalone app is never taken for a
member.

:func:`suite_doctor` reports every problem of the suite and of each member at once;
:func:`set_suite_version` moves the suite and every member to a new version, or writes nothing;
:func:`migrate_suite` rewrites the first ``suite.json`` format (#1132) as a manifest. Nothing
here imports Django or the apps' code: the protocol library of the agent reads this format too.
"""

import json
from pathlib import Path

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from skeleton.common.stroke_icons import StrokeIconError, stroke_icon_markup
from skeleton.versioning import version_satisfies

from . import limits
from .errors import PackageError, _fail
from .manifest import _validate_configuration_fields, load_manifest, validate_manifest
from .primitives import _core_floor_at_least, _json, _object, _path, _specifier, _stable_id, _string, _version

SUITE_FILE = "suite.json"
SUITE_FIELDS = (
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
    "conflicts",
    "documentation_root",
    "icon",
    "configuration",
    "release_notes",
)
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
# The first format (#1132): no version, members as a plain list. Read only to migrate it.
LEGACY_SUITE_FIELDS = ("suite_id", "name", "description", "members")
MAX_SUITE_TEXT = 4096
SUITE_COMPATIBILITY = ("skeleton", "python")
LEGACY_MESSAGE = (
    "suite.json is in the first format (#1132), without version, publisher nor required/optional members. "
    "Convert it with: python -m skeleton.system.packages suite-migrate <suite root>."
)


class LegacySuiteFile(PackageError):
    """``suite.json`` in the first format: :func:`migrate_suite` converts it."""


def _members(value):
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


def _relations(value, name, suite_id, members):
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


def _icon(value):
    _path(value)
    if not value.endswith(".svg") or value.split("/")[0] in {"migrations", "templates", "wheels"}:
        _fail("Suite icon must be an .svg file of the suite, outside migrations, templates or wheels.")
    return value


def _configuration(value, skeleton_range):
    """The suite configuration: fields in the format of the apps' ``configuration_fields`` (v2)."""
    if not isinstance(value, list) or len(value) > limits.MAX_SUITE_CONFIGURATION_FIELDS:
        _fail(f"Suite configuration is a list of at most {limits.MAX_SUITE_CONFIGURATION_FIELDS} fields.")
    if any(isinstance(field, dict) and "section_id" in field for field in value):
        _fail("Suite configuration fields have no section_id: the suite has one configuration page.")
    _validate_configuration_fields(
        {"manifest_version": 2, "compatibility": {"skeleton": skeleton_range}}, {"configuration_fields": value}
    )
    return value


def _validate_suite_manifest(value):
    if isinstance(value, dict) and "kind" not in value and set(value) <= set(LEGACY_SUITE_FIELDS):
        raise LegacySuiteFile(LEGACY_MESSAGE)
    _object(value, SUITE_FIELDS, SUITE_REQUIRED)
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
    suite["members"] = _members(value["members"])
    if suite["suite_id"] in all_members(suite):
        _fail("The suite id cannot be the app_id of one of its members.")
    members = set(all_members(suite))
    suite["dependencies"] = _relations(value["dependencies"], "dependencies", suite["suite_id"], members)
    suite["conflicts"] = _relations(value.get("conflicts", {}), "conflicts", suite["suite_id"], members)
    if set(suite["dependencies"]) & set(suite["conflicts"]):
        _fail("A suite cannot depend on and conflict with the same component.")
    suite["documentation_root"] = _path(value["documentation_root"])
    if "icon" in value:
        suite["icon"] = _icon(value["icon"])
    suite["configuration"] = _configuration(value.get("configuration", []), suite["compatibility"]["skeleton"])
    if "release_notes" in value:
        suite["release_notes"] = _string(value["release_notes"])
    return suite


def validate_suite_manifest(value):
    """The canonical copy of a suite manifest; refuses unknown fields and the first format."""
    try:
        return _validate_suite_manifest(value)
    except PackageError:
        raise
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise PackageError("Invalid suite manifest field type or value.") from exc


def all_members(suite):
    """Required members first, then optional ones, in the order the manifest lists them."""
    return [*suite["members"]["required"], *suite["members"]["optional"]]


def suite_icon_markup(root, suite):
    """The rebuilt geometry of the suite icon (never the original bytes), or None without one."""
    if "icon" not in suite:
        return None
    path = Path(root) / suite["icon"]
    try:
        if path.stat().st_size > 64 * 1024:
            _fail("Suite icon is too large.")
        return stroke_icon_markup(path.read_bytes())
    except FileNotFoundError as exc:
        raise PackageError(f"Suite icon {suite['icon']} is missing.") from exc
    except StrokeIconError as exc:
        raise PackageError(f"Suite icon {suite['icon']} is not a valid stroke icon: {exc}") from exc


def read_suite_file(path, *, files=True):
    """The suite manifest at ``path`` (``suite.json``), validated.

    With ``files`` the icon is checked as a stroke icon and the documentation root must exist,
    both relative to the directory of ``suite.json``.
    """
    path = Path(path)
    if path.stat().st_size > limits.MAX_METADATA_BYTES:
        _fail("Suite file size limit exceeded.")
    suite = validate_suite_manifest(_json(path.read_bytes()))
    if files:
        suite_icon_markup(path.parent, suite)
        if not (path.parent / suite["documentation_root"]).is_dir():
            _fail(f"Suite documentation_root {suite['documentation_root']} is not a directory of the suite.")
    return suite


def suite_text(value):
    """``suite.json`` text in the generator's layout (two-space indent, UTF-8, final newline)."""
    return json.dumps({key: value[key] for key in SUITE_FIELDS if key in value}, ensure_ascii=False, indent=2) + "\n"


def write_suite_file(path, value):
    """Validate ``value`` and write it as ``suite.json``."""
    Path(path).write_text(suite_text(validate_suite_manifest(value)), encoding="utf-8")


def suite_apps(root):
    """``(apps, problems)``: app_id -> (directory, manifest) of the apps directly under ``root``.

    An app is a child directory with a ``manifest.json``; hidden directories are skipped.
    """
    apps, problems = {}, []
    for directory in sorted(Path(root).iterdir()):
        if not directory.is_dir() or directory.name.startswith(".") or not (directory / "manifest.json").is_file():
            continue
        try:
            manifest = load_manifest(directory / "manifest.json")
        except (PackageError, OSError, ValueError) as exc:
            problems.append(
                {"code": "suite_app_invalid", "message": f"{directory.name}: {exc}", "path": directory.name}
            )
            continue
        if manifest["kind"] != "app":
            continue
        if manifest["app_id"] in apps:
            problems.append(
                {
                    "code": "suite_app_duplicated",
                    "message": f"{manifest['app_id']} is declared by {apps[manifest['app_id']][0].name} "
                    f"and {directory.name}.",
                    "app_id": manifest["app_id"],
                    "path": directory.name,
                }
            )
            continue
        apps[manifest["app_id"]] = (directory, manifest)
    return apps, problems


def _member_manifests(root):
    """``(suite, members, problems)``: the suite manifest and app_id -> (directory, manifest) of its members."""
    root = Path(root)
    problems = []
    try:
        suite = read_suite_file(root / SUITE_FILE)
    except FileNotFoundError:
        return None, {}, [{"code": "suite_file_missing", "message": f"{SUITE_FILE} is missing.", "path": SUITE_FILE}]
    except LegacySuiteFile as exc:
        return None, {}, [{"code": "suite_file_outdated", "message": str(exc), "path": SUITE_FILE}]
    except (PackageError, OSError, ValueError) as exc:
        return None, {}, [{"code": "suite_file_invalid", "message": str(exc), "path": SUITE_FILE}]
    apps, found = suite_apps(root)
    problems.extend(found)
    members = {}
    for app_id in all_members(suite):
        if app_id not in apps:
            problems.append(
                {
                    "code": "suite_member_missing",
                    "message": f"Member {app_id} has no directory with its manifest.json in the suite.",
                    "app_id": app_id,
                }
            )
            continue
        members[app_id] = apps[app_id]
    listed = set(all_members(suite))
    for app_id, (directory, manifest) in apps.items():
        if app_id in listed:
            continue
        claims = manifest.get("suite") == suite["suite_id"]
        problems.append(
            {
                "code": "suite_app_not_member",
                "message": f"{directory.name} ({app_id}) is in the repository but not in the members of {SUITE_FILE}.",
                "app_id": app_id,
                "path": directory.name,
                **({} if claims else {"severity": "warning"}),
            }
        )
    return suite, members, problems


def _candidates(*specifiers):
    """Versions around every bound of ``specifiers``: where two ranges can start to differ."""
    found = {Version("0.0.0"), Version("9999.0.0")}
    for specifier in specifiers:
        for item in SpecifierSet(specifier):
            base = Version(item.version.removesuffix(".*"))
            major, minor, micro = (base.release + (0, 0, 0))[:3]
            found |= {
                Version(f"{major}.{minor}.{micro}"),
                Version(f"{major}.{minor}.{micro + 1}"),
                Version(f"{major}.{minor + 1}.0"),
                Version(f"{major + 1}.0.0"),
            }
            if micro:
                found.add(Version(f"{major}.{minor}.{micro - 1}"))
            if minor:
                found.add(Version(f"{major}.{minor - 1}.9999"))
            if major:
                found.add(Version(f"{major - 1}.9999.9999"))
    return sorted(found)


def range_covers(outer, inner):
    """Whether ``outer`` accepts every version ``inner`` accepts, checked at the bounds of both."""
    outer_set, inner_set = SpecifierSet(outer), SpecifierSet(inner)
    return all(
        outer_set.contains(candidate, prereleases=True)
        for candidate in _candidates(outer, inner)
        if inner_set.contains(candidate, prereleases=True)
    )


def _membership_problems(suite, members, report):
    """Each member declares this suite, its version, its publisher and a range covering the suite's."""
    for app_id, (directory, manifest) in members.items():
        declared = manifest.get("suite")
        if declared is None:
            report(
                "suite_member_not_declared",
                f"{directory.name} ({app_id}) does not declare suite {suite['suite_id']} in its manifest.",
                app_id=app_id,
            )
        elif declared != suite["suite_id"]:
            report(
                "suite_member_other_suite",
                f"{directory.name} ({app_id}) declares suite {declared}, not {suite['suite_id']}.",
                app_id=app_id,
            )
        if manifest["version"] != suite["version"]:
            report(
                "suite_version_mismatch",
                f"{app_id} is at {manifest['version']}; every member carries the suite version {suite['version']} "
                "(set it with package suite-version).",
                app_id=app_id,
                version=manifest["version"],
            )
        if manifest["publisher"] != suite["publisher"]:
            report(
                "suite_publisher_mismatch",
                f"{app_id} is published by {manifest['publisher']}; the suite by {suite['publisher']}.",
                app_id=app_id,
            )
        for key in SUITE_COMPATIBILITY:
            if not range_covers(manifest["compatibility"][key], suite["compatibility"][key]):
                report(
                    "suite_compatibility_not_covered",
                    f"{app_id} accepts {key} {manifest['compatibility'][key]}, which does not cover the suite "
                    f"range {suite['compatibility'][key]}.",
                    app_id=app_id,
                    key=key,
                )


def _dependency_problems(members, version):
    """Dependencies between members that would refuse the members at ``version``."""
    problems = []
    for app_id, (_directory, manifest) in members.items():
        for dependency, required in sorted(manifest["dependencies"].items()):
            if dependency in members and not version_satisfies(version, required):
                problems.append(
                    {
                        "code": "suite_dependency_excludes_version",
                        "message": f"{app_id} requires {dependency} {required}, which excludes the suite "
                        f"version {version}.",
                        "app_id": app_id,
                        "dependency": dependency,
                        "required": required,
                        "version": version,
                    }
                )
    return problems


def _optional_problems(suite, members, report):
    """A required member never depends on an optional one: the suite installs without it."""
    optional = set(suite["members"]["optional"])
    for app_id in suite["members"]["required"]:
        if app_id not in members:
            continue
        for dependency in sorted(set(members[app_id][1]["dependencies"]) & optional):
            report(
                "suite_required_depends_on_optional",
                f"Required member {app_id} depends on optional member {dependency}; make {dependency} required "
                "or drop the dependency.",
                app_id=app_id,
                dependency=dependency,
            )


def suite_doctor(root, *, bundled_apps=()):
    """Every problem of the suite at ``root`` and of each member's source, in one report.

    The members' ``package doctor`` runs with the other members as providers of the service API,
    so a member that imports the ``service_api`` of another member is judged by its
    ``dependencies``, as it will be in a deployment with the whole suite.
    """
    from .doctor import doctor

    root = Path(root).resolve()
    suite, members, problems = _member_manifests(root)

    def report(code, message, **values):
        problems.append({"code": code, "message": message, **values})

    result = {"suite_id": suite["suite_id"] if suite else None, "version": None, "members": {}}
    if suite is not None:
        result["version"] = suite["version"]
        result["required"] = suite["members"]["required"]
        result["optional"] = suite["members"]["optional"]
        _membership_problems(suite, members, report)
        problems.extend(_dependency_problems(members, suite["version"]))
        _optional_problems(suite, members, report)
        for app_id, (directory, _manifest) in members.items():
            siblings = [other for other_id, (_d, other) in members.items() if other_id != app_id]
            member = doctor(directory, bundled_apps=bundled_apps, siblings=siblings)
            result["members"][app_id] = {
                "path": directory.name,
                "ok": member["ok"],
                "problems": member["problems"],
            }
    failures = [problem for problem in problems if problem.get("severity") != "warning"]
    ok = not failures and all(member["ok"] for member in result["members"].values())
    return {"ok": ok, **result, "problems": problems}


def suite_version(root):
    """``(suite, members, version)`` of the suite at ``root``; fails when a member is missing."""
    suite, members, problems = _member_manifests(root)
    errors = [problem for problem in problems if problem.get("severity") != "warning"]
    if errors:
        _fail(errors[0]["message"])
    return suite, members, suite["version"]


def _member_text(directory, change):
    path = directory / "manifest.json"
    raw = _json(path.read_bytes())
    change(raw)
    validate_manifest(raw)
    return path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n"


def _write_all(texts):
    """Write every ``(path, text)``; on a failure put back what was already written."""
    written = []
    try:
        for path, text in texts:
            previous = path.read_bytes() if path.exists() else None
            path.write_text(text, encoding="utf-8")
            written.append((path, previous))
    except BaseException:
        for path, previous in reversed(written):
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(previous)
        raise


def set_suite_version(root, version):
    """Write ``version`` in the suite manifest and in every member's manifest at once, or nothing.

    Refused when the new version is not greater than the suite's and every member's, or when a
    dependency between members would refuse it: those ranges are the publisher's decision.
    """
    version = _version(version)
    root = Path(root)
    suite, members, current = suite_version(root)
    highest = max([Version(current), *(Version(manifest["version"]) for _d, manifest in members.values())])
    if Version(version) <= highest:
        _fail(f"The new suite version must be greater than {highest}.")
    problems = _dependency_problems(members, version)
    if problems:
        _fail(" ".join(problem["message"] for problem in problems) + " Adjust these dependencies first.")
    texts = [(root / SUITE_FILE, suite_text(validate_suite_manifest({**suite, "version": version})))]
    for _app_id, (directory, _manifest) in members.items():
        texts.append(_member_text(directory, lambda raw: raw.update(version=version)))
    _write_all(texts)
    return {"suite_id": suite["suite_id"], "previous": current, "version": version, "members": all_members(suite)}


def _read_legacy(path):
    if path.stat().st_size > limits.MAX_METADATA_BYTES:
        _fail("Suite file size limit exceeded.")
    value = _object(_json(path.read_bytes()), LEGACY_SUITE_FIELDS, LEGACY_SUITE_FIELDS)
    members = value["members"]
    if not isinstance(members, list) or not members or not all(isinstance(member, str) for member in members):
        _fail("The members of the first suite format are a non-empty list of app ids.")
    return value


def _shared(members, key, option, name):
    if option:
        return option
    values = {manifest[key] if isinstance(key, str) else manifest[key[0]][key[1]] for _d, manifest in members.values()}
    if len(values) != 1:
        _fail(f"Suite members declare different {name} ({', '.join(sorted(values))}); pass --{name.replace(' ', '-')}.")
    return values.pop()


def migrate_suite(root, *, version=None, publisher=None, skeleton=None, python=None, documentation_root="docs"):
    """Rewrite the first ``suite.json`` format (#1132) as a suite manifest and add ``suite`` to each member.

    Every member becomes required. Version, publisher and compatibility come from the members
    when they share them, or from the options. The documentation root is created with a
    ``README.md`` when missing. Writes everything or nothing.
    """
    root = Path(root)
    legacy = _read_legacy(root / SUITE_FILE)
    apps, problems = suite_apps(root)
    if problems:
        _fail(problems[0]["message"])
    missing = [member for member in legacy["members"] if member not in apps]
    if missing:
        _fail(f"Members without a directory in the suite: {', '.join(missing)}.")
    members = {member: apps[member] for member in legacy["members"]}
    version = _version(_shared(members, "version", version, "version"))
    floor = f">={limits.SUITES_CORE_MINIMUM},<1.0.0"
    suite = validate_suite_manifest(
        {
            "manifest_version": 1,
            "kind": limits.SUITE_KIND,
            "suite_id": legacy["suite_id"],
            "name": legacy["name"],
            "description": legacy["description"],
            "version": version,
            "publisher": _shared(members, "publisher", publisher, "publisher"),
            "compatibility": {
                "skeleton": skeleton or floor,
                "python": _shared(members, ("compatibility", "python"), python, "python"),
            },
            "members": {"required": list(legacy["members"]), "optional": []},
            "dependencies": {},
            "conflicts": {},
            "documentation_root": documentation_root,
            "configuration": [],
        }
    )

    def adopt(raw):
        raw["suite"] = suite["suite_id"]
        raw["version"] = version
        if not _core_floor_at_least(raw["compatibility"]["skeleton"], limits.SUITES_CORE_MINIMUM):
            raw["compatibility"]["skeleton"] = suite["compatibility"]["skeleton"]

    texts = [(root / SUITE_FILE, suite_text(suite))]
    for _app_id, (directory, _manifest) in members.items():
        texts.append(_member_text(directory, adopt))
    documentation = root / documentation_root
    if not documentation.exists():
        documentation.mkdir(parents=True)
        texts.append((documentation / "README.md", f"# {suite['name']}\n\n{suite['description']}\n"))
    _write_all(texts)
    return {"suite_id": suite["suite_id"], "version": version, "members": all_members(suite)}
