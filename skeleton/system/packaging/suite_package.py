"""Building the signed suite package (``.sksuite``, #1148); the format is read in the protocol library.

:mod:`skeleton_protocol.suite_package` verifies and reads a ``.sksuite`` (#1152); this module adds
what only the core does: build it from a suite checkout and its member packages.
"""

import hashlib
import shutil
import tempfile
import zipfile
from base64 import b64encode
from pathlib import Path

from skeleton_protocol import limits
from skeleton_protocol.archive import inspect_package, validate_package
from skeleton_protocol.errors import PackageError, _fail
from skeleton_protocol.primitives import _path, canonical_json
from skeleton_protocol.signing import _private_key
from skeleton_protocol.suite_package import *  # noqa: F403 - the historical facade of this module
from skeleton_protocol.suite_package import (
    MAX_SUITE_FILE_BYTES,
    MAX_SUITE_FILES,
    SUITE_PACKAGE_EXTENSION,
    SUITE_PACKAGE_FORMATS,
    ZIP_DATE,
    ZIP_MODE,
    VerifiedSuite,
    _role,
    check_member_package,
    inspect_suite_package,
    read_suite_package_member,
    validate_suite_archive,
    validate_suite_package,
    validate_suite_package_manifest,
)

from .suite import SUITE_FILE, all_members, read_suite_file

__all__ = [
    "MAX_SUITE_FILE_BYTES",
    "MAX_SUITE_FILES",
    "SUITE_PACKAGE_EXTENSION",
    "SUITE_PACKAGE_FORMATS",
    "VerifiedSuite",
    "artifact_name",
    "build_suite",
    "build_suite_package",
    "check_member_package",
    "inspect_suite_package",
    "read_suite_package_member",
    "validate_suite_archive",
    "validate_suite_package",
    "validate_suite_package_manifest",
]


def _suite_files(root, suite):
    """``{path: bytes}`` of the documentation and the icon, regular files only."""
    root = Path(root)
    contents = {}
    documentation = root / suite["documentation_root"]
    if not documentation.is_dir() or documentation.is_symlink():
        _fail(f"Suite documentation_root {suite['documentation_root']} is not a directory of the suite.")
    for source in sorted(documentation.rglob("*")):
        relative = source.relative_to(root).as_posix()
        if any(part.startswith(".") or part == "__pycache__" for part in source.relative_to(root).parts):
            continue
        if source.is_symlink():
            _fail(f"Suite files must be regular files, never links: {relative}")
        if source.is_dir():
            continue
        if source.stat().st_size > MAX_SUITE_FILE_BYTES:
            _fail(f"Suite file too large: {relative}")
        contents[_path(relative)] = source.read_bytes()
    if "icon" in suite:
        icon = root / suite["icon"]
        if icon.is_symlink() or not icon.is_file():
            _fail(f"Suite icon {suite['icon']} is missing.")
        contents[suite["icon"]] = icon.read_bytes()
    if len(contents) > MAX_SUITE_FILES:
        _fail(f"A suite package holds at most {MAX_SUITE_FILES} files.")
    return contents


def build_suite_package(root, members, output_path, private_key_path, *, build=""):
    """Sign the ``.sksuite`` of the suite at ``root`` pinning ``members`` (app_id -> ``.skapp`` path).

    Every member package must be signed by the same key as the suite, declare the suite and
    carry its version; the set of packages must be exactly the suite's members.
    """
    root = Path(root)
    suite = read_suite_file(root / SUITE_FILE)
    key = _private_key(private_key_path)
    public = key.public_key()
    if set(members) != set(all_members(suite)):
        _fail("A suite package pins exactly one package per member of the suite.")
    pinned = []
    for app_id in all_members(suite):
        path = Path(members[app_id])
        inspected = inspect_package(path)["manifest"]
        if inspected.get("publisher") != suite["publisher"]:
            _fail(f"Member {app_id} is published by {inspected.get('publisher')}, not by the suite's publisher.")
        try:
            package = validate_package(path, {suite["publisher"]: public})
        except PackageError as exc:
            raise PackageError(f"Member {app_id} is not signed by the suite's key.") from exc
        manifest = package.manifest
        if manifest.get("app_id") != app_id or manifest.get("suite") != suite["suite_id"]:
            _fail(f"Package {path.name} is not member {app_id} of suite {suite['suite_id']}.")
        if manifest["version"] != suite["version"]:
            _fail(f"Member {app_id} is at {manifest['version']}, not at the suite version {suite['version']}.")
        pinned.append(
            {
                "app_id": app_id,
                "version": suite["version"],
                "sha256": package.digest,
                "size": path.stat().st_size,
                "optional": app_id in suite["members"]["optional"],
            }
        )
    contents = _suite_files(root, suite)
    files = [
        {
            "path": path,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "role": _role(path, suite),
        }
        for path, data in sorted(contents.items())
    ]
    manifest = {
        "suite_package_format": SUITE_PACKAGE_FORMATS[-1],
        "kind": limits.SUITE_KIND,
        "suite_id": suite["suite_id"],
        "version": suite["version"],
        "publisher": suite["publisher"],
        "suite": suite,
        "members": pinned,
        "files": files,
    }
    if build:
        manifest["build"] = build
    manifest = validate_suite_package_manifest(manifest)
    raw = canonical_json(manifest)
    output = Path(output_path)
    if output.exists():
        _fail("Output already exists; suite packages are immutable.")
    output.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with output.open("xb") as handle:
            created = True
            with zipfile.ZipFile(handle, "w") as archive:
                for member, data in [
                    ("manifest.json", raw),
                    ("manifest.sig", b64encode(key.sign(raw))),
                    *sorted(contents.items()),
                ]:
                    info = zipfile.ZipInfo(member, date_time=ZIP_DATE)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = ZIP_MODE
                    info.create_system = 3
                    archive.writestr(info, data)
        validate_suite_package(output, {manifest["publisher"]: public})
    except Exception:
        if created:
            output.unlink(missing_ok=True)
        raise
    return output


