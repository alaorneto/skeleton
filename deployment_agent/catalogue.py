"""Signed release catalogues: suggestions, verified downloads and fetches (#317)."""

import copy
import hashlib
import json
import platform
import re
import threading
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener
from zipfile import ZipFile

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from skeleton_protocol.catalog import validate_catalog
from skeleton_protocol.contract import ENVELOPE
from skeleton_protocol.dependencies import DependencyProblem, SetResolution, catalog_candidates, solve_component_set
from skeleton_protocol.errors import PackageError
from skeleton_protocol.limits import AGENT_DISTRIBUTION

from . import agent_index
from .github import INDEX_ASSET, MAX_INDEX_BYTES, GitHub, NoRedirect, artifact_reference, find_asset
from .paths import component_path, core_lineage_skipped, core_path_with_apps
from .plan_check import provided_app_ids
from .publishers import entry_allowed, service_trust
from .source_tokens import registered_private, token_file_for
from .sources import managed_sources
from .storage import (
    AgentError,
    atomic_json,
    digest,
    identifier,
    load_json,
    log_internal_error,
    now,
)
from .suites import member_refusal
from .types import JSON

if TYPE_CHECKING:
    from .service import DeploymentService

DIGEST = re.compile(r"[0-9a-f]{64}")


def catalogue_cache(service: "DeploymentService", source_id: str) -> Path:
    """The verified copy of one catalogue source, named by the hash of its id."""
    return service.store.root / "catalogues" / f"{hashlib.sha256(source_id.encode()).hexdigest()}.json"


def source_cache(service: "DeploymentService", source: JSON) -> Path:
    """The cache of a source. A GitHub source is keyed by repository and publisher, not by id (#498):
    the generation floor follows the repository, and recreating the source never resets it."""
    if source.get("github"):
        key = f"github\n{str(source['github']).lower()}\n{source.get('publisher')}"
        return service.store.root / "catalogues" / f"{hashlib.sha256(key.encode()).hexdigest()}.json"
    return catalogue_cache(service, source["id"])


def catalogue_suggestions(
    service: "DeploymentService", dependency: str, required: str, target: JSON, *, limit: int = 3
) -> list[JSON]:
    """Compatible releases from already verified catalogue caches; never downloads anything."""
    suggestions = []
    for source in service.catalogue_sources():
        cache = source_cache(service, source)
        if not cache.exists():
            continue
        try:
            saved = load_json(cache)
            body = validate_catalog(
                saved["envelope"],
                service_trust(service),
                minimum_generation=saved["generation"],
                channels=source.get("channels", ["stable"]),
            )
        except (PackageError, KeyError, OSError, ValueError):
            continue
        entries = [entry for entry in body["entries"] if entry_allowed(service.config, entry)]
        for entry in catalog_candidates(entries, dependency, required, target, limit=limit):
            suggestions.append(
                {
                    "source_id": source["id"],
                    "component_id": entry["component_id"],
                    "version": entry["version"],
                    "digest": entry["digest"],
                    # None marks a v1 catalogue: ranges unknown until the artifact is verified.
                    "dependencies": entry.get("dependencies"),
                }
            )
    suggestions.sort(key=lambda item: Version(item["version"]), reverse=True)
    return suggestions[:limit]


def catalogue_sources(service: "DeploymentService") -> list[JSON]:
    """The agent file's sources, then the ones registered from the platform page (#499)."""
    sources = service.config.get("catalogue_sources", [])
    if not isinstance(sources, list) or any(
        not isinstance(source, dict) or not isinstance(source.get("id"), str) for source in sources
    ):
        raise AgentError("invalid_catalogue_sources")
    return [*sources, *managed_sources(service)]


def fetch_bytes(
    service: "DeploymentService",
    location: str,
    maximum: int,
    *,
    origin: tuple[str, str | None, int | None] | None = None,
) -> bytes:
    parts = urlsplit(location)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment:
        raise AgentError("unapproved_catalogue_url")
    if origin is not None and (parts.scheme, parts.hostname, parts.port) != origin:
        raise AgentError("catalogue_artifact_off_origin")
    try:
        with build_opener(NoRedirect()).open(
            Request(location, headers={"Accept": "application/json, application/octet-stream"}),  # noqa: S310 - fetch_bytes accepts https only, checked above
            timeout=service.config.get("catalogue_timeout", 20),
        ) as response:
            content = response.read(maximum + 1)
            if len(content) > maximum:
                raise AgentError("catalogue_download_too_large", 413)
            return content
    except AgentError:
        raise
    except Exception:  # noqa: BLE001 - any transport failure is catalogue_unavailable
        raise AgentError("catalogue_unavailable", 409) from None


CORE_COMPONENT = "django-skeleton"


def _source_content(service: "DeploymentService", source: JSON) -> bytes:
    """The raw index of one source: from a GitHub release, downloaded (``url``) or read (``path``)."""
    if source.get("github"):
        private = bool(source.get("private"))
        github = GitHub(service.config, token_file=token_file_for(service, source))  # Its own token (#1043).
        release = github.latest_release(source["github"], private=private)
        asset = find_asset(release, INDEX_ASSET, missing="source_index_missing")
        return github.download_asset(source["github"], asset, limit=MAX_INDEX_BYTES, private=private)
    if source.get("url"):
        return service.fetch_bytes(source["url"], 4 * 1024 * 1024)
    if source.get("path") and Path(source["path"]).is_absolute():
        if Path(source["path"]).stat().st_size > 4 * 1024 * 1024:
            raise AgentError("catalogue_download_too_large")
        return Path(source["path"]).read_bytes()
    raise AgentError("invalid_catalogue_source")


def refresh_sources(service: "DeploymentService") -> JSON:
    """Download or read each source's index, verify it and keep the verified copy (#493).

    Writes and returns ``{checked_at, sources}``; one unverifiable source never hides the others.
    """
    result: JSON = {"checked_at": now(), "sources": []}
    for source in service.catalogue_sources():
        entry = {"id": source["id"], "state": "available", "error_code": None}
        try:
            trust = service_trust(service)
            if source.get("publisher") and source["publisher"] not in trust:
                raise AgentError("publisher_not_approved", 409)  # Withdrawn: never read (#1042).
            cache = source_cache(service, source)
            previous = load_json(cache) if cache.exists() else {"generation": 0}
            envelope = json.loads(_source_content(service, source))
            body = validate_catalog(
                envelope,
                trust,
                minimum_generation=previous["generation"],
                channels=source.get("channels", ["stable"]),
            )
            if source.get("publisher") and body["publisher"] != source["publisher"]:
                raise AgentError("catalogue_publisher_mismatch")  # Fixed per source, whatever else is approved.
            if (
                previous.get("generation") == body["generation"]
                and previous.get("digest")
                and previous["digest"] != digest(envelope)
            ):
                raise AgentError("catalogue_generation_content_changed")
            atomic_json(
                cache,
                {
                    "generation": body["generation"],
                    "digest": digest(envelope),
                    "envelope": envelope,
                    "checked_at": result["checked_at"],
                },
            )
            # The source's agent index (#1153): optional, and never what makes the source unavailable.
            agent_index.refresh(service, source, result["checked_at"])
        except Exception as error:  # noqa: BLE001 - one unverifiable source never hides the others
            entry.update(
                state="unavailable",
                error_code=error.code if isinstance(error, AgentError) else "catalogue_verification_failed",
            )
        result["sources"].append(entry)
    atomic_json(service.store.root / "catalogue-status.json", result)
    return result


