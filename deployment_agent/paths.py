"""Update paths (#493): the ordered versions from the installed one to the newest reachable, and
to a version the operator chose (#653).

Pure: no network and no disk. Always taking the highest eligible version is what lets a patch be
skipped while a minor line is not: from 0.5.2, with 0.5.3, 0.6.0 and 0.6.4 accepting >=0.5.0, the
step is 0.6.4.
"""

from collections.abc import Callable, Sequence
from typing import Any

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from skeleton.versioning import adjacent_release_line

from .types import JSON

MAX_STEPS = 32


def _eligible(entry: JSON, current: Version, *, enforce_lines: bool) -> bool:
    try:
        version = Version(entry["version"])
        accepted = SpecifierSet(entry["from_versions"]).contains(str(current), prereleases=True)
    except (InvalidSpecifier, InvalidVersion, KeyError, TypeError):
        return False
    return (
        version > current
        and bool(entry.get("compatible"))
        and accepted
        and (not enforce_lines or adjacent_release_line(str(current), entry["version"]))
    )


def _newer(installed: Version, entries: Sequence[JSON]) -> list[JSON]:
    newer = []
    for entry in entries:
        try:
            if Version(entry["version"]) > installed:
                newer.append(entry)
        except (InvalidVersion, KeyError, TypeError):
            continue
    return newer


def _walk(
    installed: Version, newer: Sequence[JSON], *, enforce_lines: bool, ceiling: Version | None = None
) -> list[JSON]:
    """The steps from ``installed``, always the highest eligible version not above ``ceiling``."""
    current = installed
    steps: list[JSON] = []
    while len(steps) < MAX_STEPS:
        eligible = [
            entry
            for entry in newer
            if _eligible(entry, current, enforce_lines=enforce_lines)
            and (ceiling is None or Version(entry["version"]) <= ceiling)
        ]
        if not eligible:
            break
        chosen = max(eligible, key=lambda entry: Version(entry["version"]))
        steps.append({"version": chosen["version"], "source_id": chosen["source_id"]})
        current = Version(chosen["version"])
    return steps


def steps_to(installed: str, entries: Sequence[JSON], target: str, *, enforce_lines: bool) -> list[JSON] | None:
    """The steps from ``installed`` to exactly ``target`` (#653), or ``None`` when it is not reachable.

    The walk is the same as the path to the newest, capped at the target: a patch is skipped, a
    minor line never is. A target that is not newer, not published or not compatible is ``None``.
    """
    try:
        current, wanted = Version(installed), Version(target)
    except (InvalidVersion, TypeError):
        return None
    steps = _walk(current, _newer(current, entries), enforce_lines=enforce_lines, ceiling=wanted)
    return steps if steps and Version(steps[-1]["version"]) == wanted else None


def reachable_targets(installed: str, entries: Sequence[JSON], *, enforce_lines: bool) -> list[JSON]:
    """The versions an operator may choose as target (#653): ``[{version, steps}]``, oldest first.

    One per release line, its newest compatible version, when the walk reaches it: an older patch
    of a line is never a target, because the newest of the same line replaces it.
    """
    current = Version(installed)
    newest: dict[tuple[int, int], Version] = {}
    for entry in _newer(current, entries):
        if not entry.get("compatible"):
            continue
        version = Version(entry["version"])
        line = (version.major, version.minor)
        if line not in newest or version > newest[line]:
            newest[line] = version
    targets = []
    for line in sorted(newest):
        steps = steps_to(installed, entries, str(newest[line]), enforce_lines=enforce_lines)
        if steps is not None:
            targets.append({"version": steps[-1]["version"], "steps": steps})
    return targets


def component_path(
    component_id: str,
    kind: str,
    installed: str,
    entries: Sequence[JSON],
    *,
    enforce_lines: bool,
    with_targets: bool = False,
) -> JSON:
    """``{component_id, kind, installed, latest, steps, blocked}`` of one component.

    ``entries`` are ``{version, source_id, from_versions, compatible}`` without repeated versions.
    ``blocked`` is ``incompatible_runtime`` when no newer entry fits the runtime, or
    ``missing_intermediate_release`` when the newest cannot be reached one line at a time.
    ``with_targets`` adds ``targets``, the versions an operator may choose (#653, core only).
    """
    newer = _newer(Version(installed), entries)
    steps = _walk(Version(installed), newer, enforce_lines=enforce_lines)
    current = Version(steps[-1]["version"]) if steps else Version(installed)
    latest = max(newer, key=lambda entry: Version(entry["version"]))["version"] if newer else None
    blocked = None
    if latest is not None and current < Version(latest):
        remaining = [entry for entry in newer if Version(entry["version"]) > current]
        blocked = (
            "incompatible_runtime"
            if not any(entry.get("compatible") for entry in remaining)
            else "missing_intermediate_release"
        )
    path: JSON = {
        "component_id": component_id,
        "kind": kind,
        "installed": installed,
        "latest": latest,
        "steps": steps,
        "blocked": blocked,
    }
    if with_targets:
        path["targets"] = reachable_targets(installed, entries, enforce_lines=enforce_lines)
    return path


