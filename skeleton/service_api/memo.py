"""A read kept for the time of one request (#1222): ``request_memo``.

A service method is self-sufficient: it authorizes and reads what it needs. A page that calls
several methods over the same record therefore reads that record several times. ``request_memo``
keeps the result of one such read until the request (or the job's unit of work) ends, and only
there: never in the process, never across requests, organizations, actors or kinds of context.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable
from typing import Any

from skeleton.common.context import current_context, record_was_written
from skeleton.tenancy.context import request_cache

from .base import require_boundary_value

# The first core version that publishes ``request_memo``: an app that uses it declares
# ``compatibility.skeleton`` from this version on.
REQUEST_MEMO_CORE_MINIMUM = "0.24.0"

_MEMO = "skeleton.service_api.request_memo"
_NAMESPACE = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+")
_ABSENT: Any = object()


def _require_value(value: Any, *, where: str) -> None:
    """Only what crosses the service boundary may be kept, and frozensets of it: never a model or a queryset."""
    try:
        if isinstance(value, frozenset):
            for item in value:
                require_boundary_value(item, where=where)
        else:
            require_boundary_value(value, where=where)
    except TypeError as refused:
        raise TypeError(
            f"{where}: request_memo keeps frozen DTOs, tuples, frozensets and primitives, "
            f"not {type(value).__name__}. A model or a queryset is read again by whoever needs it."
        ) from refused


def request_memo[T](namespace: str, key: Hashable, loader: Callable[[], T]) -> T:
    """The value of ``loader()``, computed once per request for ``namespace`` and ``key``.

    ``namespace`` is ``"<app_label>.<name>"`` and says what is kept; ``key`` is any hashable
    value that tells one read from another (the identifiers the read depends on). The value is
    kept under the database, the organization, the actor and the kind of context (member,
    external, system, platform, token scopes) of the call, so it is never answered to another.

    A record write ends the memo of the request: what was kept is dropped and the loader runs
    on every call from then on, until the request ends. Outside a request or a unit of work the
    loader runs on every call too. The loader returns frozen DTOs, tuples, frozensets or
    primitives; a model or a queryset is refused with ``TypeError``. An exception of the loader
    is not kept.

    The memo grants nothing: keep only what the calling service already authorized for this
    actor in this context, and never a read that a write below the record models (direct SQL)
    may change during the request.
    """
    if not isinstance(namespace, str) or _NAMESPACE.fullmatch(namespace) is None:
        raise ValueError('request_memo: namespace is "<app_label>.<name>", in lowercase.')
    try:
        hash(key)
    except TypeError:
        raise TypeError("request_memo: key must be hashable (identifiers, text, tuples of them).") from None
    where = f"request_memo({namespace!r})"
    cache = request_cache()
    if cache is None or record_was_written():
        value = loader()
        _require_value(value, where=where)
        return value
    context = current_context()
    slot = (
        _MEMO,
        context.using,
        context.organization_id,
        context.actor,
        context.system,
        context.external,
        context.platform_admin,
        context.platform_auditor,
        context.credential_scopes,
        namespace,
        key,
    )
    kept = cache.get(slot, _ABSENT)
    if kept is not _ABSENT:
        return kept
    value = loader()
    _require_value(value, where=where)
    if not record_was_written():  # The loader itself may have written.
        cache[slot] = value
    return value
