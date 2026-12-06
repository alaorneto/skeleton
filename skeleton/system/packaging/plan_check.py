"""What a release says about a plan the deployment agent prepared (#1144).

The agent reads packages with the stable envelope of the protocol library and asks the release
that will run them for everything that changes from one core version to the next: the full
validation of each manifest and package, the resolution of the component set, the first-party
apps the core provides and the libraries kept retained. ``python -m skeleton.system.packages
plan-check --input <request> --output <response>`` runs it in the release's own environment,
without Django settings, after the agent verified every signature.

The request and the response are closed JSON documents. The response carries only verdicts,
public codes, identities and versions, never a message from a package or a path the request
did not hold, and the agent refuses anything else.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from skeleton_protocol.dependencies import MESSAGES, resolve_dependencies

from .archive import validate_package
from .contract import CORE
from .errors import PackageError, _fail
from .manifest import validate_manifest
from .primitives import _json, canonical_json
from .release import package_kind, validate_release
from .suite_package import validate_suite_package

PLAN_CHECK_VERSION = 1
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_PACKAGES = 64
MAX_MANIFESTS = 512
REQUEST_FIELDS = frozenset({"plan_check", "trust", "packages", "manifests", "bundled", "resolve", "retained"})
RESOLVE_FIELDS = frozenset({"core", "python", "django", "target_environment", "suites"})
RETAINED_FIELDS = frozenset({"previous", "entries"})
# The public codes of a refusal; the agent maps them to the errors it always answered with.
PACKAGE_INVALID = "package_invalid"
MANIFEST_INVALID = "manifest_invalid"
UNKNOWN_BUNDLED_APP = "unknown_bundled_app"
PROBLEM_CODES = frozenset(MESSAGES)


def _closed(value: Any, fields: frozenset[str], name: str) -> dict:
    if not isinstance(value, dict) or set(value) - fields:
        _fail(f"Invalid plan-check {name}.")
    return value


def _strings(value: Any, name: str, *, limit: int = MAX_MANIFESTS) -> list[str]:
    if not isinstance(value, list) or len(value) > limit or not all(isinstance(item, str) for item in value):
        _fail(f"Invalid plan-check {name}.")
    return value


def _trust(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(pem, str) and pem.startswith("-----BEGIN PUBLIC KEY-----")
        for key, pem in value.items()
    ):
        _fail("Invalid plan-check trust.")
    return value


def _package(path: str, trust: dict[str, str]) -> dict[str, Any]:
    """The full verdict of the release on one package the agent already verified (#1144)."""
    location = Path(path)
    if not location.is_absolute():
        _fail("Invalid plan-check package path.")
    try:
        kind = package_kind(location)
        if kind == "release":
            verified = validate_release(location, trust, contract=CORE)
        elif kind == "suite":
            verified = validate_suite_package(location, trust, contract=CORE)
        else:
            verified = validate_package(location, trust, contract=CORE)
    except PackageError:
        return {"path": path, "ok": False, "code": PACKAGE_INVALID}
    return {"path": path, "ok": True, "kind": verified.manifest["kind"], "digest": verified.digest}


def _manifest(value: Any) -> dict[str, Any]:
    try:
        validate_manifest(value)
    except PackageError:
        return {"ok": False, "code": MANIFEST_INVALID}
    return {"ok": True}


def _bundled(value: Any) -> dict[str, Any]:
    from django.core.exceptions import ImproperlyConfigured

    from skeleton.conf.bundled import bundled_app_ids, library_app_ids

    names = _strings(_closed(value, frozenset({"opted_in"}), "bundled").get("opted_in", []), "bundled names")
    try:
        identities = bundled_app_ids(names)
    except ImproperlyConfigured:
        return {"ok": False, "code": UNKNOWN_BUNDLED_APP, "opted_in": [], "app_ids": []}
    return {
        "ok": True,
        "opted_in": [name.strip() for name in names if name.strip()],
        "app_ids": list(dict.fromkeys((*identities, *library_app_ids()))),
    }


def _resolution(value: Any, manifests: list, provided: list[str]) -> dict[str, Any]:
    request = _closed(value, RESOLVE_FIELDS, "resolution")
    environment = request.get("target_environment")
    if not isinstance(environment, dict | None) or not isinstance(request.get("suites") or {}, dict):
        _fail("Invalid plan-check resolution.")
    try:
        resolution = resolve_dependencies(
            manifests,
            core=request.get("core"),
            python=request.get("python"),
            django=request.get("django"),
            target_environment=environment,
            provided=provided,
            suites=request.get("suites") or {},
            contract=CORE,
        )
    except PackageError:
        return {"ok": False, "order": [], "problems": [], "code": MANIFEST_INVALID}
    return {
        "ok": resolution.ok,
        "order": list(resolution.order),
        "problems": [problem.as_dict() for problem in resolution.problems],
    }


def _retained(value: Any, opted_in: list[str]) -> list[str]:
    from skeleton.conf.bundled import next_retained_libraries

    request = _closed(value, RETAINED_FIELDS, "retained")
    previous, entries = request.get("previous"), request.get("entries")
    if not isinstance(previous, dict) or not isinstance(entries, list):
        _fail("Invalid plan-check retained.")
    return next_retained_libraries(previous, entries, opted_in)


def plan_check(request: Any) -> dict[str, Any]:
    """The release's verdict on ``request``; a malformed request raises :class:`PackageError`."""
    request = _closed(request, REQUEST_FIELDS, "request")
    if request.get("plan_check") != PLAN_CHECK_VERSION:
        _fail("Unsupported plan-check version.")
    manifests = request.get("manifests", [])
    if not isinstance(manifests, list) or len(manifests) > MAX_MANIFESTS:
        _fail("Invalid plan-check manifests.")
    packages = _strings(request.get("packages", []), "packages", limit=MAX_PACKAGES)
    trust = _trust(request.get("trust", {}))
    bundled = _bundled(request.get("bundled", {}))
    response: dict[str, Any] = {
        "plan_check": PLAN_CHECK_VERSION,
        "packages": [_package(path, trust) for path in packages],
        "manifests": [_manifest(manifest) for manifest in manifests],
        "bundled": bundled,
        "resolution": None,
        "retained_libraries": None,
    }
    valid = all(item["ok"] for item in response["manifests"])
    if request.get("resolve") is not None and valid and bundled["ok"]:
        response["resolution"] = _resolution(request["resolve"], manifests, bundled["app_ids"])
    if request.get("retained") is not None and bundled["ok"]:
        response["retained_libraries"] = _retained(request["retained"], bundled["opted_in"])
    return response


def run(input_path: str | Path, output_path: str | Path) -> dict[str, Any]:
    """Read the request at ``input_path`` and write the response at ``output_path`` (the CLI)."""
    source = Path(input_path)
    if source.stat().st_size > MAX_REQUEST_BYTES:
        _fail("Plan-check request is too large.")
    response = plan_check(_json(source.read_bytes()))
    data = canonical_json(response)
    if len(data) > MAX_RESPONSE_BYTES:
        _fail("Plan-check response is too large.")
    Path(output_path).write_bytes(data)
    return {"plan_check": PLAN_CHECK_VERSION, "bytes": len(data)}


__all__ = ["PLAN_CHECK_VERSION", "plan_check", "run"]
