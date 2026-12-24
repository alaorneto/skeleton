"""The public side of the inclusion of a node (#1530, ADR 0002): what the new server calls over HTTPS.

Four JSON routes under ``/node-join/``. This module interprets nothing: it bounds the request, limits the
address it came from and hands the step to the agent, which checks the proof and answers. The routes
answer 404 while no inclusion is under way, so an instance that includes no node has no such page.

Every refusal is the same answer, whatever was wrong. Nothing of the body is logged.
"""

from __future__ import annotations

import json

from django.http import Http404, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_safe

from skeleton.common.client_ip import client_ip
from skeleton.common.ratelimit import hit
from skeleton.instance.resolve import is_replicated
from skeleton.system import joining
from skeleton.system.deployment_client import AgentError
from skeleton.system.node_joins import joining_open
from skeleton.system.releases import agent_client

MAX_BODY_BYTES = 4096
# The new server asks for the status every 3 seconds; a request with the code happens once or twice.
LIMITS = {"request": 10, "status": 40, "confirm": 20, "report": 30}
FIELDS = {
    "request": {"selector", "proof", "public_key", "agent_version"},
    "status": {"selector", "proof"},
    "confirm": {"selector", "proof"},
    "report": {"selector", "proof", "stage", "error"},
}


def _answer(status: int, **value: object) -> JsonResponse:
    return JsonResponse(value, status=status, headers={"Cache-Control": "no-store"})


def _body(request, action: str) -> dict | None:
    """The fields of the step, all short strings; None for anything else."""
    if request.content_type != "application/json":
        return None
    try:
        payload = request.read(MAX_BODY_BYTES + 1)
        value = json.loads(payload) if len(payload) <= MAX_BODY_BYTES else None
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or value.pop("v", None) != joining.VERSION or set(value) != FIELDS[action]:
        return None
    if not all(isinstance(item, str) and len(item) <= 200 for item in value.values()):
        return None
    # Before the agent is asked: on another node than the primary, few requests go on at the same time.
    valid = joining.SELECTOR.fullmatch(value["selector"]) and joining.PROOF.fullmatch(value["proof"])
    return value if valid else None


@csrf_exempt  # No cookie or session is read: the proof of the code is the whole credential.
@never_cache
@require_POST
def step(request, action: str):
    if action not in FIELDS or not request.is_secure() or not is_replicated() or not joining_open():
        raise Http404
    if not hit(f"node-join:{action}:{client_ip(request)}", limit=LIMITS[action], window_s=60).allowed:
        return _answer(429, error="join_rate_limited")
    body = _body(request, action)
    if body is None:
        return _answer(403, error="join_refused")
    try:
        answer = agent_client().node_join_exchange({"action": action, **body})
    except AgentError as error:
        if error.code == "join_refused":
            return _answer(403, error="join_refused")
        return _answer(503, error="join_unavailable")
    except (ValueError, RuntimeError, OSError):
        return _answer(503, error="join_unavailable")
    # Only what the new server reads, whatever the agent answers.
    known = {name: answer[name] for name in ("state", "sealed") if isinstance(answer.get(name), str)}
    return _answer(200, **known)


@require_safe
def entered(request, rest: str = ""):
    """The entry screen of a new server (``/node-entry/``) ends here, when its own site is up."""
    return redirect("/")
