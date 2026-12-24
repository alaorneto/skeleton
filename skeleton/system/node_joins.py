"""Another node for this instance (#1529-#1531): what the platform asks of the agent, with who may ask.

The code of an inclusion is made here, shown once by the page and never stored: the agent receives its
selector and a digest. ``joining_open`` is what makes the public route of the new server exist at all.
"""

from __future__ import annotations

from contextlib import suppress

from django.core.cache import cache

from skeleton.common.logging import security_event

from . import joining
from .deployment_client import AgentError
from .releases import NODE_ID, agent_client, require_release_operator

OPEN_KEY = "skeleton:node-join:open"
# A code lasts 15 minutes, its approval 15 more, and the new server still confirms the delivery.
OPEN_S = 3 * joining.CODE_TTL_S
CODE_ATTEMPTS = 3
UNDER_WAY = ("open", "requested", "approved", "delivered")


def joining_open() -> bool:
    """Whether some inclusion is under way; without the shared cache, the public route stays closed."""
    try:
        return cache.get(OPEN_KEY) == 1
    except Exception:  # noqa: BLE001 - whatever the cache backend raises, the answer is no
        return False


def _open() -> None:
    cache.set(OPEN_KEY, 1, timeout=OPEN_S)


def current_joins() -> list[dict]:
    """The inclusions as the agent has them; the public route closes with the last one under way."""
    joins = agent_client().node_joins()
    if not any(join["state"] in UNDER_WAY for join in joins):
        with suppress(Exception):  # Without the shared cache the route is closed anyway.
            cache.delete(OPEN_KEY)
    return joins


def set_node_credential(*, user, password):
    """The password of ``skeleton_agent``: the agent tests and keeps it; nothing here records it."""
    require_release_operator(user)
    result = agent_client().set_node_credential(password, actor_id=user.pk)
    security_event("deployment.node_credential_stored")
    return result


def issue_node_join(*, user, node_id) -> str:
    """A new code for ``node_id``, returned to be shown once."""
    require_release_operator(user)
    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
        raise ValueError(node_id)
    for attempt in range(CODE_ATTEMPTS):
        code = joining.new_code()
        selector, proof = joining.split(code)
        try:
            agent_client().issue_node_join(
                node_id=node_id, selector=selector, digest=joining.digest(proof), actor_id=user.pk
            )
            break
        except AgentError as error:
            if error.code != "node_join_selector_taken" or attempt == CODE_ATTEMPTS - 1:
                raise
    _open()
    security_event("deployment.node_join_issued", reason_code=node_id)
    return code


def approve_node_join(*, user, selector, fingerprint, node_id):
    """Let the server whose fingerprint the person compared receive the instance's configuration."""
    require_release_operator(user)
    result = agent_client().approve_node_join(selector=selector, fingerprint=fingerprint, actor_id=user.pk)
    _open()
    security_event("deployment.node_join_approved", reason_code=node_id)
    return result


def cancel_node_join(*, user, selector, node_id):
    require_release_operator(user)
    result = agent_client().cancel_node_join(selector=selector, actor_id=user.pk)
    security_event("deployment.node_join_cancelled", reason_code=node_id)
    with suppress(ValueError, RuntimeError, OSError):  # It is cancelled; the next look at the page closes the route.
        current_joins()
    return result