def _cached_body(service: "DeploymentService", source: JSON) -> JSON | None:
    """A source's cached index, verified again; None when absent or no longer valid."""
    cache = source_cache(service, source)
    if not cache.exists():
        return None
    try:
        saved = load_json(cache)
        body = validate_catalog(
            saved["envelope"],
            service_trust(service),
            minimum_generation=saved["generation"],
            channels=source.get("channels", ["stable"]),
        )
    except (PackageError, AgentError, KeyError, OSError, ValueError, TypeError):
        return None  # A tampered or expired cache offers nothing.
    if source.get("publisher") and body.get("publisher") != source["publisher"]:
        return None
    return body


def _entries_of(service: "DeploymentService", body: JSON | None) -> list[JSON] | None:
    entries = body["entries"] if body is not None else None
    if not isinstance(entries, list):
        return None
    # A publisher registered on the page offers only apps, never the core (#1042).
    return [entry for entry in entries if entry_allowed(service.config, entry)]


def suite_view(suite: JSON) -> JSON:
    """One index suite in the shape the solver reads, whatever the index version (#1148).

    ``members`` maps each **required** member to the suite version; ``optional`` the optional
    ones. A v4 suite (``signed``) keeps its artifact, digest and the pinned member digests
    (``pinned``); a v3 suite has every member required and nothing pinned.
    """
    members = suite.get("members") or {}
    if suite.get("kind") != "suite":  # v3 (#1088): {app_id: version}, all required.
        return {**suite, "members": dict(members), "optional": {}, "pinned": {}, "signed": False}
    return {
        **suite,
        "members": {app_id: item["version"] for app_id, item in members.items() if not item["optional"]},
        "optional": {app_id: item["version"] for app_id, item in members.items() if item["optional"]},
        "pinned": {app_id: item["digest"] for app_id, item in members.items()},
        "signed": True,
    }


def _suites_of(service: "DeploymentService", body: JSON | None) -> list[JSON]:
    suites = body.get("suites", []) if body is not None else []
    if not isinstance(suites, list):
        return []
    return [suite_view(suite) for suite in suites if entry_allowed(service.config, {**suite, "kind": "suite"})]


def cached_entries(service: "DeploymentService", source: JSON) -> list[JSON] | None:
    """Entries of a source's cached index, verified again; None when absent or no longer valid."""
    return _entries_of(service, _cached_body(service, source))


def cached_suites(service: "DeploymentService", source: JSON) -> list[JSON]:
    """Suites of a source's cached index (#1088, #1148), verified again; [] for v1 and v2 indexes."""
    return _suites_of(service, _cached_body(service, source))


def _compatible(release: JSON, core: str, python_version: str, django_version: str) -> bool:
    # A core release replaces both the core and Django: its skeleton range checks the release
    # itself (as resolve_dependencies does), while upgrade-from eligibility lives in from_versions (#1124).
    if release["component_id"] == CORE_COMPONENT:
        checks = [("skeleton", release["version"]), ("python", python_version)]
    else:
        checks = [("skeleton", core), ("python", python_version), ("django", django_version)]
    try:
        return all(Version(value) in SpecifierSet(release["compatibility"][key]) for key, value in checks)
    except (InvalidSpecifier, InvalidVersion, KeyError, TypeError):
        return False


def _from_versions(release: JSON) -> str | None:
    try:
        value = release["migrations"]["from_versions"]
        SpecifierSet(value)
    except (InvalidSpecifier, KeyError, TypeError):
        return None
    return value if isinstance(value, str) else None


class Evaluation:
    """What the verified caches offer against the inventory (#493, #1090): pure, never online."""

    def __init__(self, service: "DeploymentService", inventory: JSON):
        self.inventory = inventory
        installed = {
            entry["manifest"]["app_id"]: entry["manifest"]["version"]
            for entry in inventory["apps"]
            if entry["state"] != "schema_retained"
        }
        self.core = core = inventory["core"]["version"]
        installed[CORE_COMPONENT] = core
        # Prefer the target runtime recorded by the active release over the agent's own.
        runtime = inventory.get("runtime") or {}
        python_version = runtime.get("python") or platform.python_version()
        self.django = runtime.get("django") or service.config.get("django_version", "6.1.3")
        self.releases: list[JSON] = []
        self.candidates: dict[str, dict[str, JSON]] = {}
        app_entries: list[JSON] = []
        self.suite_entries: list[JSON] = []
        self.expires_at: str | None = None  # The first expiry among the verified indexes (#1164).
        for source in service.catalogue_sources():
            body = _cached_body(service, source)  # Verified once per evaluation (#1164).
            if body is not None and isinstance(body.get("expires_at"), str):
                expiry = body["expires_at"]
                self.expires_at = expiry if self.expires_at is None else min(self.expires_at, expiry, key=_instant)
            self.suite_entries.extend({**suite, "source_id": source["id"]} for suite in _suites_of(service, body))
            for release in _entries_of(service, body) or []:
                if release.get("kind") == "app":
                    app_entries.append({**release, "source_id": source["id"]})
                compatible = _compatible(release, core, python_version, self.django)
                current = installed.get(release["component_id"])
                state = (
                    "incompatible"
                    if not compatible
                    else "current"
                    if current and Version(release["version"]) <= Version(current)
                    else "available"
                )
                self.releases.append(
                    {
                        "source_id": source["id"],
                        "component_id": release["component_id"],
                        "version": release["version"],
                        "state": state,
                        "notes": release["notes"],
                        "channel": release["channel"],
                        "digest": release["digest"],
                        "compatibility": release["compatibility"],
                    }
                )
                from_versions = _from_versions(release)
                if from_versions is not None:  # Same version from two sources: the first source wins.
                    self.candidates.setdefault(release["component_id"], {}).setdefault(
                        release["version"],
                        {
                            "version": release["version"],
                            "source_id": source["id"],
                            "from_versions": from_versions,
                            "compatible": state != "incompatible",
                        },
                    )
        self.apps = AppSets(
            inventory,
            app_entries,
            python=python_version,
            provided=provided_app_ids(service.config, service.backend, service.store),
            suites=self.suite_entries,
        )
        self.enforce_lines = not service.config.get("allow_version_jumps", False)

    def core_path(self) -> JSON:
        return core_path_with_apps(
            CORE_COMPONENT,
            self.core,
            list(self.candidates.get(CORE_COMPONENT, {}).values()),
            enforce_lines=self.enforce_lines,
            apps_state=self.apps.installed,
            solve=self.apps.solve,
        )

    def update_all(self) -> SetResolution:
        return self.apps.solve(self.core, self.apps.installed, "newest", django=self.django)[0]

    def suites(self) -> list[JSON]:
        return self.apps.suites(self.suite_entries, self.core, django=self.django)

    def result(self) -> JSON:
        paths = [self.core_path()]
        for entry in self.inventory["apps"]:
            if entry["state"] != "installed" or entry.get("origin") == "project-local":
                continue
            app_id = entry["manifest"]["app_id"]
            paths.append(
                component_path(
                    app_id,
                    "app",
                    entry["manifest"]["version"],
                    list(self.candidates.get(app_id, {}).values()),
                    enforce_lines=False,
                )
            )
        update_all = self.update_all()
        return {
            "releases": self.releases,
            "paths": paths,
            "suites": self.suites(),
            "apps_update_all": {
                "apps": [choice.as_dict() for choice in update_all.changes],
                "problems": [problem.as_dict() for problem in update_all.problems[:MAX_SET_PROBLEMS]],
            },
        }


def _instant(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)  # Unreadable: the cache expires at once.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


EVALUATION_CACHE = "_catalogue_evaluation"


