"""The ``Server-Timing`` header (#1014): each stage of the request, readable in the browser.

``SKELETON_SERVER_TIMING`` decides who receives it:

- ``off`` (default): nobody; the middleware removes itself;
- ``platform_admins``: only requests of a platform administrator
  (:func:`skeleton.accounts.platform.is_platform_admin`), web and API;
- ``everyone``: every response, accepted only with ``DEBUG`` (outside it, ``skeleton.E053`` fails
  and the header still goes only to platform administrators).

The header carries timing a client could otherwise not see: how long a request took and how many
SQL statements it ran could tell a missing record from a forbidden one. That is why it is off by
default and never open to everyone in production. The value holds only durations and the count of
statements (:func:`skeleton.common.request_timing.server_timing_value`), never SQL, a path or an id.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.exceptions import MiddlewareNotUsed
from django.utils.functional import LazyObject, empty

from skeleton.common.request_timing import current_timing, server_timing_value

SETTING = "SKELETON_SERVER_TIMING"
OFF, PLATFORM_ADMINS, EVERYONE = "off", "platform_admins", "everyone"
MODES = (OFF, PLATFORM_ADMINS, EVERYONE)
HEADER = "Server-Timing"
MIDDLEWARE = "skeleton.observability.server_timing.ServerTimingMiddleware"


def configured_mode() -> str:
    return str(getattr(settings, SETTING, OFF) or OFF)


def server_timing_mode() -> str:
    """The effective mode: an unknown value is ``off``; ``everyone`` needs ``DEBUG`` (fails closed)."""
    mode = configured_mode()
    if mode not in MODES:
        return OFF
    if mode == EVERYONE and not settings.DEBUG:
        return PLATFORM_ADMINS
    return mode


def resolved_user(request: Any) -> Any:
    """``request.user`` only if something already loaded it: never a session or user query here.

    This runs after the tenant context closed; the authentication middleware's lazy user that
    nobody evaluated stays unevaluated, and such a request gets no header.
    """
    user = getattr(request, "user", None)
    if isinstance(user, LazyObject):
        wrapped = user._wrapped
        return None if wrapped is empty else wrapped
    return user


class ServerTimingMiddleware:
    """Right after ``RequestCompletionMiddleware``: writes the header for the allowed requests."""

    def __init__(self, get_response: Any) -> None:
        self.mode = server_timing_mode()
        if self.mode == OFF:
            raise MiddlewareNotUsed
        self.get_response = get_response

    def __call__(self, request: Any) -> Any:
        response = self.get_response(request)
        timing = current_timing()
        if timing is not None and self.allowed(request):
            response[HEADER] = server_timing_value(timing.stages(), timing.db_queries)
        return response

    def allowed(self, request: Any) -> bool:
        if self.mode == EVERYONE:
            return True
        from skeleton.accounts.platform import is_platform_admin

        return is_platform_admin(resolved_user(request))