# The core path checked against the installed apps, step by step (#1090).

#: ``solve(core_version, apps_state, prefer) -> (resolution, apps_state_after)``, where
#: ``resolution`` is a ``SetResolution`` of ``skeleton.system.dependencies``.
Solve = Callable[[str, Any, str], tuple[Any, Any]]
MAX_BLOCKING_PROBLEMS = 64


def _changes(resolution: Any) -> list[JSON]:
    return [choice.as_dict() for choice in resolution.changes]


def _walk_with_apps(
    installed: Version,
    newer: Sequence[JSON],
    apps_state: Any,
    solve: Solve,
    *,
    enforce_lines: bool,
    ceiling: Version | None = None,
) -> tuple[list[JSON], Version, Any]:
    """Like ``_walk``, but a version is a step only when the installed apps have a compatible set.

    From the highest eligible version down, the first one whose minimal set resolves is taken;
    the apps then advance to that set, so the next step starts from them.
    """
    current, state = installed, apps_state
    steps: list[JSON] = []
    while len(steps) < MAX_STEPS:
        eligible = sorted(
            (
                entry
                for entry in newer
                if _eligible(entry, current, enforce_lines=enforce_lines)
                and (ceiling is None or Version(entry["version"]) <= ceiling)
            ),
            key=lambda entry: Version(entry["version"]),
            reverse=True,
        )
        chosen = None
        for entry in eligible:
            resolution, after = solve(entry["version"], state, "minimal")
            if resolution.ok:
                chosen = (entry, resolution, after)
                break
        if chosen is None:
            break
        entry, resolution, after = chosen
        newest, _ = solve(entry["version"], state, "newest")
        steps.append(
            {
                "version": entry["version"],
                "source_id": entry["source_id"],
                "apps": _changes(resolution),
                "apps_all": _changes(newest) if newest.ok else None,
            }
        )
        current, state = Version(entry["version"]), after
    return steps, current, state


def core_path_with_apps(
    component_id: str,
    installed: str,
    entries: Sequence[JSON],
    *,
    enforce_lines: bool,
    apps_state: Any,
    solve: Solve,
    with_targets: bool = True,
) -> JSON:
    """The core path of ``component_path``, where every step brings a compatible set of the apps.

    Each step adds ``apps`` (the minimal changes: updates and new dependencies) and ``apps_all``
    (the newest compatible versions, ``None`` when that set does not resolve). When a newer core
    is reachable by the line rule but the apps have no compatible set for it, ``blocked`` is
    ``apps_incompatible`` and ``blocking`` names that version and the problems. A target is
    offered only when every step up to it has a set.
    """
    base = component_path(component_id, "core", installed, entries, enforce_lines=enforce_lines)
    newer = _newer(Version(installed), entries)
    steps, current, state = _walk_with_apps(Version(installed), newer, apps_state, solve, enforce_lines=enforce_lines)
    path: JSON = {**base, "steps": steps}
    waiting = [entry for entry in newer if _eligible(entry, current, enforce_lines=enforce_lines)]
    if waiting:
        first = max(waiting, key=lambda entry: Version(entry["version"]))
        resolution, _ = solve(first["version"], state, "minimal")
        path["blocked"] = "apps_incompatible"
        path["blocking"] = {
            "version": first["version"],
            "problems": [problem.as_dict() for problem in resolution.problems[:MAX_BLOCKING_PROBLEMS]],
        }
    elif base["latest"] is not None and current < Version(base["latest"]):
        remaining = [entry for entry in newer if Version(entry["version"]) > current]
        path["blocked"] = (
            "incompatible_runtime"
            if not any(entry.get("compatible") for entry in remaining)
            else "missing_intermediate_release"
        )
    else:
        path["blocked"] = None
    if with_targets:
        path["targets"] = _targets_with_apps(installed, newer, apps_state, solve, enforce_lines=enforce_lines)
    return path


def _targets_with_apps(
    installed: str, newer: Sequence[JSON], apps_state: Any, solve: Solve, *, enforce_lines: bool
) -> list[JSON]:
    """One target per release line, its newest version reached with a compatible app set at every step."""
    lines: dict[tuple[int, int], Version] = {}
    for entry in newer:
        if not entry.get("compatible"):
            continue
        version = Version(entry["version"])
        line = (version.major, version.minor)
        if line not in lines or version > lines[line]:
            lines[line] = version
    targets: list[JSON] = []
    for line in sorted(lines):
        steps, current, _ = _walk_with_apps(
            Version(installed), newer, apps_state, solve, enforce_lines=enforce_lines, ceiling=lines[line]
        )
        if steps and (current.major, current.minor) == line and current not in [Version(t["version"]) for t in targets]:
            targets.append({"version": str(steps[-1]["version"]), "steps": steps})
    return targets
