"""The release's own verdict on a plan (#1144).

The agent reads every package with the stable envelope of the protocol library: identity,
relations, files and the signature, which do not change within a major. What changes from one
core version to the next stays with the release that will run it: the full validation of each
manifest and package, the resolution of the component set, the first-party apps the core
provides and the libraries kept retained. :func:`check_release` asks the target release, in its
own prepared environment and only after the agent verified every signature, by running
``python -m skeleton.system.packages plan-check``.

The response is data from code the agent does not own: a closed schema, a size limit, only the
codes the agent knows, and the same lengths as the request, or the plan fails closed with
``plan_check_invalid``. A release older than :data:`PLAN_CHECK_MINIMUM` has no ``plan-check``:
the agent decides with the code it carries, as before.
"""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from packaging.version import InvalidVersion, Version

from skeleton_protocol.dependencies import MESSAGES, DependencyProblem, Resolution
from skeleton_protocol.errors import PackageError
from skeleton_protocol.signing import _public_key

from .storage import AgentError, atomic_bytes, canonical, load_json
from .types import JSON

if TYPE_CHECKING:
    from .backends import Backend
    from .config import Config
    from .storage import Store

PLAN_CHECK_VERSION = 1
# The first core whose releases answer plan-check; older ones are decided by the agent's own code.
PLAN_CHECK_MINIMUM = "0.21.0"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_TEXT = 512
RESPONSE_FIELDS = frozenset({"plan_check", "packages", "manifests", "bundled", "resolution", "retained_libraries"})
PROBLEM_FIELDS = frozenset({"code", "component", "dependency", "required", "found", "path"})
PACKAGE_KINDS = frozenset({"app", "core", "release", "suite", "bundled_app", "bundled_library"})


def supported(core: Mapping[str, Any] | None) -> bool:
    """Whether the core of ``core`` (a manifest) answers plan-check."""
    try:
        return core is not None and Version(str(core["version"])) >= Version(PLAN_CHECK_MINIMUM)
    except (InvalidVersion, KeyError):
        return False


def public_key_pem(value: Any) -> str:
    """A trust store value (PEM text or path, a mapping, a key) as the PEM text plan-check reads."""
    try:
        key = _public_key(value)
    except PackageError:
        raise AgentError("package_verification_failed", 409) from None
    return key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode("ascii")


def build_request(
    *,
    trust: Mapping[str, Any] | None = None,
    packages: Sequence[str] = (),
    manifests: Sequence[JSON] = (),
    opted_in: Sequence[str] = (),
    resolve: JSON | None = None,
    retained: JSON | None = None,
) -> JSON:
    return {
        "plan_check": PLAN_CHECK_VERSION,
        "trust": {publisher: public_key_pem(value) for publisher, value in (trust or {}).items()},
        "packages": [str(path) for path in packages],
        "manifests": list(manifests),
        "bundled": {"opted_in": list(opted_in)},
        "resolve": resolve,
        "retained": retained,
    }


def _invalid() -> AgentError:
    return AgentError("plan_check_invalid", 502)


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_TEXT:
        raise _invalid()
    return value


def _texts(value: Any, limit: int = 512) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise _invalid()
    return [_text(item) for item in value]


def _closed(value: Any, required: set[str] | frozenset[str], optional: set[str] | frozenset[str] = frozenset()) -> JSON:
    if not isinstance(value, dict) or not required <= set(value) <= required | optional:
        raise _invalid()
    return value


def _package(item: Any, path: str) -> None:
    if not isinstance(item, dict) or item.get("path") != path or not isinstance(item.get("ok"), bool):
        raise _invalid()
    if item["ok"]:
        _closed(item, {"path", "ok", "kind", "digest"})
        digest = item["digest"]
        if item["kind"] not in PACKAGE_KINDS or not isinstance(digest, str) or len(digest) != 64:
            raise _invalid()
        name = Path(path).name
        if len(name) == 64 and digest != name:
            raise _invalid()  # The release verified another package than the one kept under its digest.
    elif _closed(item, {"path", "ok", "code"})["code"] != "package_invalid":
        raise _invalid()


def _manifest(item: Any) -> None:
    if item == {"ok": True}:
        return
    if _closed(item, {"ok", "code"}) != {"ok": False, "code": "manifest_invalid"}:
        raise _invalid()


def _bundled(item: Any) -> None:
    _closed(item, {"ok", "opted_in", "app_ids"}, {"code"})
    if item["ok"] is True and "code" not in item:
        _texts(item["opted_in"])
        _texts(item["app_ids"])
    elif item["ok"] is not False or item.get("code") != "unknown_bundled_app":
        raise _invalid()


def _problem(item: Any) -> DependencyProblem:
    _closed(item, {"code", "component"}, PROBLEM_FIELDS - {"code", "component"})
    if item["code"] not in MESSAGES:
        raise _invalid()
    optional = {name: _text(item[name]) for name in ("dependency", "required", "found") if name in item}
    path = tuple(_texts(item["path"], 64)) if "path" in item else ()
    return DependencyProblem(code=item["code"], component=_text(item["component"]), path=path, **optional)


def _resolution(item: Any) -> None:
    _closed(item, {"ok", "order", "problems"}, {"code"})
    if "code" in item:
        if item["code"] != "manifest_invalid" or item["ok"] is not False:
            raise _invalid()
        return
    if not isinstance(item["problems"], list) or len(item["problems"]) > 512:
        raise _invalid()
    problems = [_problem(problem) for problem in item["problems"]]
    _texts(item["order"])
    if item["ok"] is not (not problems):
        raise _invalid()


