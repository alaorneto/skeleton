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

from skeleton_protocol.versioning import adjacent_release_line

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


def _entry_line(entry: JSON) -> tuple[int, int]:
    parsed = Version(entry["version"])
    return parsed.major, parsed.minor


def core_lineage(installed: str, entries: Sequence[JSON], *, enforce_lines: bool) -> list[list[JSON]]:
    """Reachable core release lines from ``installed``, newest patch first within each line (#1125).

    Every link obeys ``from_versions``, runtime compatibility and (when ``enforce_lines``)
    adjacent release lines. A missing intermediate line stops the lineage so gaps are never skipped.
    """
    installed_v = Version(installed)
    installed_line = (installed_v.major, installed_v.minor)
    newer = _newer(installed_v, entries)
    groups: list[list[JSON]] = []
    same = sorted(
        (
            entry
            for entry in newer
            if _entry_line(entry) == installed_line and _eligible(entry, installed_v, enforce_lines=enforce_lines)
        ),
        key=lambda entry: Version(entry["version"]),
        reverse=True,
    )
    if same:
        groups.append(same)
    current_line = installed_line
    anchors: list[Version] = [installed_v, *(Version(entry["version"]) for entry in same)]
    while len(groups) < MAX_STEPS:
        by_line: dict[tuple[int, int], list[JSON]] = {}
        for entry in newer:
            line = _entry_line(entry)
            if line <= current_line:
                continue
            if any(_eligible(entry, anchor, enforce_lines=enforce_lines) for anchor in anchors):
                by_line.setdefault(line, []).append(entry)
        if not by_line:
            break
        next_line = min(by_line)
        ordered = sorted(by_line[next_line], key=lambda entry: Version(entry["version"]), reverse=True)
        groups.append(ordered)
        current_line = next_line
        next_anchors = [Version(entry["version"]) for entry in ordered]
        anchors = next_anchors if enforce_lines else [*anchors, *next_anchors]
    return groups


def _skipped_between(
    source: Version,
    source_group: int,
    target_group: int,
    target_entry: JSON,
    groups: Sequence[Sequence[JSON]],
    *,
    enforce_lines: bool,
) -> list[str]:
    """Representative intermediate versions skipped between ``source`` and ``target_entry`` (#1125)."""
    if _eligible(target_entry, source, enforce_lines=enforce_lines):
        return []
    source_line = (source.major, source.minor)
    skipped: list[str] = []
    for index in range(source_group + 1, target_group):
        group = groups[index]
        if _entry_line(group[0]) == source_line:
            next_group = groups[index + 1]
            if any(_eligible(candidate, source, enforce_lines=enforce_lines) for candidate in next_group):
                continue
        skipped.append(group[0]["version"])
    return skipped


def core_lineage_skipped(
    installed: str, target: str, entries: Sequence[JSON], *, enforce_lines: bool
) -> list[str] | None:
    """Versions skipped between ``installed`` and ``target`` on a verified lineage, or ``None`` (#1126).

    Returns ``[]`` when ``target`` is directly eligible, a nonempty list when ``target`` is
    reached through an unbroken verified lineage, and ``None`` when ``target`` is not reachable.
    """
    try:
        installed_v, target_v = Version(installed), Version(target)
    except (InvalidVersion, TypeError):
        return None
    if target_v <= installed_v:
        return None
    groups = core_lineage(installed, entries, enforce_lines=enforce_lines)
    for index, group in enumerate(groups):
        for entry in group:
            if Version(entry["version"]) == target_v:
                return _skipped_between(installed_v, -1, index, entry, groups, enforce_lines=enforce_lines)
    return None


def _step_payload(entry: JSON, minimal: Any, newest: Any, skipped: list[str]) -> JSON:
    step: JSON = {
        "version": entry["version"],
        "source_id": entry["source_id"],
        "apps": _changes(minimal),
        "apps_all": _changes(newest) if newest.ok else None,
    }
    if skipped:
        step["skipped_versions"] = skipped
    return step


def _choose_in_group(group: Sequence[JSON], state: Any, solve: Solve) -> tuple[JSON, Any, Any, Any] | None:
    for entry in group:
        resolution, after = solve(entry["version"], state, "minimal")
        if resolution.ok:
            newest, _ = solve(entry["version"], state, "newest")
            return entry, resolution, newest, after
    return None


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
    """Core path jumping directly to the newest lineage version with compatible apps (#1090, #1125).

    Each reachable line of the unbroken core lineage is tried directly from the installed apps
    first (1 step, recording ``skipped_versions`` when intermediate lines are crossed); only when
    an app's own ``from_versions`` prevents a direct jump does a target fall back to stepping
    through an earlier reachable target. Every line that resolves enters ``targets``, and the
    default ``steps`` lead to the newest one. When newer lineage versions remain without a
    compatible app set, ``blocked`` is ``apps_incompatible`` on the newest lineage version.
    """
    installed_v = Version(installed)
    base = component_path(component_id, "core", installed, entries, enforce_lines=enforce_lines)
    newer = _newer(installed_v, entries)
    groups = core_lineage(installed, entries, enforce_lines=enforce_lines)
    reached: list[dict[str, Any]] = []
    for group_index, group in enumerate(groups):
        direct = _choose_in_group(group, apps_state, solve)
        if direct is not None:
            entry, minimal, newest, after = direct
            skipped = _skipped_between(installed_v, -1, group_index, entry, groups, enforce_lines=enforce_lines)
            reached.append(
                {
                    "group_index": group_index,
                    "version": entry["version"],
                    "steps": [_step_payload(entry, minimal, newest, skipped)],
                    "state": after,
                }
            )
            continue
        for previous in sorted(reached, key=lambda item: (len(item["steps"]), -item["group_index"])):
            chained = _choose_in_group(group, previous["state"], solve)
            if chained is None:
                continue
            entry, minimal, newest, after = chained
            skipped = _skipped_between(
                Version(previous["version"]),
                previous["group_index"],
                group_index,
                entry,
                groups,
                enforce_lines=enforce_lines,
            )
            reached.append(
                {
                    "group_index": group_index,
                    "version": entry["version"],
                    "steps": [*previous["steps"], _step_payload(entry, minimal, newest, skipped)],
                    "state": after,
                }
            )
            break
    steps = reached[-1]["steps"] if reached else []
    current = Version(reached[-1]["version"]) if reached else installed_v
    state = reached[-1]["state"] if reached else apps_state
    path: JSON = {**base, "steps": steps}
    lineage_top = groups[-1][0] if groups else None
    if lineage_top is not None and current < Version(lineage_top["version"]):
        resolution, _ = solve(lineage_top["version"], state, "minimal")
        path["blocked"] = "apps_incompatible"
        path["blocking"] = {
            "version": lineage_top["version"],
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
        path["targets"] = [{"version": item["version"], "steps": item["steps"]} for item in reached]
    return path
