"""The routes of the control socket, run for a request a follower forwarded over the bus (#933).

No socket and no token: the bus already took the request from the cluster's own schema. ``source``
is ``node:<id>`` of the row that carried it, journaled by ``submit``; a body can never set it.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from .storage import AgentError
from .types import JSON


class Routes:
    def __init__(self, service: Any, tickets: Any, *, source: str | None = None) -> None:
        self.server = SimpleNamespace(service=service, tickets=tickets)
        self.restart_after_response = False
        self.source = source

    def call(self, method: str, path: str, body: Any) -> Any:
        from .server import ControlHandler

        if urlsplit(path).query or urlsplit(path).fragment:
            raise AgentError("invalid_control_path")
        if method == "GET":
            return ControlHandler._get(self, path)  # type: ignore[arg-type]
        if method == "POST":
            if not isinstance(body, dict):
                raise AgentError("invalid_json")
            route = ControlHandler.POST_ROUTES.get(path)
            if route is not None:
                return route(self, body)  # type: ignore[arg-type]
        raise AgentError("not_found", 404)

    def operation(self, operation_id: str) -> JSON:
        from .server import ControlHandler

        if self.server.tickets is None:
            return self.server.service.operation(operation_id)
        return ControlHandler.operation(self, operation_id)  # type: ignore[arg-type]
