"""The update paths as the screen computed them before the agent's advice (#1243).

Kept only for agents without ``GET /updates/advice`` (#1242), and for the checks of one fetched
package (the agent a release needs before its core). The agent's advice replaces the rest.
"""

from django.utils.translation import gettext
from packaging.version import InvalidVersion, Version

from skeleton.system.deployment_client import sanitize_details

from .updates_common import (
    CORE_COMPONENT,
    MAX_SET_CHANGES,
    SET_ACTIONS,
    TARGET_UNREACHABLE,
    _version_at_least,
    agent_client,
    manual_update,
)
from .updates_text import (
    BLOCKED_TEXT,
    _text,
    describe_problems,
)


def _agent_behind(artifact):
    """The agent inventory when this release needs a newer agent before its core; else ``None``.

    An agent of #1145 says whether it runs the deployment protocol of the release (one agent per
    major); an older agent answers nothing about it and keeps the line rule of #500. A release
    package that brings a newer transition agent (#1209) needs it first, whatever the protocol.
    """
    from skeleton.versioning import release_line

    if artifact.get("kind") != "release":
        return None
    protocol = (artifact.get("agent") or {}).get("protocol")
    if isinstance(protocol, dict):
        if protocol.get("supported") is not False and not brings_transition_agent(artifact):
            return None
        try:
            return agent_client().inventory().get("agent") or {}
        except (ValueError, RuntimeError, OSError):
            return None  # The preview's own agent_update_required check still applies.
    try:
        agent = agent_client().inventory().get("agent") or {}
        if agent.get("version") and release_line(agent["version"]) < release_line(
            artifact["core"]["manifest"]["version"]
        ):
            return agent
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        return None  # The preview's own agent_update_required check still applies.
    return None


def _transition(version):
    """Whether ``version`` is a transition agent's (#1154): the agent shipped by a core of major 0."""
    try:
        return Version(version).major == 0
    except (InvalidVersion, TypeError):
        return False


def brings_transition_agent(artifact):
    """Whether a release package brings a transition agent newer than the installed one (#1209).

    While the core is in major 0, its release package carries the agent built from the same
    source, the only one sure to accept that release's packages: a rule changed inside the same
    protocol, such as the wheel rules of 0.22.0, already refuses it on an older agent.
    """
    offer = artifact.get("agent") if isinstance(artifact, dict) else None
    if not isinstance(offer, dict) or offer.get("update_required") is not True:
        return False
    return _transition(_text(offer.get("version"), 64))


def _agent_offer(artifact):
    """How the agent of a release package that offers a newer one gets installed here, or ``None``.

    ``{"self_update": bool, "manual": manual_update(...), "before_core": bool}``; the inventory is asked only then.
    """
    if not (artifact.get("agent") or {}).get("update_required"):
        return None
    try:
        agent = agent_client().inventory().get("agent") or {}
    except (ValueError, RuntimeError, OSError):
        return {"self_update": False, "manual": None, "before_core": brings_transition_agent(artifact)}
    return {
        "self_update": bool(agent.get("self_update")),
        "manual": manual_update(agent, artifact.get("digest")),
        "before_core": brings_transition_agent(artifact),  # Never optional (#1209).
    }


def set_changes(value, names=None):
    """The app changes the agent proposes with a core step or a set (#1090); other shapes are dropped."""
    names = names or {}
    changes = []
    for item in (value if isinstance(value, list) else [])[:MAX_SET_CHANGES]:
        if not isinstance(item, dict) or item.get("action") not in SET_ACTIONS:
            continue
        component, version = _text(item.get("component_id"), 128), _text(item.get("version"), 64)
        if not component or not version:
            continue
        changes.append(
            {
                "component_id": component,
                "name": names.get(component) or component,
                "version": version,
                "installed": _text(item.get("installed"), 64),
                "action": item["action"],
                "kind": "suite" if item.get("kind") == "suite" else "app",  # A suite moves as one unit (#1140).
            }
        )
    return changes