def validate_response(request: JSON, response: Any) -> JSON:
    """``response`` when it answers ``request`` within the closed schema, else ``plan_check_invalid``."""
    _closed(response, set(RESPONSE_FIELDS))
    if response["plan_check"] != PLAN_CHECK_VERSION:
        raise _invalid()
    packages, manifests = response["packages"], response["manifests"]
    if not isinstance(packages, list) or len(packages) != len(request["packages"]):
        raise _invalid()
    if not isinstance(manifests, list) or len(manifests) != len(request["manifests"]):
        raise _invalid()
    for item, path in zip(packages, request["packages"], strict=True):
        _package(item, path)
    for item in manifests:
        _manifest(item)
    _bundled(response["bundled"])
    if response["resolution"] is not None:
        if request["resolve"] is None:
            raise _invalid()
        _resolution(response["resolution"])
    if response["retained_libraries"] is not None:
        if request["retained"] is None:
            raise _invalid()
        _texts(response["retained_libraries"])
    return response


def run(backend: "Backend", store: "Store", release: Path, request: JSON) -> JSON:
    """Run plan-check in ``release``'s environment and return its validated response."""
    directory = store.root / "probe"
    directory.mkdir(exist_ok=True, mode=0o700)
    source = directory / f"plan-check-{uuid4()}.json"
    output = directory / f"plan-check-{uuid4()}.out.json"
    atomic_bytes(source, canonical(request), 0o600)
    try:
        arguments: list[str | Path] = ["-m", "skeleton.system.packages", "plan-check", "--input", source]
        arguments += ["--output", output]
        backend.python(release, arguments, "build", code="plan_check_failed")
        try:
            if not output.is_file() or output.stat().st_size > MAX_RESPONSE_BYTES:
                raise _invalid()
            response = json.loads(output.read_bytes())
        except (OSError, ValueError):
            raise _invalid() from None
    finally:
        source.unlink(missing_ok=True)
        output.unlink(missing_ok=True)
    return validate_response(request, response)


def resolution_of(item: JSON) -> Resolution:
    """The resolution plan-check answered, as the agent's own resolver returns it."""
    if "code" in item:
        raise AgentError("target_runtime_incompatible", 409)
    return Resolution(order=tuple(item["order"]), problems=tuple(_problem(problem) for problem in item["problems"]))


def require_valid(response: JSON) -> None:
    """The refusals of plan-check, with the codes the agent always answered with."""
    if not all(item["ok"] for item in response["packages"]) or not all(item["ok"] for item in response["manifests"]):
        raise AgentError("package_verification_failed", 409)
    if not response["bundled"]["ok"]:
        raise AgentError("unknown_bundled_app", 409)


def check_release(
    config: "Config",
    store: "Store",
    backend: "Backend",
    release: Path,
    *,
    core: JSON,
    manifests: Sequence[JSON],
    packages: Sequence[str],
    resolve: JSON,
    previous: JSON,
    entries: Sequence[JSON],
    opted_in: Sequence[str],
) -> JSON | None:
    """The target release's verdict on the plan, or None for a release without plan-check."""
    if not supported(core):
        return None
    from .publishers import trust_store

    request = build_request(
        trust=trust_store(store.root, config),
        packages=packages,
        manifests=[core, *manifests],
        opted_in=opted_in,
        resolve=resolve,
        retained={"previous": previous, "entries": list(entries)},
    )
    response = run(backend, store, release, request)
    require_valid(response)
    return response


def provided_app_ids(config: "Config", backend: "Backend", store: "Store") -> tuple[str, ...]:
    """The app IDs the core provides (#254) for a check made before the target release exists.

    The core installed beside the agent answers, as before; without one (an agent installed from
    its own package, #1153), the active release's plan-check does, or for a release older than it
    a probe of its ``skeleton.conf.bundled``. The target release decides again when it is built
    (:func:`check_release`).
    """
    from .config import installed_bundled_app_ids, opted_in_bundled_names

    try:
        return installed_bundled_app_ids(config)
    except ModuleNotFoundError:
        pass
    active = Path(backend.active())
    try:
        core = (load_json(active / "inventory.json").get("core") or {}).get("manifest")
    except (OSError, ValueError, AttributeError):
        core = None
    if not supported(core):
        return bundled_probe(backend, store, active, opted_in_bundled_names(config))
    response = run(backend, store, active, build_request(opted_in=opted_in_bundled_names(config)))
    require_valid(response)
    return tuple(response["bundled"]["app_ids"])


def bundled_probe(backend: "Backend", store: "Store", release: Path, names: Sequence[str]) -> tuple[str, ...]:
    """The first-party app IDs of a release older than plan-check, read by a probe run in it (#1153)."""
    from . import bundled_probe as script

    directory = store.root / "probe"
    directory.mkdir(exist_ok=True, mode=0o700)
    output = directory / f"bundled-{uuid4()}.json"
    runner = "import runpy,sys; script=sys.argv.pop(1); runpy.run_path(script, run_name='__main__')"
    try:
        backend.python(
            release,
            ["-c", runner, Path(script.__file__), json.dumps(list(names)), output],
            "build",
            code="bundled_map_unavailable",
        )
        if not output.is_file() or output.stat().st_size > MAX_RESPONSE_BYTES:
            raise AgentError("bundled_map_unavailable", 409)
        return tuple(_texts(json.loads(output.read_bytes())))
    except (OSError, ValueError):
        raise AgentError("bundled_map_unavailable", 409) from None
    except AgentError as error:
        if error.code == "plan_check_invalid":
            raise AgentError("bundled_map_unavailable", 409) from None
        raise
    finally:
        output.unlink(missing_ok=True)
