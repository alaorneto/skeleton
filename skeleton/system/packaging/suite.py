"""Suites of apps developed and versioned together (#1132), checked before they are published.

A suite repository holds ``suite.json`` at its root and one directory per app, each with its
``manifest.json`` (the layout of ``skeleton_startsuite``). ``suite.json`` is the file
``package index --suite`` reads; it never carries a version. The suite version is the version every
member's manifest carries: the members are released together, always at the same version.

:func:`suite_doctor` reports every problem of the suite and of each member at once;
:func:`set_suite_version` moves every member to a new version, or writes nothing.
Nothing here imports Django or the apps' code.
"""

import json
from pathlib import Path

from skeleton.versioning import version_satisfies

from . import limits
from .errors import PackageError, _fail
from .manifest import load_manifest, validate_manifest
from .primitives import _json, _object, _stable_id, _version

SUITE_FILE = "suite.json"
SUITE_FILE_FIELDS = ("suite_id", "name", "description", "members")
MAX_SUITE_TEXT = 4096


def read_suite_file(path):
    """The publisher's ``suite.json``: ``{suite_id, name, description, members: [app_id, ...]}`` (#1088)."""
    path = Path(path)
    if path.stat().st_size > limits.MAX_METADATA_BYTES:
        _fail("Suite file size limit exceeded.")
    value = _object(_json(path.read_bytes()), SUITE_FILE_FIELDS, SUITE_FILE_FIELDS)
    members = value["members"]
    if (
        not isinstance(members, list)
        or not members
        or not all(isinstance(member, str) for member in members)
        or len(members) != len(set(members))
    ):
        _fail("Suite members must be a non-empty list of distinct app ids.")
    if len(members) > limits.MAX_SUITE_MEMBERS:
        _fail(f"A suite has at most {limits.MAX_SUITE_MEMBERS} members.")
    _stable_id(value["suite_id"])
    for member in members:
        _stable_id(member)
    if not isinstance(value["name"], str) or not value["name"].strip() or len(value["name"]) > 200:
        _fail("Suite name must be 1-200 characters.")
    if not isinstance(value["description"], str) or len(value["description"]) > MAX_SUITE_TEXT:
        _fail("Invalid suite description.")
    return value


def write_suite_file(path, value):
    """Write ``suite.json`` in the generator's layout (two-space indent, UTF-8, final newline)."""
    text = json.dumps({key: value[key] for key in SUITE_FILE_FIELDS}, ensure_ascii=False, indent=2) + "\n"
    Path(path).write_text(text, encoding="utf-8")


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
    """``(suite, members, problems)``: the suite file and app_id -> (directory, manifest) of its members."""
    root = Path(root)
    problems = []
    try:
        suite = read_suite_file(root / SUITE_FILE)
    except FileNotFoundError:
        return None, {}, [{"code": "suite_file_missing", "message": f"{SUITE_FILE} is missing.", "path": SUITE_FILE}]
    except (PackageError, OSError, ValueError) as exc:
        return None, {}, [{"code": "suite_file_invalid", "message": str(exc), "path": SUITE_FILE}]
    apps, found = suite_apps(root)
    problems.extend(found)
    members = {}
    for app_id in suite["members"]:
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
    for app_id, (directory, _manifest) in apps.items():
        if app_id not in suite["members"]:
            problems.append(
                {
                    "code": "suite_app_not_member",
                    "message": f"{directory.name} ({app_id}) is in the repository but not in {SUITE_FILE}.",
                    "app_id": app_id,
                    "path": directory.name,
                    "severity": "warning",
                }
            )
    return suite, members, problems


def _shared_version(members, report):
    versions = {app_id: manifest["version"] for app_id, (_directory, manifest) in members.items()}
    if len(set(versions.values())) > 1:
        report(
            "suite_version_mismatch",
            "Every member of a suite carries the same version; set it with package suite-version.",
            versions=versions,
        )
        return None
    return next(iter(versions.values()), None)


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
        version = _shared_version(members, report)
        result["version"] = version
        if version is not None:
            problems.extend(_dependency_problems(members, version))
        publishers = {manifest["publisher"] for _directory, manifest in members.values()}
        if len(publishers) > 1:
            report(
                "suite_publishers_differ",
                f"The index signs the whole suite with one publisher; members declare {sorted(publishers)}.",
                severity="warning",
            )
        ranges = {manifest["compatibility"]["skeleton"] for _directory, manifest in members.values()}
        if len(ranges) > 1:
            report(
                "suite_compatibility_differs",
                "Members declare different skeleton ranges; the suite installs only on a core every range accepts.",
                ranges=sorted(ranges),
                severity="warning",
            )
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
    """The version every member of the suite at ``root`` shares; fails when they differ."""
    suite, members, problems = _member_manifests(root)
    errors = [problem for problem in problems if problem.get("severity") != "warning"]
    if errors:
        _fail(errors[0]["message"])
    versions = {manifest["version"] for _directory, manifest in members.values()}
    if len(versions) != 1:
        _fail("Suite members have different versions; set them with package suite-version.")
    return suite, members, versions.pop()


def set_suite_version(root, version):
    """Write ``version`` in every member's manifest at once, or nothing.

    Refused when the members do not share a version yet, when the new version is not greater, or
    when a dependency between members would refuse it: those ranges are the publisher's decision.
    """
    from packaging.version import Version

    version = _version(version)
    suite, members, current = suite_version(root)
    if Version(version) <= Version(current):
        _fail(f"The new suite version must be greater than {current}.")
    problems = _dependency_problems(members, version)
    if problems:
        _fail(" ".join(problem["message"] for problem in problems) + " Adjust these dependencies first.")
    updated = []
    for app_id, (directory, _manifest) in members.items():
        path = directory / "manifest.json"
        raw = _json(path.read_bytes())
        raw["version"] = version
        validate_manifest(raw)
        updated.append((app_id, path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n"))
    for _app_id, path, text in updated:
        path.write_text(text, encoding="utf-8")
    return {"suite_id": suite["suite_id"], "previous": current, "version": version, "members": sorted(members)}