def _evaluation_key(service: "DeploymentService", inventory: JSON) -> str:
    """What an evaluation depends on (#1164): the installed state, each source and its verified copy,
    the trusted publishers and the agent configuration. Any change gives another key."""
    sources = []
    for source in service.catalogue_sources():
        try:
            info = source_cache(service, source).stat()
            stamp: list[int] | None = [info.st_mtime_ns, info.st_size, info.st_ino]
        except OSError:
            stamp = None
        sources.append([source, stamp])
    material = {
        "inventory": inventory,
        "sources": sources,
        "trust": service_trust(service),
        # The agent runs with a Config (its values); tests may give the plain mapping.
        "config": getattr(service.config, "values", service.config),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


def evaluate(service: "DeploymentService") -> JSON:
    """Releases and update paths from the verified caches, against what is installed; never online.

    Kept in memory by the key of its inputs (#1164): two calls with nothing changed evaluate once,
    and any change of the installed state, a source, its verified copy, the publishers or the
    configuration evaluates again. Never past the first expiry of an index it used.
    """
    try:
        inventory = service.state()["inventory"]
    except AgentError as error:
        if error.code == "deployment_not_initialized":
            return {"releases": [], "paths": [], "suites": [], "apps_update_all": {"apps": [], "problems": []}}
        raise
    key = _evaluation_key(service, inventory)
    holder = service.__dict__.setdefault(EVALUATION_CACHE, {"lock": threading.Lock(), "entry": None})
    with holder["lock"]:
        entry = holder["entry"]
        if entry is not None and entry[0] == key and (entry[1] is None or datetime.now(UTC) < entry[1]):
            return copy.deepcopy(entry[2])
        evaluation = Evaluation(service, inventory)
        result = evaluation.result()
        until = _instant(evaluation.expires_at) if evaluation.expires_at else None
        holder["entry"] = (key, until, result)
        return copy.deepcopy(result)


def core_jump_skipped(service: "DeploymentService", inventory: JSON, target_version: str) -> list[str] | None:
    """Intermediate core versions skipped on a verified signed lineage to ``target_version``, or None (#1126)."""
    evaluation = Evaluation(service, inventory)
    return core_lineage_skipped(
        evaluation.core,
        target_version,
        list(evaluation.candidates.get(CORE_COMPONENT, {}).values()),
        enforce_lines=evaluation.enforce_lines,
    )


# A plan chosen from the catalogue (#1091): the web sends identifiers, the agent computes the set.

SET_KINDS: dict[str, tuple[str, ...]] = {
    "core_step": ("version", "source_id", "scope"),
    "app_install": ("component_id", "version", "source_id"),
    "apps_update_all": (),
    "suite_install": ("suite_id", "version", "source_id"),
    "suite_update": ("suite_id", "version", "source_id"),
    "suite_uninstall": ("suite_id",),
}
# Optional lists of app ids (#1140): the optional members chosen, the dropped members kept alone.
SET_LISTS: dict[str, tuple[str, ...]] = {"suite_install": ("optional",), "suite_update": ("optional", "keep")}
SET_SCOPES = ("required", "all")
MAX_SET_LIST = 64


MAX_ACCEPTED_DIGESTS = 32


def accepted_digests(body: object) -> tuple[list[JSON], str | None]:
    """The divergent digests accepted for a ``/plan-set`` (#1139): ``([{component_id, version, digest}], actor)``.

    Optional; each names one release and one digest, and an acceptance always names its actor.
    """
    if not isinstance(body, dict) or "accept_digests" not in body:
        return [], None
    values = body["accept_digests"]
    actor = body.get("actor_id")
    if not isinstance(values, list) or not 0 < len(values) <= MAX_ACCEPTED_DIGESTS or actor is None:
        raise AgentError("invalid_set_request")
    accepted = []
    for value in values:
        if (
            not isinstance(value, dict)
            or set(value) != {"component_id", "version", "digest"}
            or not all(isinstance(value[key], str) and 0 < len(value[key]) <= 128 for key in value)
            or not DIGEST.fullmatch(value["digest"])
        ):
            raise AgentError("invalid_set_request")
        accepted.append(dict(value))
    return accepted, identifier(actor)


def set_request(body: object) -> JSON:
    """The closed shape of a ``/plan-set`` body: a kind and its identifiers, never a set."""
    if isinstance(body, dict):
        body = {key: value for key, value in body.items() if key not in ("accept_digests", "actor_id")}
    if not isinstance(body, dict) or body.get("kind") not in SET_KINDS:
        raise AgentError("invalid_set_request")
    fields = SET_KINDS[body["kind"]]
    lists = SET_LISTS.get(body["kind"], ())
    if not {"kind", *fields} <= set(body) <= {"kind", *fields, *lists}:
        raise AgentError("unknown_fields")
    if not all(isinstance(body[name], str) and 0 < len(body[name]) <= 128 for name in fields):
        raise AgentError("invalid_set_request")
    if "scope" in body and body["scope"] not in SET_SCOPES:
        raise AgentError("invalid_set_request")
    for name in lists:
        if name in body and (
            not isinstance(body[name], list)
            or len(body[name]) > MAX_SET_LIST
            or len(set(body[name])) != len(body[name])
            or not all(isinstance(value, str) and 0 < len(value) <= 128 for value in body[name])
        ):
            raise AgentError("invalid_set_request")
    return {key: sorted(value) if isinstance(value, list) else value for key, value in body.items()}


def _unsatisfiable(resolution: SetResolution) -> AgentError:
    return AgentError(
        "set_unsatisfiable", 409, details=[problem.as_dict() for problem in resolution.problems[:MAX_SET_PROBLEMS]]
    )


def _app_action(changes: Sequence[JSON]) -> str:
    """``update`` when the set touches an installed app (and may bring new ones), else ``install``."""
    return "update" if any(change["action"] == "update" for change in changes) else "install"


def _first_core_step(path: JSON, version: str, source_id: str) -> JSON | None:
    """First step of ``path`` or of any reachable target matching ``(version, source_id)`` (#1124)."""
    candidates: list[list[JSON]] = [path.get("steps") or []]
    candidates.extend(target.get("steps") or [] for target in path.get("targets") or () if isinstance(target, dict))
    for steps in candidates:
        if steps and (steps[0]["version"], steps[0]["source_id"]) == (version, source_id):
            return steps[0]
    return None


def set_selection(service: "DeploymentService", request: JSON) -> JSON:
    """The plan a ``/plan-set`` request means, computed from the verified caches only (#1091).

    ``{action, fetch: [{component_id, version, source_id}], changes, core, suites, suite_plan,
    removals}``; ``core`` is the core version of a ``core_step``, else ``None``. ``suites`` lists
    the signed suites whose ``.sksuite`` is fetched first (#1148) and becomes a directive of the
    plan with the optional members chosen and the dropped members kept (#1140); ``suite_plan``
    holds the directives that need no package (a suite taken out) and ``removals`` the members
    the plan takes out. A suite moves as one unit: the solver pins every member to the suite's
    version. The web never sends the set: a request that no longer matches the cache is refused.
    """
    evaluation = Evaluation(service, service.state()["inventory"])
    kind = request["kind"]
    if kind == "suite_uninstall":
        return _suite_uninstall(evaluation, request["suite_id"])
    core: str | None = None
    wanted: dict[str, JSON] = {}  # suite_id -> the explicit choice of a suite_install or suite_update
    if kind == "core_step":
        path = evaluation.core_path()
        step = _first_core_step(path, request["version"], request["source_id"])
        if step is None:
            raise AgentError("set_step_not_first", 409)
        changes = step["apps"] if request["scope"] == "required" else step["apps_all"]
        if changes is None:
            raise AgentError("set_unavailable", 409)
        core = request["version"]
        fetch = [{"component_id": CORE_COMPONENT, "version": core, "source_id": request["source_id"]}]
    else:
        if kind == "apps_update_all":
            resolution = evaluation.update_all()
        elif kind == "app_install":
            component = request["component_id"]
            if component in evaluation.apps.installed or component == CORE_COMPONENT:
                raise AgentError("already_installed_or_wrong_action", 409)
            owner = evaluation.apps.member_suite(component)
            if owner is not None:  # A member is installed with its suite, never alone (#1140).
                raise member_refusal(owner["suite_id"], component, {owner["suite_id"]: owner})
            entry = evaluation.apps.index.get((component, request["version"]))
            if entry is None or entry["source_id"] != request["source_id"]:
                raise AgentError("invalid_catalogue_selection")
            resolution, _ = evaluation.apps.solve(
                evaluation.core,
                evaluation.apps.installed,
                "minimal",
                django=evaluation.django,
                required={component: request["version"]},
            )
        else:
            resolution, wanted = _suite_resolution(evaluation, request)
        if not resolution.ok:
            raise _unsatisfiable(resolution)
        changes = [choice.as_dict() for choice in resolution.changes]
        if not changes and not wanted:
            raise AgentError("nothing_to_update", 409)
        fetch = []
    apps = [change for change in changes if change.get("kind", "app") == "app"]
    moved = {change["component_id"]: change for change in changes if change.get("kind") == "suite"}
    suites, removals = _suite_directives(evaluation, moved, wanted)
    _check_dependents(evaluation, removals, [], moving={item["suite_id"] for item in suites})
    fetch += [
        {"component_id": change["component_id"], "version": change["version"], "source_id": change["source_id"]}
        for change in apps
    ]
    if kind == "core_step":
        action = "core_update"
    elif apps:
        action = _app_action(apps)
    else:
        action = "update" if any(item["installed"] for item in suites) else "install"
    return {
        "action": action,
        "fetch": fetch,
        "changes": changes,
        "core": core,
        "suites": [{key: item[key] for key in SUITE_FETCH} for item in suites],
        "suite_plan": [],
        "removals": removals,
    }


SUITE_FETCH = ("suite_id", "version", "source_id", "optional", "keep")


def _suite_resolution(evaluation: Evaluation, request: JSON) -> tuple[SetResolution, dict[str, JSON]]:
    """The set of a ``suite_install`` or ``suite_update`` and the explicit choice it names (#1140).

    A v3 suite (no package) still installs its members as apps of their own (#1088).
    """
    kind, suite_id = request["kind"], request["suite_id"]
    found = [
        suite
        for suite in evaluation.suite_entries
        if (suite["suite_id"], suite["version"], suite["source_id"])
        == (suite_id, request["version"], request["source_id"])
    ]
    if len(found) != 1:
        raise AgentError("invalid_catalogue_selection")
    suite = found[0]
    record = evaluation.apps.installed_suites.get(suite_id)
    if kind == "suite_install" and record is not None:
        raise AgentError("already_installed_or_wrong_action", 409)
    if kind == "suite_update" and (record is None or not suite["signed"]):
        raise AgentError("suite_not_installed", 409, details={"suite_id": suite_id})
    if not suite["signed"]:
        if request.get("optional"):
            raise AgentError("invalid_catalogue_selection")
        resolution, _ = evaluation.apps.solve(
            evaluation.core,
            evaluation.apps.installed,
            "minimal",
            django=evaluation.django,
            required=dict(suite["members"]),
        )
        return resolution, {}
    if record is not None and Version(suite["version"]) < Version(record["version"]):
        raise AgentError("downgrade_forbidden", 409)
    if "optional" in request:
        chosen = frozenset(request["optional"])
    else:
        chosen = frozenset(record["members"]["optional"] if record else ()) & frozenset(suite["optional"])
    if not chosen <= set(suite["optional"]):
        raise AgentError("invalid_catalogue_selection")
    keep = set(request.get("keep") or ())
    members = set(suite["members"]) | chosen
    leaving = set(_record_members(record)) - members
    if not keep <= leaving:
        raise AgentError("invalid_catalogue_selection")
    if (
        record is not None
        and suite["version"] == record["version"]
        and not leaving
        and chosen == set(record["members"]["optional"])
    ):
        raise AgentError("nothing_to_update", 409)
    resolution, _ = evaluation.apps.solve(
        evaluation.core,
        evaluation.apps.installed,
        "minimal",
        django=evaluation.django,
        required={suite_id: suite["version"], **{app_id: suite["optional"][app_id] for app_id in sorted(chosen)}},
        optional={suite_id: chosen},
    )
    return resolution, {
        suite_id: {
            "suite_id": suite_id,
            "version": suite["version"],
            "source_id": suite["source_id"],
            "optional": sorted(chosen),
            "keep": sorted(keep),
        }
    }


def _record_members(record: JSON | None) -> list[str]:
    if not record:
        return []
    return [*record["members"]["required"], *record["members"]["optional"]]


def _suite_directives(
    evaluation: Evaluation, moved: Mapping[str, JSON], wanted: Mapping[str, JSON]
) -> tuple[list[JSON], list[str]]:
    """The suites the plan fetches, each with its choice, and the members it takes out (#1140).

    A suite the solver moves keeps the optional members it has (those the new version still
    has); a member the new version no longer has, or an optional one left out, is removed with
    it unless the operator keeps it alone (``keep``).
    """
    result: list[JSON] = []
    removals: set[str] = set()
    for suite_id in sorted({*moved, *wanted}):
        record = evaluation.apps.installed_suites.get(suite_id)
        change = moved.get(suite_id)
        choice = wanted.get(suite_id)
        if choice is None:
            if change is None or change["source_id"] is None:
                continue
            entry = evaluation.apps.suite_entry(suite_id, change["version"], change["source_id"])
            # Installed: the optional members it has. Not yet (#1210): those installed on their own.
            having = _record_members(record) if record is not None else evaluation.apps.installed
            optional = sorted(set(having) & set(entry["optional"]))
            choice = {
                "suite_id": suite_id,
                "version": change["version"],
                "source_id": change["source_id"],
                "optional": optional,
                "keep": [],
            }
        entry = evaluation.apps.suite_entry(suite_id, choice["version"], choice["source_id"])
        members = set(entry["members"]) | set(choice["optional"])
        removals |= set(_record_members(record)) - members - set(choice["keep"])
        result.append({**choice, "installed": record["version"] if record else None})
    installed = {
        entry for entry in evaluation.apps.installed if evaluation.apps.installed[entry].get("kind") != "suite"
    }
    return result, sorted(removals & installed)


def _suite_uninstall(evaluation: Evaluation, suite_id: str) -> JSON:
    """Every member out with the suite (#1140); refused while an app or suite outside depends on them."""
    record = evaluation.apps.installed_suites.get(suite_id)
    if record is None:
        raise AgentError("suite_not_installed", 409, details={"suite_id": suite_id})
    removals = sorted(
        app_id for app_id in _record_members(record) if (evaluation.apps.installed.get(app_id) or {}).get("version")
    )
    _check_dependents(evaluation, removals, [suite_id])
    return {
        "action": "uninstall",
        "fetch": [],
        "changes": [],
        "core": None,
        "suites": [],
        "suite_plan": [{"suite_id": suite_id, "remove": True}],
        "removals": removals,
    }


def _check_dependents(
    evaluation: Evaluation, removals: Sequence[str], suites: Sequence[str], *, moving: set[str] | None = None
) -> None:
    """``installed_dependents`` when an app or suite that stays depends on what the plan takes out.

    A suite the plan moves (``moving``) no longer pins the members its new version leaves out.
    """
    gone = {*removals, *suites}
    skipped = gone | (moving or set())
    if not gone:
        return
    blocked = [
        {"code": "installed_dependents", "component": component, "dependency": dependency}
        for component, record in sorted(evaluation.apps.installed.items())
        if component not in skipped
        for dependency in sorted(record.get("dependencies") or {})
        if dependency in gone
    ]
    if blocked:
        raise AgentError("installed_dependents", 409, details=blocked[:MAX_SET_PROBLEMS])


MAX_SET_PROBLEMS = 64


class AppSets:
    """The installed apps and the catalogue app releases, solved against a core (#1090).

    Pure and offline: the state of the apps is ``{app_id: {version, dependencies, conflicts,
    compatibility, local}}``; each solve is memoized, because the core path, its targets and
    the suites ask the same question many times.
    """

    def __init__(
        self,
        inventory: JSON,
        entries: list[JSON],
        *,
        python: str,
        provided: tuple[str, ...],
        suites: Sequence[JSON] = (),
    ):
        self.python = python
        self.provided = provided
        # Signed suites are components of the set whose dependencies pin each member (#1140).
        self.suite_entries = [suite for suite in suites if suite.get("signed")]
        entries = _with_suite_dependencies(entries, self.suite_entries)
        self.entries = entries
        self.installed_suites: dict[str, JSON] = dict(inventory.get("suites") or {})
        self.index: dict[tuple[str, str], JSON] = {}
        for entry in entries:  # Same version from two sources: the first source wins.
            self.index.setdefault((entry["component_id"], entry["version"]), entry)
        self.installed: dict[str, JSON] = {}
        for entry in inventory["apps"]:
            if entry["state"] == "schema_retained":
                continue
            manifest = entry["manifest"]
            self.installed[manifest["app_id"]] = {
                "version": manifest["version"],
                "dependencies": manifest.get("dependencies", {}),
                "conflicts": manifest.get("conflicts", {}),
                "compatibility": manifest.get("compatibility", {}),
                "local": entry.get("origin") == "project-local" or entry["state"] == "project-local",
            }
        for suite_id, record in self.installed_suites.items():
            members = [app_id for app_id in _record_members(record) if app_id in self.installed]
            self.installed[suite_id] = {
                "version": record["version"],
                "dependencies": {
                    **(record.get("dependencies") or {}),
                    **{app_id: f"=={record['version']}" for app_id in members},
                },
                "conflicts": record.get("conflicts") or {},
                "compatibility": _suite_compatibility(record.get("compatibility")),
                "local": False,
                "kind": "suite",
            }
        # A suite not installed yet takes the optional members already installed on their own (#1210).
        self.optional_installed: dict[str, frozenset[str]] = {}
        for suite in self.suite_entries:
            if suite["suite_id"] not in self.installed_suites:
                alone = frozenset(app_id for app_id in suite["optional"] if app_id in self.installed)
                self.optional_installed[suite["suite_id"]] = (
                    self.optional_installed.get(suite["suite_id"], alone) | alone
                )
        self.optional_installed.update(
            {suite_id: frozenset(record["members"]["optional"]) for suite_id, record in self.installed_suites.items()}
        )
        self._memo: dict[tuple[object, ...], tuple[SetResolution, dict[str, JSON]]] = {}

    def member_suite(self, app_id: str) -> JSON | None:
        """The installed or indexed suite ``app_id`` is a member of, if any (#1140)."""
        for suite_id, record in sorted(self.installed_suites.items()):
            if app_id in _record_members(record):
                return {"suite_id": suite_id, "name": record.get("name") or suite_id}
        for suite in self.suite_entries:
            if app_id in suite["members"] or app_id in suite["optional"]:
                return {"suite_id": suite["suite_id"], "name": suite.get("name") or suite["suite_id"]}
        return None

    def suite_entry(self, suite_id: str, version: str, source_id: str) -> JSON:
        for suite in self.suite_entries:
            if (suite["suite_id"], suite["version"], suite["source_id"]) == (suite_id, version, source_id):
                return suite
        raise AgentError("invalid_catalogue_selection")

    def _suite_candidates(self, optional: Mapping[str, frozenset[str]]) -> list[JSON]:
        """Each signed suite as a set component: it depends on every member at its exact version."""
        result = []
        for suite in self.suite_entries:
            chosen = optional.get(suite["suite_id"], frozenset()) & set(suite["optional"])
            pins = {**suite["members"], **{app_id: suite["optional"][app_id] for app_id in chosen}}
            result.append(
                {
                    "kind": "suite",
                    "component_id": suite["suite_id"],
                    "version": suite["version"],
                    "source_id": suite["source_id"],
                    "digest": suite.get("digest"),
                    "dependencies": {
                        **(suite.get("dependencies") or {}),
                        **{app_id: f"=={version}" for app_id, version in pins.items()},
                    },
                    "conflicts": suite.get("conflicts") or {},
                    "compatibility": _suite_compatibility(suite.get("compatibility")),
                    "migrations": {"from_versions": ">=0"},  # A suite moves from any older version.
                }
            )
        return result

    def solve(
        self,
        core: str,
        state: dict[str, JSON],
        prefer: str,
        *,
        django: str | None = None,
        required: dict[str, str | None] | None = None,
        optional: Mapping[str, frozenset[str]] | None = None,
    ) -> tuple[SetResolution, dict[str, JSON]]:
        """The set for ``core`` from ``state``, and the state of the apps once it is applied.

        ``optional`` names, per suite, the optional members its new version pins (by default the
        ones installed).
        """
        selection = {**self.optional_installed, **(optional or {})}
        key = (
            core,
            prefer,
            django,
            tuple(sorted((app_id, record["version"]) for app_id, record in state.items())),
            tuple(sorted((required or {}).items())),
            tuple(sorted((suite_id, tuple(sorted(members))) for suite_id, members in selection.items())),
        )
        if key not in self._memo:
            suites = self._suite_candidates(selection)
            resolution = solve_component_set(
                core=core,
                python=self.python,
                django=django,
                installed=state,
                candidates=[*self.entries, *suites],
                provided=self.provided,
                required=required,
                prefer=prefer,
            )
            index = {**self.index, **{(entry["component_id"], entry["version"]): entry for entry in suites}}
            after = dict(state)
            for choice in resolution.changes:
                entry = index[(choice.component_id, choice.version)]
                after[choice.component_id] = {
                    "version": entry["version"],
                    "dependencies": entry.get("dependencies", {}),
                    "conflicts": entry.get("conflicts", {}),
                    "compatibility": entry["compatibility"],
                    "local": False,
                    "kind": entry.get("kind", "app"),
                }
            self._memo[key] = (resolution, after)
        return self._memo[key]

    def suites(self, suites: list[JSON], core: str, *, django: str | None) -> list[JSON]:
        """Per source and suite id, the newest version whose members install on ``core`` (#1093).

        ``state`` is ``installed`` (the suite, or every member of an unsigned one, at that version
        or newer), ``update`` (an installed suite with a newer version that resolves, #1140),
        ``partial``, ``available`` or ``incompatible`` (no version resolves; the newest one's
        problems). An installed suite whose source offers nothing newer stays ``installed``.
        """
        groups: dict[tuple[str, str], list[JSON]] = {}
        for suite in suites:
            groups.setdefault((suite["source_id"], suite["suite_id"]), []).append(suite)
        result: list[JSON] = []
        for _key, versions in sorted(groups.items()):
            versions.sort(key=lambda suite: Version(suite["version"]), reverse=True)
            newest = versions[0]
            record = self.installed_suites.get(newest["suite_id"]) if newest["signed"] else None
            if record is not None:
                versions = [suite for suite in versions if Version(suite["version"]) >= Version(record["version"])]
                if not versions or versions[0]["version"] == record["version"]:
                    result.append(self._installed_card(versions[0] if versions else None, record, newest))
                    continue
            chosen, resolution = versions[0], None
            for suite in versions:
                attempt, _ = self.solve(core, self.installed, "minimal", django=django, required=self._pins(suite))
                if attempt.ok:
                    chosen, resolution = suite, attempt
                    break
            if resolution is None:
                failed, _ = self.solve(core, self.installed, "minimal", django=django, required=self._pins(chosen))
                if record is not None:  # Installed, with a newer version that does not resolve here.
                    card = self._installed_card(None, record, newest)
                    result.append({**card, "blocked_version": newest["version"], "problems": _problems(failed)})
                    continue
                result.append(_suite_card(chosen, "incompatible", [], [], failed.problems))
                continue
            choices = {choice.component_id: choice for choice in resolution.choices}
            wanted = self._wanted(chosen)
            members = [
                {
                    "component_id": app_id,
                    "version": version,
                    "installed": (self.installed.get(app_id) or {}).get("version"),
                    "action": choices[app_id].action if app_id in choices else "keep",
                }
                for app_id, version in sorted(wanted.items())
            ]
            extra = [
                choice.as_dict()
                for choice in resolution.changes
                if choice.component_id not in wanted and choice.component_id != chosen["suite_id"]
            ]
            if record is not None:
                state = "update"
            else:
                kept = sum(member["action"] == "keep" for member in members)
                present = sum(member["installed"] is not None for member in members)
                state = (
                    "installed"
                    if kept == len(members) and not chosen["signed"]
                    else "partial"
                    if present
                    else "available"
                )
            card = _suite_card(chosen, state, members, extra, ())
            result.append(self._with_installed(card, chosen, record))
        return result

    def _pins(self, suite: JSON) -> dict[str, str | None]:
        if not suite["signed"]:
            return dict(suite["members"])
        return {suite["suite_id"]: suite["version"]}

    def _wanted(self, suite: JSON) -> dict[str, str]:
        """The members a version brings: required, and the optional ones installed now."""
        installed = self.optional_installed.get(suite["suite_id"], frozenset())
        return {
            **suite["members"],
            **{app_id: version for app_id, version in suite["optional"].items() if app_id in installed},
        }

    def _with_installed(self, card: JSON, suite: JSON | None, record: JSON | None) -> JSON:
        """The installed version, the optional members and those a new version drops (#1140)."""
        installed = set(_record_members(record))
        offered = set(suite["members"]) | set(suite["optional"]) if suite is not None else installed
        return {
            **card,
            "signed": bool(suite["signed"]) if suite is not None else True,
            "installed": record["version"] if record else None,
            "optional": [
                {"component_id": app_id, "version": version, "installed": app_id in installed}
                for app_id, version in sorted((suite or {}).get("optional", {}).items())
            ],
            "dropped": sorted(installed - offered),
        }

    def _installed_card(self, suite: JSON | None, record: JSON, origin: JSON) -> JSON:
        """An installed suite with nothing newer to apply; ``origin`` is its newest index entry."""
        members = [
            {
                "component_id": app_id,
                "version": record["version"],
                "installed": (self.installed.get(app_id) or {}).get("version"),
                "action": "keep",
            }
            for app_id in sorted(_record_members(record))
        ]
        card = {
            "suite_id": origin["suite_id"],
            "version": record["version"],
            "source_id": origin["source_id"],
            "name": record.get("name") or origin.get("name"),
            "description": origin.get("description", ""),
            "notes": origin.get("notes", ""),
            "state": "installed",
            "members": members,
            "extra": [],
            "problems": [],
        }
        return self._with_installed(card, suite, record)


def _problems(resolution: SetResolution) -> list[JSON]:
    return [problem.as_dict() for problem in resolution.problems[:MAX_SET_PROBLEMS]]


def _suite_compatibility(compatibility: object) -> JSON:
    """A suite's ranges in the shape the set solver checks; Django is checked by each member."""
    ranges = compatibility if isinstance(compatibility, dict) else {}
    return {"skeleton": ranges.get("skeleton") or ">=0", "python": ranges.get("python") or ">=0", "django": ">=0"}


def _with_suite_dependencies(entries: list[JSON], suites: Sequence[JSON]) -> list[JSON]:
    """Each app release a signed suite pins, depending on that suite at its version (#1210).

    A member never moves alone (#1140), but an app installed before its suite was signed (a v3
    suite, #1088) has no suite record to pin it: without this, the solver would pick its member
    version as an app of its own and the preview would refuse it with ``suite_member``. Only the
    same release (component, version and source) gets the dependency.
    """
    owners: dict[tuple[str, str, str | None], tuple[str, str]] = {}
    for suite in suites:
        for app_id, version in (*suite["members"].items(), *suite["optional"].items()):
            owners[(app_id, version, suite["source_id"])] = (suite["suite_id"], suite["version"])
    if not owners:
        return entries
    result = []
    for entry in entries:
        owner = owners.get((entry["component_id"], entry["version"], entry.get("source_id")))
        if owner is not None:
            entry = {**entry, "dependencies": {**(entry.get("dependencies") or {}), owner[0]: f"=={owner[1]}"}}
        result.append(entry)
    return result


def _suite_card(
    suite: JSON, state: str, members: list[JSON], extra: list[JSON], problems: Sequence[DependencyProblem]
) -> JSON:
    return {
        "suite_id": suite["suite_id"],
        "version": suite["version"],
        "source_id": suite["source_id"],
        "name": suite["name"],
        "description": suite["description"],
        "notes": suite["notes"],
        "state": state,
        "members": members,
        "extra": extra,
        "problems": [problem.as_dict() for problem in problems[:MAX_SET_PROBLEMS]],
    }


def scheduled_check(service: "DeploymentService") -> str:
    """One unattended check (#501): 'checked', 'skipped' or 'failed'; never raises, never downloads a package."""
    try:
        if not service.catalogue_sources():
            return "skipped"
        service.state()  # deployment_not_initialized: nothing to compare with yet.
        service.ensure_available()  # Never during maintenance, an operation or a preparation.
    except AgentError:
        return "skipped"
    except Exception as error:  # noqa: BLE001 - the periodic thread must survive anything
        log_internal_error(error)
        return "failed"
    try:
        refresh_sources(service)
    except Exception as error:  # noqa: BLE001 - one failed check never stops the next one
        if not isinstance(error, AgentError):
            log_internal_error(error)
        return "failed"
    return "checked"


def _agents(service: "DeploymentService") -> list[JSON]:
    """The newer agents of the verified agent indexes (#1153); never what fails the status."""
    try:
        return agent_index.offers(service)
    except Exception as error:  # noqa: BLE001 - the core and apps stay listed whatever happens here
        log_internal_error(error)
        return []


def check_updates(service: "DeploymentService") -> JSON:
    """Refresh every source, then evaluate: ``{checked_at, sources, releases, paths, agents}``."""
    return {**refresh_sources(service), **evaluate(service), "agents": _agents(service)}


CHECK_TRACKER = "_catalogue_check"


def _check_tracker(service: "DeploymentService") -> JSON:
    # dict.setdefault is atomic: two requests never get two trackers.
    return service.__dict__.setdefault(
        CHECK_TRACKER,
        {"lock": threading.Lock(), "running": False, "started_at": None, "finished_at": None, "error_code": None},
    )


def check_state(service: "DeploymentService") -> JSON:
    """The consultation the operator asked for (#1163): ``{state, started_at, finished_at, error_code}``."""
    tracker = _check_tracker(service)
    with tracker["lock"]:
        return {
            "state": "running" if tracker["running"] else "idle",
            "started_at": tracker["started_at"],
            "finished_at": tracker["finished_at"],
            "error_code": tracker["error_code"],
        }


def start_check(service: "DeploymentService") -> JSON:
    """Consult every source in the background (#1163) and answer at once: ``{"check": check_state}``.

    A consultation already running is followed, never doubled. The result lands where a
    synchronous check puts it (``catalogue-status.json`` and the verified copies), read by
    ``update_status``.
    """
    tracker = _check_tracker(service)
    with tracker["lock"]:
        if not tracker["running"]:
            tracker.update(running=True, started_at=now(), finished_at=None, error_code=None)
            threading.Thread(
                target=_run_check, args=(service, tracker), daemon=True, name="deployment-catalogue-check"
            ).start()
    return {"check": check_state(service)}


def _run_check(service: "DeploymentService", tracker: JSON) -> None:
    code = None
    try:
        refresh_sources(service)
    except AgentError as error:
        code = error.code
    except Exception as error:  # noqa: BLE001 - the thread reports the failure in the status
        log_internal_error(error)
        code = "catalogue_check_failed"
    finally:
        with tracker["lock"]:
            tracker.update(running=False, finished_at=now(), error_code=code)


def update_status(service: "DeploymentService") -> JSON:
    """The last refresh and a fresh evaluation of the cached indexes (#493); never online."""
    path = service.store.root / "catalogue-status.json"
    status = load_json(path) if path.exists() else {"checked_at": None, "sources": []}
    return {
        "checked_at": status.get("checked_at"),
        "sources": status.get("sources", []),
        "check": check_state(service),
        **evaluate(service),
        "agents": _agents(service),
    }


def _identity_conflict(manifest: JSON, component_id: str, version: str, entry: JSON) -> bool:
    return (
        manifest.get("app_id", manifest.get("component_id", manifest.get("suite_id"))) != component_id
        or manifest.get("version") != version
        or manifest.get("publisher") != entry["publisher"]
    )


def _verified_manifest(service: "DeploymentService", content: bytes) -> JSON:
    """The manifest of a package checked like any upload (#1139), without keeping it.

    Signature against the trust store, content, and the kinds a publisher may sign; a release
    package is checked as a release. Anything that fails is ``package_verification_failed``.
    """
    from uuid import uuid4

    from skeleton_protocol.archive import validate_package
    from skeleton_protocol.release import package_kind, validate_release
    from skeleton_protocol.suite_package import validate_suite_package

    from .publishers import require_kind
    from .storage import atomic_bytes

    maximum = service.config.get("max_upload_bytes", 128 * 1024 * 1024)
    if not content or len(content) > maximum:
        raise AgentError("invalid_upload_size", 413)
    temporary = service.store.root / "uploads" / f".{uuid4()}.check"
    atomic_bytes(temporary, content)
    try:
        trust = service_trust(service)
        try:
            kind = package_kind(temporary)
            if kind == "release":
                manifest = validate_release(temporary, trust, contract=ENVELOPE).manifest
            elif kind == "suite":
                manifest = validate_suite_package(temporary, trust, contract=ENVELOPE).manifest
            else:
                manifest = validate_package(temporary, trust, contract=ENVELOPE).manifest
        except PackageError:
            raise AgentError("package_verification_failed", 409) from None
        require_kind(service.config, manifest)
        return manifest
    finally:
        temporary.unlink(missing_ok=True)


def _digest_conflict(
    service: "DeploymentService", content: bytes, found: str, entry: JSON, source: JSON, accept_digest: str | None
) -> bool:
    """Whether a divergent digest goes on, accepted (#1139); otherwise the refusal to show.

    The package is verified in full first: a bad signature, an unknown publisher or another
    identity is refused by its own code, which no acceptance overrides. A verified package is
    refused with ``catalogue_artifact_hash_conflict`` and the two digests, ``overridable``; it
    goes on only when ``accept_digest`` names exactly the digest of these bytes.
    """
    manifest = _verified_manifest(service, content)
    if _identity_conflict(manifest, entry["component_id"], entry["version"], entry):
        raise AgentError("catalogue_artifact_identity_conflict", 409)
    if accept_digest == found:
        return True
    raise AgentError(
        "catalogue_artifact_hash_conflict",
        409,
        details=[
            {
                "code": "catalogue_artifact_hash_conflict",
                "component": entry["component_id"],
                "version": entry["version"],
                "publisher": entry["publisher"],
                "expected_digest": entry["digest"],
                "found_digest": found,
                "size": len(content),
                "source_id": source["id"],
                "overridable": True,
            }
        ],
    )


def _artifact_content(service: "DeploymentService", source: JSON, entry: JSON) -> tuple[bytes, JSON | None]:
    """The bytes of one catalogue artifact (app, release or suite package) and where they came from.

    An artifact already uploaded under the index digest is read from the store (#500). ``origin``
    is None for a local path source: the bytes go to the bus as a blob (#935).
    """
    stored = service.store.path("uploads", entry["digest"])
    maximum = service.config.get("max_upload_bytes", 128 * 1024 * 1024)
    origin: JSON | None = None
    if stored.is_file() and not stored.is_symlink() and stored.stat().st_size <= maximum:
        # Already uploaded (#500): no download, and the same verification as any upload below.
        content = stored.read_bytes()
    elif source.get("github"):
        tag, name = artifact_reference(entry["artifact"])
        private = bool(source.get("private"))
        github = GitHub(service.config, token_file=token_file_for(service, source))
        asset = find_asset(
            github.release_by_tag(source["github"], tag, private=private), name, missing="github_asset_missing"
        )
        content = github.download_asset(
            source["github"], asset, limit=service.config.get("max_upload_bytes", 128 * 1024 * 1024), private=private
        )
        origin = {"type": "github", "source": source["id"], "repository": source["github"], "tag": tag, "asset": name}
        if registered_private(service, source):
            origin = None  # Its token never leaves the primary: the other nodes get a blob (#1043).
    elif source.get("url"):
        parts = urlsplit(source["url"])
        location = urljoin(source["url"], entry["artifact"])
        content = service.fetch_bytes(
            location,
            service.config.get("max_upload_bytes", 128 * 1024 * 1024),
            origin=(parts.scheme, parts.hostname, parts.port),
        )
        origin = {"type": "url", "source": source["id"], "url": location}
    else:
        base = Path(source["path"]).parent.resolve()
        target = (base / entry["artifact"]).resolve()
        if (
            target == base
            or base not in target.parents
            or not target.is_file()
            or target.stat().st_size > service.config.get("max_upload_bytes", 128 * 1024 * 1024)
        ):
            raise AgentError("catalogue_artifact_path_rejected")
        content = target.read_bytes()
    return content, origin


def _verified_source(service: "DeploymentService", source_id: str) -> tuple[JSON, JSON]:
    """``(source, body)``: one catalogue source and its cached index, verified again before a fetch."""
    sources = [source for source in service.catalogue_sources() if source["id"] == source_id]
    if len(sources) != 1:
        raise AgentError("invalid_catalogue_selection")
    source = sources[0]
    trust = service_trust(service)
    if source.get("publisher") and source["publisher"] not in trust:
        raise AgentError("publisher_not_approved", 409)
    cache = source_cache(service, source)
    if not cache.exists():
        service.check_updates()
    saved = load_json(cache)
    try:
        body = validate_catalog(
            saved["envelope"],
            trust,
            minimum_generation=saved["generation"],
            channels=source.get("channels", ["stable"]),
        )
    except PackageError:
        raise AgentError("catalogue_verification_failed", 409) from None
    return source, body


def fetch_release(
    service: "DeploymentService",
    component_id: str,
    version: str,
    source_id: str,
    *,
    accept_digest: str | None = None,
    actor_id: object = None,
) -> JSON:
    """Download, verify and keep one release of a catalogue (#317).

    ``accept_digest`` (#1139) is the digest the administrator accepted for a package whose bytes
    differ from the index: honoured only for a fully verified package and only when it equals the
    digest of the bytes downloaded now. The agent's own update never passes it.
    """
    if accept_digest is not None and (not isinstance(accept_digest, str) or not DIGEST.fullmatch(accept_digest)):
        raise AgentError("invalid_catalogue_selection")
    if not isinstance(component_id, str) or not isinstance(version, str):
        raise AgentError("invalid_catalogue_selection")
    if component_id == AGENT_DISTRIBUTION:
        if accept_digest is not None:
            raise AgentError("invalid_catalogue_selection")  # The agent never accepts other bytes for itself.
        return agent_index.fetch(service, version, source_id)
    source, body = _verified_source(service, source_id)
    entries = [
        entry for entry in body["entries"] if entry["component_id"] == component_id and entry["version"] == version
    ]
    if len(entries) != 1:
        raise AgentError("catalogue_release_not_unique", 409)
    entry = entries[0]
    if source.get("publisher") and entry["publisher"] != source["publisher"]:
        raise AgentError("catalogue_publisher_mismatch", 409)
    if not entry_allowed(service.config, entry):
        raise AgentError("publisher_not_allowed_for_kind", 409)
    content, origin = _artifact_content(service, source, entry)
    found = hashlib.sha256(content).hexdigest()
    accepted = found != entry["digest"] and _digest_conflict(service, content, found, entry, source, accept_digest)
    result = service.upload(content, origin=origin)
    manifest = result["manifest"]
    if _identity_conflict(manifest, component_id, version, entry):
        raise AgentError("catalogue_artifact_identity_conflict", 409)
    if accepted:
        from . import digest_overrides

        kept = [result["digest"]]
        if isinstance(result.get("core"), dict) and isinstance(result["core"].get("digest"), str):
            kept.append(result["core"]["digest"])  # The core package a release package carries.
        result = {
            **result,
            "digest_override": digest_overrides.record(
                service,
                digests=kept,
                expected=entry["digest"],
                accepted=found,
                component_id=component_id,
                version=version,
                source_id=source["id"],
                publisher=entry["publisher"],
                actor_id=actor_id,
            ),
        }
        return result  # Other bytes may carry another signature than the index's: verified above.
    with ZipFile(service.store.path("uploads", result["digest"])) as archive:
        if archive.read("manifest.sig").decode("ascii") != entry["signature"]:
            raise AgentError("catalogue_artifact_signature_conflict", 409)
    return result


def fetch_suite(
    service: "DeploymentService",
    suite_id: str,
    version: str,
    source_id: str,
    *,
    accept_digest: str | None = None,
    actor_id: object = None,
) -> JSON:
    """Download, verify and keep the ``.sksuite`` of a v4 index suite (#1148).

    The suite package must carry the index digest (or the one the administrator accepted,
    #1139), a signature of a trusted publisher and exactly the members the index pins: each
    pinned member must be an app entry of the index with that digest. Returns the upload
    result with the pinned members (``members``: app_id -> ``{version, sha256, optional}``).
    """
    if accept_digest is not None and (not isinstance(accept_digest, str) or not DIGEST.fullmatch(accept_digest)):
        raise AgentError("invalid_catalogue_selection")
    if not isinstance(suite_id, str) or not isinstance(version, str):
        raise AgentError("invalid_catalogue_selection")
    source, body = _verified_source(service, source_id)
    suites = [suite for suite in body["suites"] if (suite["suite_id"], suite["version"]) == (suite_id, version)]
    if len(suites) != 1:
        raise AgentError("catalogue_release_not_unique", 409)
    entry = suites[0]
    if "artifact" not in entry:
        raise AgentError("suite_package_unavailable", 409)  # A v3 suite: no signed package to verify.
    if source.get("publisher") and entry["publisher"] != source["publisher"]:
        raise AgentError("catalogue_publisher_mismatch", 409)
    content, origin = _artifact_content(service, source, entry)
    found = hashlib.sha256(content).hexdigest()
    accepted = found != entry["digest"] and _digest_conflict(
        service, content, found, {**entry, "component_id": suite_id}, source, accept_digest
    )
    try:
        result = service.upload(content, origin=origin)
    except AgentError as error:
        if error.code == "package_verification_failed":
            raise AgentError("suite_signature_invalid", 409) from None
        raise
    manifest = result["manifest"]
    if result["kind"] != "suite" or (manifest["suite_id"], manifest["version"]) != (suite_id, version):
        raise AgentError("catalogue_artifact_identity_conflict", 409)
    members = {item["app_id"]: item for item in manifest["members"]}
    indexed = {app_id: member["digest"] for app_id, member in entry["members"].items()}
    if set(members) != set(indexed):
        raise AgentError("suite_member_set_mismatch", 409)
    if any(members[app_id]["sha256"] != digest_value for app_id, digest_value in indexed.items()):
        raise AgentError("suite_member_digest_mismatch", 409)
    entries = {(item["component_id"], item["version"]): item for item in body["entries"] if item["kind"] == "app"}
    for app_id, member in members.items():
        indexed_entry = entries.get((app_id, member["version"]))
        if indexed_entry is None:
            raise AgentError("suite_member_missing", 409, details={"component": app_id})
        if indexed_entry["digest"] != member["sha256"]:
            raise AgentError("suite_member_digest_mismatch", 409, details={"component": app_id})
    if accepted:
        from . import digest_overrides

        result = {
            **result,
            "digest_override": digest_overrides.record(
                service,
                digests=[result["digest"]],
                expected=entry["digest"],
                accepted=found,
                component_id=suite_id,
                version=version,
                source_id=source["id"],
                publisher=entry["publisher"],
                actor_id=actor_id,
            ),
        }
    else:
        with ZipFile(service.store.path("uploads", result["digest"])) as archive:
            if archive.read("manifest.sig").decode("ascii") != entry["signature"]:
                raise AgentError("catalogue_artifact_signature_conflict", 409)
    return {
        **result,
        "members": {
            app_id: {"version": item["version"], "sha256": item["sha256"], "optional": item["optional"]}
            for app_id, item in members.items()
        },
    }


def check_suite_member(suite: JSON, result: JSON) -> None:
    """Refuse a fetched member package that is not the one the verified suite pins (#1148)."""
    from skeleton_protocol.suite_package import check_member_package

    manifest = result.get("manifest") or {}
    code = check_member_package(
        suite["members"], suite["manifest"]["suite_id"], suite["manifest"]["version"], manifest, result.get("digest")
    )
    if code is not None:
        raise AgentError(code, 409, details={"component": manifest.get("app_id")})