def _skipped_versions(value):
    """Bounded list of valid version strings skipped by a core step or plan (#1127)."""
    if not isinstance(value, list):
        return []
    versions = []
    for item in value[:32]:
        text = _text(item, 64)
        if not text:
            continue
        try:
            Version(text)
        except InvalidVersion:
            continue
        versions.append(text)
    return versions


def _steps(value, names=None):
    steps = []
    for step in value if isinstance(value, list) else []:
        if not isinstance(step, dict) or not _text(step.get("version")) or not _text(step.get("source_id")):
            continue
        apps = set_changes(step.get("apps"), names)
        every = set_changes(step.get("apps_all"), names) if isinstance(step.get("apps_all"), list) else None
        required = {change["component_id"] for change in apps}
        steps.append(
            {
                "version": step["version"],
                "source_id": step["source_id"],
                "apps": apps,
                # None: the newest set does not resolve, only the required one may be prepared.
                "apps_all": every,
                "optional": [change for change in every or () if change["component_id"] not in required],
                "skipped_versions": _skipped_versions(step.get("skipped_versions")),
            }
        )
    return steps


def _blocking(path, names):
    """Version and problems of an ``apps_incompatible`` core path (#1090), for the operator."""
    blocking = path.get("blocking")
    if path.get("blocked") != "apps_incompatible" or not isinstance(blocking, dict):
        return None
    problems = []
    for problem in describe_problems(sanitize_details(blocking.get("problems"))):
        problems.append(problem["text"])
    return {"version": _text(blocking.get("version"), 64) or "—", "problems": problems}


def update_paths(status, names=None):
    """Cards of the agent's update paths (#500); unexpected shapes are dropped, never a 500."""
    names = names or {}
    cards = []
    for path in status.get("paths") or () if isinstance(status, dict) else ():
        if not isinstance(path, dict) or not _text(path.get("component_id")):
            continue
        steps = _steps(path.get("steps"), names)
        targets = []
        if path["component_id"] == CORE_COMPONENT:
            for target in path.get("targets") if isinstance(path.get("targets"), list) else ():
                target_steps = _steps(target.get("steps"), names) if isinstance(target, dict) else []
                if target_steps and _text(target.get("version")) == target_steps[-1]["version"]:
                    targets.append({"version": target["version"], "steps": target_steps})
        latest = _text(path.get("latest"))
        blocked = BLOCKED_TEXT.get(path.get("blocked"))
        blocking = _blocking(path, names)
        component = path["component_id"]
        default = gettext("Núcleo") if component == CORE_COMPONENT else component
        cards.append(
            {
                "component_id": component,
                "name": names.get(component) or default,
                "installed": _text(path.get("installed")) or "—",
                "latest": latest,
                "steps": steps,
                "blocked": (
                    str(blocked).format(latest=latest or "—", version=blocking["version"] if blocking else "—")
                    if blocked
                    else None
                ),
                "blocking": blocking,
                "targets": targets,
                "target": None,
            }
        )
    return cards


def toward_target(cards, target):
    """The core card steered to the chosen ``target`` (#653); returns ``(cards, reached)``.

    Reachable: the steps to it. Reached (installed at or above it): no core step. Otherwise no
    step and the refusal, so a stale choice never falls back to another version silently.
    """
    if not target:
        return cards, False
    reached = False
    for card in cards:
        if card["component_id"] != CORE_COMPONENT:
            continue
        chosen = next((item for item in card["targets"] if item["version"] == target), None)
        card["target"] = target
        if _version_at_least(card["installed"], target):
            card["steps"], card["blocked"], card["blocking"], reached = [], None, None, True
        elif chosen is not None:
            card["steps"], card["blocked"], card["blocking"] = chosen["steps"], None, None
        else:
            card["steps"], card["blocked"], card["blocking"] = [], str(TARGET_UNREACHABLE).format(target=target), None
    return cards, reached


# The first core whose wheel carries the deployment document (#1143); deployment_agent.planning.DOCUMENT_CORE.
DOCUMENT_CORE = "0.21.0"


