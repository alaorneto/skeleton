"""Structured dependency resolution for the core and installable applications.

This module never imports Django or application code, so the deployment agent, the
packaging CLI and the runtime share one resolver. Problems carry only identities,
version ranges and versions: never paths, payloads or secrets.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib.metadata import version as distribution_version
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from .contract import Contract, current
from .errors import PackageError
from .versioning import core_version, version_satisfies
from .wheels import marker_active, resolve_target_environment

CORE_COMPONENT_ID = "django-skeleton"

# Stable public codes; each keeps the message validate_dependency_graph always raised.
MESSAGES = {
    "wheel_pin_conflict": "Conflicting fixed Python dependency versions or builds.",
    "identity_collision": "Component identity collision.",
    "namespace_collision": "Application identity/namespace collision.",
    "incompatible_platform": "Incompatible {dependency} version for {component}.",
    "missing_dependency": "Missing or incompatible application dependency.",
    "incompatible_dependency_version": "Missing or incompatible application dependency.",
    "dependency_cycle": "Cyclic component dependency.",
    "conflicting_release": "Conflicting application releases.",
    "no_compatible_release": "No release of {component} is compatible with the target platform.",
    "project_local_incompatible": "Project application {component} is incompatible with the target platform.",
    "resolution_too_complex": "Too many combinations to resolve the application set.",
}


@dataclass(frozen=True)
class DependencyProblem:
    code: str
    component: str
    dependency: str | None = None
    required: str | None = None
    found: str | None = None
    path: tuple[str, ...] = ()

    @property
    def message(self) -> str:
        return MESSAGES[self.code].format(component=self.component, dependency=self.dependency)

    @property
    def summary(self) -> str:
        """One line for system checks and CLI output: code, components, ranges and versions."""
        text = f"{self.code}: {self.component}"
        if self.dependency:
            text += f" -> {self.dependency}"
        if self.required:
            text += f" {self.required}"
        if self.found:
            text += f" (found {self.found})"
        if self.path:
            text += " [" + " -> ".join(self.path) + "]"
        return text

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"code": self.code, "component": self.component}
        for name in ("dependency", "required", "found"):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        if self.path:
            data["path"] = list(self.path)
        return data


@dataclass(frozen=True)
class Resolution:
    order: tuple[str, ...]
    problems: tuple[DependencyProblem, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems

    def raise_for_problems(self) -> None:
        if self.problems:
            raise PackageError(self.problems[0].message)


def component_id(manifest: Mapping[str, Any]) -> str:
    return str(manifest.get("app_id", manifest.get("component_id")))


def resolve_dependencies(
    manifests: Iterable[Mapping[str, Any]],
    *,
    core: str | None = None,
    python: str | None = None,
    django: str | None = None,
    target_environment: Mapping[str, str] | None = None,
    provided: Iterable[str] = (),
    suites: Mapping[str, Mapping[str, Any]] | None = None,
    contract: Contract | None = None,
) -> Resolution:
    """Validate the core and all apps together, reporting every dependency problem.

    Malformed manifests and an inconsistent target description still raise
    PackageError immediately: they are input errors, not dependency problems.
    The order lists applications dependency-first, deterministically.
    provided lists the IDs of the first-party apps the target core installs (#254): they
    satisfy a dependency at the core's own version and never enter the order.
    suites maps each suite of the target to ``{version, dependencies, conflicts}`` (#1140): a
    dependency on a suite id is satisfied by the suite's version, and the suite's own
    dependencies and conflicts are checked like an app's.
    """
    validate = current(contract).manifest
    inventory = [validate(dict(value)) for value in manifests]
    selected_core = [m for m in inventory if m["kind"] == "core"]
    if len(selected_core) > 1:
        raise PackageError("Core component identity collision.")
    core = core or (selected_core[0]["version"] if selected_core else core_version()["version"])
    provided_ids = frozenset(provided)
    environment = resolve_target_environment(dict(target_environment) if target_environment is not None else None)
    python = python or environment["python_full_version"]
    if (
        target_environment
        and "python_full_version" in target_environment
        and Version(python) != Version(environment["python_full_version"])
    ):
        raise PackageError("Target Python version and marker environment disagree.")
    environment["python_full_version"] = python
    environment["python_version"] = ".".join(str(part) for part in Version(python).release[:2])
    django = django or distribution_version("Django")
    if selected_core and Version(selected_core[0]["version"]) != Version(core):
        raise PackageError("Core manifest version differs from the selected core.")

    problems: list[DependencyProblem] = []
    installed_suites = dict(suites or {})
    components: dict[str, Mapping[str, Any]] = {}
    labels: set[str] = set()
    packages: set[str] = set()
    pins: dict[str, tuple[str, str, str]] = {}
    for m in inventory:
        identity = component_id(m)
        if identity in provided_ids:
            # A third-party app never takes the identity of a first-party app (#254).
            problems.append(DependencyProblem("identity_collision", identity))
            continue
        for dependency in m["python_dependencies"]:
            if not marker_active(dependency.get("marker"), environment):
                continue
            name = canonicalize_name(dependency["name"])
            pin = (dependency["version"], dependency["sha256"])
            if name in pins and pins[name][:2] != pin:
                problems.append(
                    DependencyProblem(
                        "wheel_pin_conflict",
                        identity,
                        name,
                        required=pin[0],
                        found=pins[name][0],
                        path=(pins[name][2],),
                    )
                )
            else:
                pins[name] = (*pin, identity)
        if identity in components:
            problems.append(DependencyProblem("identity_collision", identity))
            continue
        if m["kind"] == "app":
            if m["app_label"] in labels or m["package_name"] in packages:
                problems.append(DependencyProblem("namespace_collision", identity))
                continue
            labels.add(m["app_label"])
            packages.add(m["package_name"])
        components[identity] = m
        for target, running in {"skeleton": core, "python": python, "django": django}.items():
            spec = m["compatibility"][target]
            if running is None or not version_satisfies(running, spec):
                problems.append(DependencyProblem("incompatible_platform", identity, target, spec, running))

    order: list[str] = []
    visited: set[str] = set()
    stack: list[str] = []
    reported_cycles: set[frozenset[str]] = set()

    def visit(identity: str) -> None:
        if identity in stack:
            cycle = (*stack[stack.index(identity) :], identity)
            key = frozenset(cycle)
            if key not in reported_cycles:
                reported_cycles.add(key)
                problems.append(DependencyProblem("dependency_cycle", identity, path=cycle))
            return
        if identity in visited:
            return
        stack.append(identity)
        manifest = components[identity]
        for dependency, spec in sorted(manifest["dependencies"].items()):
            target = components.get(dependency)
            if target is None and dependency in installed_suites:
                found = str(installed_suites[dependency]["version"])
                if not version_satisfies(found, spec):
                    problems.append(
                        DependencyProblem("incompatible_dependency_version", identity, dependency, spec, found)
                    )
                continue
            if target is None:
                if dependency in provided_ids:
                    # First-party apps ship in the core wheel at the core's own version (#66, #254).
                    if core is None or not version_satisfies(core, spec):
                        problems.append(
                            DependencyProblem("incompatible_dependency_version", identity, dependency, spec, core)
                        )
                    continue
                problems.append(DependencyProblem("missing_dependency", identity, dependency, spec))
                continue
            if not version_satisfies(target["version"], spec):
                problems.append(
                    DependencyProblem("incompatible_dependency_version", identity, dependency, spec, target["version"])
                )
            visit(dependency)
        for conflict, spec in sorted(manifest.get("conflicts", {}).items()):
            other = components.get(conflict)
            if other is not None and version_satisfies(other["version"], spec):
                problems.append(DependencyProblem("conflicting_release", identity, conflict, spec, other["version"]))
            elif other is None and conflict in provided_ids and core is not None and version_satisfies(core, spec):
                problems.append(DependencyProblem("conflicting_release", identity, conflict, spec, core))
        stack.pop()
        visited.add(identity)
        if manifest["kind"] == "app":
            order.append(identity)

    for identity in sorted(components):
        visit(identity)
    problems.extend(_suite_problems(installed_suites, components, provided_ids, core))
    return Resolution(tuple(order), tuple(problems))


def _suite_problems(
    suites: Mapping[str, Mapping[str, Any]],
    components: Mapping[str, Mapping[str, Any]],
    provided: frozenset[str],
    core: str | None,
) -> list[DependencyProblem]:
    """The dependencies and conflicts a target suite declares on apps or other suites (#1140)."""
    problems: list[DependencyProblem] = []

    def version_of(identity: str) -> str | None:
        if identity in components:
            return str(components[identity]["version"])
        if identity in suites:
            return str(suites[identity]["version"])
        return core if identity in provided else None

    for suite_id, suite in sorted(suites.items()):
        for dependency, spec in sorted((suite.get("dependencies") or {}).items()):
            found = version_of(dependency)
            if found is None:
                problems.append(DependencyProblem("missing_dependency", suite_id, dependency, spec))
            elif not version_satisfies(found, spec):
                problems.append(DependencyProblem("incompatible_dependency_version", suite_id, dependency, spec, found))
        for conflict, spec in sorted((suite.get("conflicts") or {}).items()):
            found = version_of(conflict)
            if found is not None and version_satisfies(found, spec):
                problems.append(DependencyProblem("conflicting_release", suite_id, conflict, spec, found))
    return problems


def dependents_of(manifests: Iterable[Mapping[str, Any]], app_ids: Iterable[str]) -> list[str]:
    """Return every component that transitively depends on app_ids, excluding them.

    Expects already validated manifests (inventory entries or verified artifacts).
    """
    targets = set(app_ids)
    reverse: dict[str, set[str]] = {}
    for manifest in manifests:
        identity = component_id(manifest)
        for dependency in manifest.get("dependencies", {}):
            reverse.setdefault(dependency, set()).add(identity)
    found: set[str] = set()
    pending = list(targets)
    while pending:
        for dependent in reverse.get(pending.pop(), ()):
            if dependent not in found and dependent not in targets:
                found.add(dependent)
                pending.append(dependent)
    return sorted(found)


def dependency_closure(manifests: Iterable[Mapping[str, Any]], app_id: str) -> list[str]:
    """Return every component app_id transitively requires, dependency-first, excluding it."""
    graph = {component_id(m): tuple(m.get("dependencies", {})) for m in manifests}
    order: list[str] = []
    seen: set[str] = {app_id}

    def visit(identity: str) -> None:
        for dependency in graph.get(identity, ()):
            if dependency not in seen:
                seen.add(dependency)
                visit(dependency)
                order.append(dependency)

    visit(app_id)
    return order


def catalog_candidates(
    entries: Iterable[Mapping[str, Any]],
    dependency: str,
    required: str,
    target: Mapping[str, str],
    *,
    limit: int = 3,
) -> list[Mapping[str, Any]]:
    """Catalogue entries for dependency inside required and compatible with target, newest first.

    target maps skeleton/python/django to the versions the release would run with.
    """
    matches = [
        entry
        for entry in entries
        if entry["component_id"] == dependency
        and version_satisfies(entry["version"], required)  # Pre-releases count (#256).
        and all(version_satisfies(version, entry["compatibility"][key]) for key, version in target.items())
    ]
    matches.sort(key=lambda entry: Version(entry["version"]), reverse=True)
    return matches[:limit]


# Choosing a compatible set of application versions for a target core (#1089).

SET_PREFERENCES = ("minimal", "newest")


@dataclass(frozen=True)
class SetChoice:
    """The version chosen for one component: keep the installed one, update it or install it.

    ``kind`` is ``app``, or ``suite`` for a suite of apps (#1140), whose members the suite pins.
    """

    component_id: str
    version: str
    action: str  # "keep" | "update" | "install"
    installed: str | None
    source_id: str | None  # None for "keep": nothing is downloaded.
    digest: str | None = None
    kind: str = "app"

    def as_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "version": self.version,
            "action": self.action,
            "installed": self.installed,
            "source_id": self.source_id,
            "digest": self.digest,
            "kind": self.kind,
        }


@dataclass(frozen=True)
class SetResolution:
    """A proposed application set (sorted by component_id), or the problems that prevent one."""

    choices: tuple[SetChoice, ...]
    problems: tuple[DependencyProblem, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def changes(self) -> tuple[SetChoice, ...]:
        return tuple(choice for choice in self.choices if choice.action != "keep")


@dataclass(frozen=True)
class _Option:
    """One version an application may take inside the set; keep options come from the installation."""

    version: Version
    text: str
    keep: bool
    dependencies: Mapping[str, str]
    conflicts: Mapping[str, str]
    source_id: str | None = None
    digest: str | None = None
    kind: str = "app"


class _BudgetExhaustedError(Exception):
    pass


def _satisfies(version: str, specifier: Any) -> bool:
    """version_satisfies that treats a malformed range or version as unsatisfied, never as an error."""
    try:
        return version_satisfies(version, specifier)
    except (ValueError, InvalidSpecifier, InvalidVersion, TypeError):
        return False


def _parse_version(value: Any) -> Version | None:
    try:
        return Version(str(value))
    except InvalidVersion:
        return None


def _platform_compatible(compatibility: Any, platform: Mapping[str, str | None]) -> bool:
    """Whether every platform range accepts the target; a target of None (offline Django) is not checked."""
    if not isinstance(compatibility, Mapping):
        return False
    return all(
        running is None or (key in compatibility and _satisfies(running, compatibility[key]))
        for key, running in platform.items()
    )


def _accepts_upgrade_from(entry: Mapping[str, Any], installed: str) -> bool:
    """Whether the release migrates from the installed version, as deployment_agent.paths checks it."""
    try:
        return SpecifierSet(entry["migrations"]["from_versions"]).contains(installed, prereleases=True)
    except (InvalidSpecifier, KeyError, TypeError):
        return False


def _catalogue_index(candidates: Iterable[Mapping[str, Any]]) -> dict[str, dict[Version, Mapping[str, Any]]]:
    """Index app and suite entries by component and version; the first source of a version wins.

    Entries without a dependencies key come from v1 catalogues: their requirements are unknown,
    so they can never be chosen. A suite entry (#1140) depends on each member at its exact version.
    """
    index: dict[str, dict[Version, Mapping[str, Any]]] = {}
    for entry in candidates:
        if entry.get("kind") not in ("app", "suite") or not isinstance(entry.get("dependencies"), Mapping):
            continue
        version = _parse_version(entry.get("version"))
        if version is not None:
            index.setdefault(str(entry.get("component_id")), {}).setdefault(version, entry)
    return index


def _entry_option(entry: Mapping[str, Any], version: Version) -> _Option:
    return _Option(
        version=version,
        text=str(entry["version"]),
        keep=False,
        dependencies=entry["dependencies"],
        conflicts=entry.get("conflicts") or {},
        source_id=entry.get("source_id"),
        digest=entry.get("digest"),
        kind=str(entry.get("kind")),
    )


class _SetSolver:
    """Backtracking search for one option per application, visiting the lowest component_id first."""

    def __init__(
        self,
        *,
        core: str,
        platform: Mapping[str, str | None],
        installed: Mapping[str, Mapping[str, Any]],
        catalogue: Mapping[str, Mapping[Version, Mapping[str, Any]]],
        provided: frozenset[str],
        required: Mapping[str, str | None],
        prefer: str,
        budget: int,
    ) -> None:
        self.core = core
        self.platform = platform
        self.installed = installed
        self.catalogue = catalogue
        self.provided = provided
        self.required = required
        self.prefer = prefer
        self.budget = budget
        self._options: dict[str, tuple[_Option, ...]] = {}
        self.first_conflict: DependencyProblem | None = None
        # Dependencies pulled in by some option that have no usable release at all, with their path.
        self.unavailable: dict[str, tuple[str, ...]] = {}

    def options(self, app_id: str) -> tuple[_Option, ...]:
        if app_id not in self._options:
            self._options[app_id] = self._build_options(app_id)
        return self._options[app_id]

    def _build_options(self, app_id: str) -> tuple[_Option, ...]:
        record = self.installed.get(app_id)
        pin = _parse_version(self.required[app_id]) if self.required.get(app_id) is not None else None
        releases = self.catalogue.get(app_id, {})
        if record is None:
            newer = [
                _entry_option(entry, version)
                for version, entry in releases.items()
                if _platform_compatible(entry.get("compatibility"), self.platform)
            ]
            keep = None
        else:
            current = _parse_version(record.get("version"))
            if current is None:
                return ()
            keep = None
            if _platform_compatible(record.get("compatibility"), self.platform):
                keep = _Option(
                    version=current,
                    text=str(record["version"]),
                    keep=True,
                    dependencies=record.get("dependencies") or {},
                    conflicts=record.get("conflicts") or {},
                    kind=str(record.get("kind") or "app"),
                )
            # A project-local app has no releases, and a suite never downgrades: an installed
            # version at or above the pin counts as keeping it.
            if record.get("local") or (pin is not None and current >= pin):
                return (keep,) if keep is not None and (pin is None or current >= pin) else ()
            newer = [
                _entry_option(entry, version)
                for version, entry in releases.items()
                if version > current
                and _accepts_upgrade_from(entry, str(record["version"]))
                and _platform_compatible(entry.get("compatibility"), self.platform)
            ]
        if pin is not None:
            # Below the pin the installed version no longer qualifies: only the pinned release does.
            keep = None
            newer = [option for option in newer if option.version == pin]
        newer.sort(key=lambda option: option.version, reverse=True)
        if keep is None:
            return tuple(newer)
        # Candidates are always newer than the installation, so "newest" tries keep last.
        return (keep, *newer) if self.prefer == "minimal" else (*newer, keep)

    def violation(self, app_id: str, option: _Option, chosen: Mapping[str, _Option]) -> DependencyProblem | None:
        """The first rule the option breaks against the choices already made, if any."""
        for dependency, spec in sorted(option.dependencies.items()):
            if dependency in chosen:
                found = chosen[dependency].text
            elif dependency in self.provided:
                found = self.core  # First-party apps run at the core's own version.
            else:
                continue  # Checked when the dependency itself is chosen.
            if not _satisfies(found, spec):
                return DependencyProblem(
                    "incompatible_dependency_version", app_id, dependency, spec, found, (app_id, dependency)
                )
        for other_id, other in sorted(chosen.items()):
            wanted = other.dependencies.get(app_id)
            if wanted is not None and not _satisfies(option.text, wanted):
                return DependencyProblem(
                    "incompatible_dependency_version", other_id, app_id, wanted, option.text, (other_id, app_id)
                )
            # Conflicts count in both directions: either side may declare them.
            for owner, target, rules, found in (
                (app_id, other_id, option.conflicts, other.text),
                (other_id, app_id, other.conflicts, option.text),
            ):
                if target in rules and _satisfies(found, rules[target]):
                    return DependencyProblem(
                        "conflicting_release", owner, target, rules[target], found, (owner, target)
                    )
        for conflict, spec in sorted(option.conflicts.items()):
            if conflict in self.provided and _satisfies(self.core, spec):
                return DependencyProblem("conflicting_release", app_id, conflict, spec, self.core, (app_id, conflict))
        return None

    def search(self, needed: Mapping[str, tuple[str, ...]], chosen: dict[str, _Option]) -> dict[str, _Option] | None:
        """Assign the lowest pending component_id; needed maps each app in the set to why it is there."""
        pending = sorted(set(needed) - set(chosen))
        if not pending:
            return dict(chosen)
        app_id = pending[0]
        options = self.options(app_id)
        if not options:
            self.unavailable.setdefault(app_id, needed[app_id])
        for option in options:
            self.budget -= 1
            if self.budget < 0:
                raise _BudgetExhaustedError
            problem = self.violation(app_id, option, chosen)
            if problem is not None:
                self.first_conflict = self.first_conflict or problem
                continue
            # A dependency that is neither installed nor provided joins the set, to be installed.
            grown = dict(needed)
            for dependency in sorted(option.dependencies):
                if dependency not in grown and dependency not in self.provided:
                    grown[dependency] = (*needed[app_id], dependency)
            chosen[app_id] = option
            result = self.search(grown, chosen)
            if result is not None:
                return result
            del chosen[app_id]
        return None

    def choice(self, app_id: str, option: _Option) -> SetChoice:
        record = self.installed.get(app_id)
        installed = str(record["version"]) if record is not None else None
        if option.keep:
            return SetChoice(app_id, option.text, "keep", installed, None, kind=option.kind)
        action = "update" if record is not None else "install"
        return SetChoice(app_id, option.text, action, installed, option.source_id, option.digest, option.kind)

    def unavailable_problem(self, app_id: str, path: tuple[str, ...] = ()) -> DependencyProblem:
        record = self.installed.get(app_id)
        installed = str(record["version"]) if record is not None else None
        code = "project_local_incompatible" if record is not None and record.get("local") else "no_compatible_release"
        return DependencyProblem(code, app_id, "skeleton", self.core, installed, path)


def solve_component_set(
    *,
    core: str,
    python: str,
    django: str | None,
    installed: Mapping[str, Mapping[str, Any]],
    candidates: Iterable[Mapping[str, Any]],
    provided: Iterable[str] = (),
    required: Mapping[str, str | None] | None = None,
    prefer: str = "minimal",
    budget: int = 20_000,
) -> SetResolution:
    """Choose one version per application so the whole set runs on the target core.

    installed maps each app_id (the caller already leaves out schema_retained apps) to its
    version, dependencies, conflicts, compatibility and local flag. candidates are catalogue
    entries with their source_id; only kind "app" and "suite" entries that carry dependencies
    are used (a suite entry depends on each member at ``==<version>``, #1140; an installed suite
    carries ``kind: "suite"``).
    provided lists the first-party apps of the target core, which count at the core's version.
    required pins suite members to an exact version (None accepts any) and never downgrades.
    prefer "minimal" keeps what already works; "newest" takes the newest releases that work.
    django None skips the Django ranges (offline path).

    The result depends only on the inputs, not on their order, except that the first source
    of a duplicated (component_id, version) wins. It is a proposal: the agent still validates
    the verified manifests before applying it.
    """
    if prefer not in SET_PREFERENCES:
        raise ValueError(f"prefer must be one of {SET_PREFERENCES}.")
    provided_ids = frozenset(provided)
    required = dict(required or {})
    solver = _SetSolver(
        core=core,
        platform={"skeleton": core, "python": python, "django": django},
        installed=installed,
        catalogue=_catalogue_index(candidates),
        provided=provided_ids,
        required=required,
        prefer=prefer,
        budget=budget,
    )
    needed = {app_id: (app_id,) for app_id in sorted({*installed, *required}) if app_id not in provided_ids}

    # An application with no usable option fails every set: report all of them without searching.
    unavailable = [solver.unavailable_problem(app_id) for app_id in needed if not solver.options(app_id)]
    if unavailable:
        return SetResolution((), tuple(unavailable))
    try:
        chosen = solver.search(needed, {})
    except _BudgetExhaustedError:
        return SetResolution((), (DependencyProblem("resolution_too_complex", "*"),))
    if chosen is not None:
        return SetResolution(tuple(solver.choice(app_id, chosen[app_id]) for app_id in sorted(chosen)))
    if solver.first_conflict is not None:
        return SetResolution((), (solver.first_conflict,))
    return SetResolution(
        (), tuple(solver.unavailable_problem(app_id, path) for app_id, path in sorted(solver.unavailable.items()))
    )
