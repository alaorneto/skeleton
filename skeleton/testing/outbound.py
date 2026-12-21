"""A test double for ``OutboundService`` (#1201): no network, every answer chosen by the test.

``outbound_double()`` replaces the transport of ``skeleton.service_api.outbound`` (the same seam
as ``transport`` in the billing adapters) and blocks the network for the duration of the block: a
request the test did not prepare, or any code that tries to open a socket, fails the test with
``NetworkAccessBlocked``. The host check of the manifest still runs before the double, so a test
also proves that the app only calls the hosts it declares::

    from skeleton.testing.outbound import outbound_double

    with outbound_double() as outbound:
        outbound.respond("POST", "https://api.provider.example/v1/messages", status=201, json={"id": "m1"})
        run_pending_jobs()
    assert outbound.requests[0].json() == {"to": "..."}

``block_network()`` only blocks the network, for a test that must never reach it.
"""

from __future__ import annotations

import json as json_module
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any


class NetworkAccessBlocked(BaseException):  # noqa: N818 - named after what happened, like JobTimeout
    """A test tried to reach the network: CI never calls a real service.

    A ``BaseException``, like ``JobTimeout``: neither a job worker nor a service translates it, so the
    test fails even when the request runs inside ``run_pending_jobs()``.
    """


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    url: str
    headers: Mapping[str, str]
    body: bytes | None
    # Whether the request presented a client certificate (#1450); the PEM is never kept.
    client_certificate: bool = False
    # The limit of the whole exchange the app asked for (#1480).
    timeout_seconds: int = 20

    def json(self) -> Any:
        return json_module.loads(self.body or b"null")


@dataclass(frozen=True)
class _Answer:
    status: int
    headers: Mapping[str, str]
    body: bytes
    error: str = ""  # "refused:<code>" or "network_error": the double raises instead of answering.


@dataclass(frozen=True)
class FakeResponse:
    """The shape of ``skeleton.common.outbound_http.OutboundResponse``."""

    status: int
    headers: Mapping[str, str]
    body: bytes
    truncated: bool


@dataclass
class OutboundDouble:
    """Prepared answers by ``(method, url)``, consumed in order, and every request received."""

    answers: dict[tuple[str, str], list[_Answer]] = field(default_factory=dict)
    requests: list[RecordedRequest] = field(default_factory=list)

    def respond(
        self,
        method: str,
        url: str,
        *,
        status: int = 200,
        json: Any = None,
        body: bytes | str = b"",
        headers: Mapping[str, str] | None = None,
    ) -> None:
        """Answer the next ``method url`` with this status and body (``json`` serializes one)."""
        sent = {name.lower(): value for name, value in (headers or {}).items()}
        if json is not None:
            body = json_module.dumps(json).encode()
            sent.setdefault("content-type", "application/json")
        data = body.encode() if isinstance(body, str) else bytes(body)
        self.answers.setdefault((method.upper(), url), []).append(_Answer(status, sent, data))

    def refuse(self, method: str, url: str, *, code: str = "blocked_address") -> None:
        """The next ``method url`` is refused by the outbound client with ``code``."""
        self.answers.setdefault((method.upper(), url), []).append(_Answer(0, {}, b"", error=f"refused:{code}"))

    def fail(self, method: str, url: str) -> None:
        """The next ``method url`` fails at the network (the job retries)."""
        self.answers.setdefault((method.upper(), url), []).append(_Answer(0, {}, b"", error="network_error"))

    def transport(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
        max_response_bytes: int,
        client_certificate: tuple[bytes, bytes] | None = None,
        timeout_seconds: int | None = None,
    ) -> FakeResponse:
        from skeleton.common import outbound_http

        self.requests.append(
            RecordedRequest(method, url, dict(headers), body, client_certificate is not None, timeout_seconds or 20)
        )
        queue = self.answers.get((method, url))
        if not queue:
            raise NetworkAccessBlocked(f"Unexpected outbound request {method} {url}: prepare it with respond().")
        answer = queue.pop(0)
        if answer.error.startswith("refused:"):
            raise outbound_http.OutboundRequestRefused(answer.error.removeprefix("refused:"), "Refused by the double.")
        if answer.error:
            raise outbound_http.OutboundRequestFailed("Failed by the double.", code="network_error")
        return FakeResponse(
            answer.status,
            answer.headers,
            answer.body[:max_response_bytes],
            len(answer.body) > max_response_bytes,
        )

    def assert_all_used(self) -> None:
        left = {key: len(queue) for key, queue in self.answers.items() if queue}
        if left:
            raise AssertionError(f"Prepared outbound answers never requested: {left}")


def _blocked(*args: Any, **kwargs: Any) -> Any:
    raise NetworkAccessBlocked("A test tried to reach the network; use skeleton.testing.outbound.outbound_double().")


@contextmanager
def block_network() -> Iterator[None]:
    """Fail any name resolution or socket connection made in the block (database drivers in C are not affected)."""
    saved = (socket.getaddrinfo, socket.create_connection, socket.socket.connect, socket.socket.connect_ex)
    socket.getaddrinfo = _blocked
    socket.create_connection = _blocked
    socket.socket.connect = _blocked  # type: ignore[method-assign]
    socket.socket.connect_ex = _blocked  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.getaddrinfo, socket.create_connection, socket.socket.connect, socket.socket.connect_ex = saved  # type: ignore[method-assign]


@contextmanager
def outbound_double() -> Iterator[OutboundDouble]:
    """Replace the outbound transport with an ``OutboundDouble`` and block the network in the block."""
    from skeleton.service_api import outbound

    double = OutboundDouble()
    saved = outbound.transport
    outbound.transport = double.transport
    try:
        with block_network():
            yield double
    finally:
        outbound.transport = saved