def artifact_name(component_id, version, extension):
    return f"{component_id}-{version}{extension}"


def build_suite(root, *, git_ref, output_dir, private_key_path, wheels=None, bundled_apps=()):
    """Build every member ``.skapp`` and the ``.sksuite`` from the commit ``git_ref``, or write nothing.

    Refused when the working tree has uncommitted changes to tracked files, when ``suite-doctor``
    reports a problem in the commit, or when an output already exists.
    """
    from .build import build_package
    from .gitref import _git, exported_git_tree
    from .suite import suite_apps, suite_doctor

    root = Path(root).resolve()
    output_dir = Path(output_dir).resolve()
    if output_dir.is_relative_to(root):
        _fail("Build output must be outside the suite root.")
    if _git(root, "rev-parse", "--is-inside-work-tree") == "true" and _git(
        root, "status", "--porcelain", "--untracked-files=no", "--", "."
    ):
        _fail("The suite has uncommitted changes; commit them before build-suite.")
    wheels = wheels or {}
    with exported_git_tree(root, git_ref) as (export, commit):
        report = suite_doctor(export, bundled_apps=bundled_apps)
        if not report["ok"]:
            failing = [problem["code"] for problem in report["problems"] if problem.get("severity") != "warning"]
            failing += [
                f"{app_id}: {problem['code']}"
                for app_id, member in report["members"].items()
                for problem in member["problems"]
                if problem.get("severity") != "warning"
            ]
            _fail("suite-doctor reports problems; nothing was written: " + ", ".join(failing))
        suite = read_suite_file(export / SUITE_FILE)
        unknown = set(wheels) - set(all_members(suite))
        if unknown:
            _fail(f"--wheel names apps outside the suite: {', '.join(sorted(unknown))}.")
        names = {app_id: artifact_name(app_id, suite["version"], ".skapp") for app_id in all_members(suite)}
        suite_name = artifact_name(suite["suite_id"], suite["version"], SUITE_PACKAGE_EXTENSION)
        targets = [output_dir / name for name in [*names.values(), suite_name]]
        if any(target.exists() for target in targets):
            _fail("An output already exists in --output-dir; published packages are immutable.")
        directories = {app_id: directory for app_id, (directory, _manifest) in suite_apps(export)[0].items()}
        output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".skeleton-build-suite-", dir=output_dir) as scratch:
            scratch = Path(scratch)
            built = {}
            for app_id in all_members(suite):
                built[app_id] = build_package(
                    directories[app_id],
                    directories[app_id] / "manifest.json",
                    scratch / names[app_id],
                    private_key_path,
                    wheels.get(app_id, ()),
                )
            build_suite_package(export, built, scratch / suite_name, private_key_path, build=commit)
            moved = []
            try:
                for target in targets:
                    shutil.move(scratch / target.name, target)
                    moved.append(target)
            except BaseException:
                for target in moved:
                    target.unlink(missing_ok=True)
                raise
    return {
        "suite": str(output_dir / suite_name),
        "members": {app_id: str(output_dir / name) for app_id, name in names.items()},
        "version": suite["version"],
        "commit": commit,
    }