def mark_agent_first(cards, agent):
    """Mark the core card whose next step needs a newer agent line (#773), as ``_agent_behind`` decides.

    An agent that reports its deployment protocol (#1145) is asked to update only by the protocol
    of a fetched release: a documented step is never marked by its line, unless the installed
    agent is a transition agent (#1209), which each core release of major 0 replaces.
    """
    from skeleton.versioning import release_line

    installed = _text(agent.get("version"), 64) if isinstance(agent, dict) else None
    by_protocol = isinstance(agent, dict) and _text(agent.get("protocol"), 16) is not None
    for card in cards:
        if card["component_id"] != CORE_COMPONENT or not card["steps"] or installed is None:
            continue
        step = card["steps"][0]["version"]
        try:
            if by_protocol and Version(step) >= Version(DOCUMENT_CORE) and not _transition(installed):
                continue
            behind = release_line(step) > release_line(installed)
        except (InvalidVersion, TypeError, ValueError):
            behind = False
        if behind:
            card["agent_first"] = {"from": installed, "to": step, "self_update": bool(agent.get("self_update"))}
    return cards


def agent_rows(status):
    """The agent packages of the verified agent indexes (#1153), newest first, in a closed shape."""
    rows = []
    for row in (status.get("agents") if isinstance(status, dict) else None) or ():
        if not isinstance(row, dict):
            continue
        version, source_id = _text(row.get("version"), 64), _text(row.get("source_id"), 128)
        protocol = _text(row.get("protocol"), 16)
        try:
            parsed = Version(version or "")
        except InvalidVersion:
            continue
        if source_id and protocol:
            rows.append(
                {
                    "version": version,
                    "source_id": source_id,
                    "protocol": protocol,
                    "patch": row.get("patch") is True,
                    "security": row.get("security") is True,
                    "parsed": parsed,
                }
            )
    return sorted(rows, key=lambda row: row["parsed"], reverse=True)


def agent_package_for(required):
    """The newest agent package of the verified indexes that runs protocol ``required``, or None.

    A new major of the agent is offered only so: when a core release needs its protocol (#1153).
    """
    from skeleton.system.packaging.deployment import DeploymentDocumentError, protocol_supported

    try:
        status = agent_client().update_status()
    except (ValueError, RuntimeError, OSError):
        return None
    for row in agent_rows(status):
        try:
            if protocol_supported(required, row["protocol"]):
                return row
        except DeploymentDocumentError:
            continue
    return None


def agent_upgrade(status, agent):
    """The agent update the catalogue offers above the running agent (#1127, #1153).

    An agent with its own packages (it reports its protocol) is offered the newest patch of its
    major from the agent index; a newer major waits for a core release that needs it. An older
    agent, or a transition agent the agent index has no patch for (#1209), is offered, as before,
    the newest core release (whose package carries an agent).
    """
    current = _text(agent.get("version"), 64) if isinstance(agent, dict) else None
    if current is None or not isinstance(status, dict):
        return None
    if isinstance(status.get("agents"), list) and _text(agent.get("protocol"), 16):
        for row in agent_rows(status):
            if row["patch"]:
                return {
                    "version": row["version"],
                    "source_id": row["source_id"],
                    "self_update": bool(agent.get("self_update")),
                    "patch": True,
                    "security": row["security"],
                    "package": True,
                }
        if not _transition(current):
            return None
    try:
        installed = Version(current)
    except InvalidVersion:
        return None
    best = None
    for row in status.get("releases") or ():
        if not isinstance(row, dict) or row.get("component_id") != CORE_COMPONENT or row.get("state") != "available":
            continue
        version, source_id = _text(row.get("version"), 64), _text(row.get("source_id"), 128)
        if not (version and source_id):
            continue
        try:
            parsed = Version(version)
        except InvalidVersion:
            continue
        if parsed > installed and (best is None or parsed > best[0]):
            best = (
                parsed,
                {
                    "version": version,
                    "source_id": source_id,
                    "self_update": bool(agent.get("self_update")),
                    # A newer agent of the same major is an optional patch (#1145), recommended when
                    # its release says it fixes a security problem.
                    "patch": parsed.major == installed.major,
                    "security": row.get("security") is True,
                },
            )
    return best[1] if best is not None else None
