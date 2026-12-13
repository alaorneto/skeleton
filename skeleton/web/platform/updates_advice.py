"""The agent's update advice on the screen (#1242, #1243): read, checked against a closed shape, drawn.

The agent decides what can be done (``GET /updates/advice``); this module only keeps what fits the
format it knows. Anything else (another format, a state or an action it does not know, a malformed
field) makes the advice unavailable or drops the item, and the screens fall back to the
compatibility path of ``updates_paths.py`` (an agent without ``advice`` answers ``not_found``).
"""

import re
from uuid import UUID

from packaging.version import InvalidVersion, Version

FORMAT = 1
STATES = frozenset({"idle", "busy", "needs_recovery", "agent_first"})
ACTIONS = frozenset({"prepare", "update_agent", "recover", "upload_package", "check_sources"})
REQUIREMENTS = frozenset({"recent_authentication", "self_update", "image_update", "rescue_console"})
PACKAGES = frozenset({"agent", "release"})
_CODE = re.compile(r"[a-z0-9_]{1,80}\Z")
_ID = re.compile(r"[A-Za-z0-9._@/-]{1,128}\Z")
MAX_PATHS = 256
MAX_BLOCKS = 64


def _text(value, limit, pattern=None):
    if not isinstance(value, str) or not value or len(value) > limit:
        return None
    return value if pattern is None or pattern.fullmatch(value) else None


def _version(value):
    if not isinstance(value, str) or len(value) > 64:
        return None
    try:
        Version(value)
    except InvalidVersion:
        return None
    return value


def _uuid(value):
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def _agent_first(value):
    if not isinstance(value, dict):
        return None
    version, source = _version(value.get("version")), _text(value.get("source_id"), 128, _ID)
    if version is None or source is None or value.get("package") not in PACKAGES:
        return None
    return {
        "version": version,
        "source_id": source,
        "package": value["package"],
        "security": value.get("security") is True,
    }


def _actions(value):
    actions = []
    for row in value if isinstance(value, list) else ():
        if not isinstance(row, dict) or row.get("action") not in ACTIONS:
            continue  # An action this screen does not know is never drawn.
        requires = row.get("requires")
        if not isinstance(requires, list) or any(item not in REQUIREMENTS for item in requires):
            continue
        action = {"action": row["action"], "requires": list(requires)}
        if row["action"] == "recover":
            action["operation_id"] = _uuid(row.get("operation_id"))
        if row["action"] == "update_agent":
            action["version"] = _version(row.get("version"))
        actions.append(action)
    return actions


def sanitize(raw):
    """The advice in the closed shape this screen draws, or None (unavailable)."""
    if not isinstance(raw, dict) or raw.get("format") != FORMAT or raw.get("state") not in STATES:
        return None
    agent = raw.get("agent")
    if not isinstance(agent, dict) or not isinstance(raw.get("paths"), list):
        return None
    blocks = []
    for row in raw.get("blocks") if isinstance(raw.get("blocks"), list) else ():
        code = _text(row.get("code"), 80, _CODE) if isinstance(row, dict) else None
        if code:
            blocks.append(
                {
                    "code": code,
                    "component_id": _text(row.get("component_id"), 128, _ID),
                    "source_id": _text(row.get("source_id"), 128, _ID),
                }
            )
    return {
        "state": raw["state"],
        "operation_id": _uuid(raw.get("operation_id")),
        "agent": {
            "version": _version(agent.get("version")),
            "protocol": _text(agent.get("protocol"), 16),
            "self_update": agent.get("self_update") is True,
        },
        "agent_first": _agent_first(raw.get("agent_first")),
        # The paths keep the shape of /updates/status: update_paths() checks each field again.
        "paths": raw["paths"][:MAX_PATHS],
        "blocks": blocks[:MAX_BLOCKS],
        "actions": _actions(raw.get("actions")),
    }


def read_advice():
    """The agent's advice, or None when it has none (an older agent), fails or answers out of shape."""
    from . import updates  # The one client of the update screens, which the tests replace.

    try:
        return sanitize(updates.agent_client().advice())
    except (ValueError, RuntimeError, OSError, AttributeError):
        return None


def agent_first_mark(advice):
    """``card["agent_first"]`` of the core card, as the agent decided it (#1241), or None."""
    first = advice["agent_first"] if advice else None
    if first is None or advice["agent"]["version"] is None:
        return None
    return {"from": advice["agent"]["version"], "to": first["version"], "self_update": advice["agent"]["self_update"]}


def agent_upgrade_offer(advice):
    """The agent update the panel offers, from the advice, in the shape the template draws."""
    first = advice["agent_first"] if advice else None
    if first is None:
        return None
    return {
        "version": first["version"],
        "source_id": first["source_id"],
        "self_update": advice["agent"]["self_update"],
        "patch": True,
        "security": first["security"],
        "package": first["package"] == "agent",
    }
