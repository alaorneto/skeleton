"""How long each stage of a request took (#1014): before the view, the view, after it, and SQL.

``RequestCompletionMiddleware`` opens a :class:`RequestTiming` for every request and counts every
SQL statement run while it is open (count and summed time; the statement text and parameters are
never kept). ``ViewTimingMiddleware``, the last entry of ``MIDDLEWARE``, marks when the handler
starts and finishes: URL resolution, ``process_view``, the view and the rendering of a
``TemplateResponse``. The stages are:

- ``pre``: from ``RequestCompletionMiddleware`` to the handler (session, authentication, site,
  tenant context, MFA gate...);
- ``view``: the handler (resolution, view and template rendering);
- ``post``: from the handler back out (response middleware, the tenant transaction commit and its
  ``on_commit`` callbacks);
- ``db``: every SQL statement of the request, overlapping the stages above;
- ``total``.

A middleware that answers before the handler (maintenance, refused site host, health probes,
MFA redirect) leaves only ``db`` and ``total``. The body of a streaming response is sent after the
measurement ends.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

STAGE_ORDER = ("pre", "view", "db", "post", "total")


@dataclass
class RequestTiming:
    started: float = field(default_factory=perf_counter)
    view_started: float | None = None
    view_finished: float | None = None
    db_queries: int = 0
    db_seconds: float = 0.0

    def stages(self, finished: float | None = None) -> dict[str, float]:
        """Milliseconds of each measured stage, in :data:`STAGE_ORDER`."""
        finished = perf_counter() if finished is None else finished
        stages: dict[str, float] = {}
        if self.view_started is not None and self.view_finished is not None:
            stages["pre"] = _ms(self.view_started - self.started)
            stages["view"] = _ms(self.view_finished - self.view_started)
        stages["db"] = _ms(self.db_seconds)
        if "view" in stages:
            stages["post"] = _ms(finished - self.view_finished)  # type: ignore[operator]
        stages["total"] = _ms(finished - self.started)
        return stages


_timing: ContextVar[RequestTiming | None] = ContextVar("skeleton_request_timing", default=None)


def current_timing() -> RequestTiming | None:
    """The timing of the request in progress in this context, if any."""
    return _timing.get()


def _ms(seconds: float) -> float:
    return max(seconds, 0.0) * 1000


def _count_sql(execute: Any, sql: Any, params: Any, many: bool, context: Any) -> Any:
    timing = _timing.get()
    if timing is None:
        return execute(sql, params, many, context)
    started = perf_counter()
    try:
        return execute(sql, params, many, context)
    finally:
        timing.db_queries += 1
        timing.db_seconds += perf_counter() - started


@contextmanager
def timed_request() -> Iterator[RequestTiming]:
    """Time the request until the block ends; the previous timing (if any) comes back afterwards.

    Every database alias gets the counter, including one first used during the request: creating
    the connection object of an alias does not open a connection.
    """
    from django.db import connections

    timing = RequestTiming()
    token = _timing.set(timing)
    try:
        with ExitStack() as stack:
            for connection in connections.all():
                stack.enter_context(connection.execute_wrapper(_count_sql))
            yield timing
    finally:
        _timing.reset(token)


def server_timing_value(stages: dict[str, float], db_queries: int) -> str:
    """``pre;dur=1.2, view;dur=3.4, db;dur=0.5;desc="2 queries", post;dur=0.1, total;dur=5.2``."""
    parts = []
    for name in STAGE_ORDER:
        if name not in stages:
            continue
        part = f"{name};dur={stages[name]:.1f}"
        if name == "db":
            part += f';desc="{int(db_queries)} queries"'
        parts.append(part)
    return ", ".join(parts)


class ViewTimingMiddleware:
    """The last entry of ``MIDDLEWARE``: marks when the handler starts and finishes (#1014)."""

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response

    def __call__(self, request: Any) -> Any:
        timing = _timing.get()
        if timing is None:
            return self.get_response(request)
        timing.view_started = perf_counter()
        try:
            return self.get_response(request)
        finally:
            timing.view_finished = perf_counter()
