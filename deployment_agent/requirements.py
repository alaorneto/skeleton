"""What the apps of a plan need from this instance, checked before anything starts (#1546).

The apps say it in their manifests (``runtime.requirements``, ``skeleton_protocol.requirements``); the
agent looks at the instance as the web will read it and refuses the plan when something required is
missing, first in the quick checks of the preview, then in its preparation and once more right before
the maintenance. The set judged is the one the plan leaves installed: an app that leaves asks nothing.

What the agent says is the name, the level and the state of each requirement, and the sentence the app
wrote about it. Never a value.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skeleton_protocol import requirements as protocol

from .config import effective_runtime_setting, read_environment
from .storage import AgentError, load_json
from .types import JSON, StrPath

if TYPE_CHECKING:
    from .backends import Backend
    from .config import Config

UNMET = "instance_requirements_unmet"
MAX_NAMES = 3


def installed(inventory: Mapping[str, Any]) -> list[JSON]:
    """The manifests of the apps whose code is installed; a retained schema runs no code."""
    return [
        entry["manifest"]
        for entry in inventory.get("apps") or ()
        if entry.get("state") != "schema_retained" and isinstance(entry.get("manifest"), dict)
    ]


def target(inventory: Mapping[str, Any], packages: Iterable[JSON], removals: Iterable[str]) -> list[JSON]:
    """The manifests the plan leaves installed: today's, replaced by its packages, less its removals."""
    apps = {manifest.get("app_id"): manifest for manifest in installed(inventory)}
    apps.update({manifest["app_id"]: manifest for manifest in packages if manifest.get("app_id")})
    for app_id in removals:
        apps.pop(app_id, None)
    return list(apps.values())


def evaluate(config: Config | Mapping[str, Any], manifests: Sequence[JSON]) -> list[JSON]:
    """The verdict on each requirement; the instance is only read when an app asks for something."""
    if not any(protocol.declared(manifest) for manifest in manifests):
        return []
    path = config.get("runtime_env_file")
    runtime = read_environment(path) if path else {}

    def setting(name: str) -> str | None:
        # A panel gives its variables to every service of the instance: the agent's own copy counts
        # when neither its runtime profile nor the instance store has the setting.
        return effective_runtime_setting(runtime, name) or os.environ.get(name)

    def variable(name: str) -> str | None:
        return runtime.get(name) or os.environ.get(name)

    return protocol.evaluate(manifests, setting, variable)


def confirm(rows: Sequence[JSON], backend: Backend, release: StrPath) -> Sequence[JSON]:
    """``rows`` with each missing setting asked to ``release`` too: its project may give the value itself.

    Costs the start of a process, so it is only asked when something is missing. A release that does not
    answer leaves the state ``unknown``: never refused for what could not be seen, since the checks of the
    prepared release still decide.
    """
    missing = [row for row in rows if row["kind"] == "setting" and row["state"] == "missing"]
    if missing:
        try:
            configured = backend.configured_settings(release, sorted({row["setting"] for row in missing}))
        except AgentError:
            configured = None
        for row in missing:
            if configured is None:
                row["state"] = "unknown"
            elif row["setting"] in configured:
                row["state"] = "met"
    return rows


def refuse_unmet(rows: Sequence[JSON], backend: Backend, release: StrPath) -> None:
    """``instance_requirements_unmet`` with one detail for each required one that is missing or invalid."""
    details = [_detail(row) for row in protocol.unmet(confirm(protocol.unmet(rows), backend, release))]
    if details:
        raise AgentError(UNMET, 409, details=details)


def _detail(row: Mapping[str, Any]) -> JSON:
    names = [str(app["name"]) for app in row["apps"]]
    more = f" (+{len(names) - MAX_NAMES})" if len(names) > MAX_NAMES else ""
    return {
        "code": f"requirement_{row['kind']}_{row['state']}",
        "component": (", ".join(names[:MAX_NAMES])[:180] + more) or "—",
        **{key: row[key] for key in ("kind", "setting", "level", "state", "reason")},
    }


def plan_rows(rows: Sequence[JSON], before: Mapping[str, Any]) -> list[JSON]:
    """What the plan shows: every requirement, and a ``secret`` only when it is new to the instance.

    Only the application knows whether a secret is written, so of an app that already had it there is
    nothing to say here: its own page does.
    """
    known = {
        (manifest.get("app_id"), entry["setting"])
        for manifest in installed(before)
        for entry in protocol.declared(manifest)
        if entry["kind"] == "secret"
    }
    return [row for row in rows if row["kind"] != "secret" or (row["apps"][0]["app_id"], row["setting"]) not in known]


def declared_environment(release: StrPath, environment: Mapping[str, str]) -> dict[str, str]:
    """The variables the apps of ``release`` declare that only the agent's container has.

    The commands the agent runs in a release get a closed environment. Without this, a check of the
    release would miss what the services do have. Only declared names pass, and never over a value the
    profile or the instance store already gives.
    """
    try:
        inventory = load_json(Path(release) / "inventory.json")
    except (AgentError, OSError, ValueError):
        return {}
    names = {
        entry["setting"]
        for manifest in installed(inventory if isinstance(inventory, dict) else {})
        for entry in protocol.declared(manifest)
        if entry["kind"] != "secret"
    }
    return {
        name: os.environ[name]
        for name in sorted(names)
        if os.environ.get(name) and not effective_runtime_setting(environment, name)
    }
