"""The number of pending work beside a menu entry of an app, computed by the app (#1483).

An app registers one callable per route in ``AppConfig.ready()``::

    register_navigation_count("example_notes:home", lambda *, actor: NoteService().pending(actor=actor))

The menu draws the number on the entry that leads to that route; zero draws nothing. The callable
runs only when the menu is drawn, in the request's tenant context (never ``system_context``) and
as the person of the page, so it authorizes through the app's own service like any other read. All
the callables of a page share ``NAVIGATION_COUNTS_BUDGET_MS``: a query over it is cancelled and what
did not fit has no number. A refusal, an error or an answer that is not a number costs only that
number, never the page: the callables run in a savepoint (``in_shared_savepoint``).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable
from contextlib import nullcontext
from typing import Any

from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.db import transaction

from .navigation_visibility import bounded_statements
from .slots import SharedSavepointFailed, in_shared_savepoint, transaction_broken

__all__ = [
    "NAVIGATION_COUNTS_BUDGET_MS",
    "navigation_counts",
    "register_navigation_count",
    "registered_navigation_counts",
]

logger = logging.getLogger("skeleton.navigation")

# The time every count of a page may take together; above it the menu has no number.
NAVIGATION_COUNTS_BUDGET_MS = 100

_ROUTE = re.compile(r"[a-z][a-z0-9_]*(?::[A-Za-z_][A-Za-z0-9_-]*)+")
_MEMO = "skeleton.system.navigation_counts"
_counts: dict[str, Callable[..., Any]] = {}


def register_navigation_count(url_name: str, count: Callable[..., Any]) -> None:
    """Register ``count(*, actor) -> int`` for the menu entry of ``url_name``; the same one again is a no-op."""
    if not isinstance(url_name, str) or not _ROUTE.fullmatch(url_name):
        raise ImproperlyConfigured("register_navigation_count takes the route of a menu entry, '<app_label>:<name>'.")
    if not callable(count):
        raise ImproperlyConfigured(f"The navigation count of {url_name} must be callable.")
    if _counts.get(url_name, count) is not count:
        raise ImproperlyConfigured(f"{url_name} already registered its navigation count.")
    _counts[url_name] = count


def registered_navigation_counts() -> frozenset[str]:
    """Routes with a registered count."""
    return frozenset(_counts)


def navigation_counts(url_names: Iterable[str], *, actor: Any) -> dict[str, int]:
    """The positive counts of the routes in ``url_names``, once per request; never raises."""
    from skeleton.tenancy.context import current_context, request_cache

    wanted = [name for name in dict.fromkeys(url_names) if name in _counts]
    context = current_context()
    if not wanted or context.organization_id is None or context.external or transaction_broken():
        return {}
    cache = request_cache()
    key = (_MEMO, context.organization_id, getattr(actor, "pk", None), tuple(wanted))
    if cache is not None and key in cache:
        return dict(cache[key])
    deadline = time.monotonic() + NAVIGATION_COUNTS_BUDGET_MS / 1000
    found = in_shared_savepoint(lambda shared: _run(wanted, actor, deadline, shared=shared), size=len(wanted))
    if cache is not None:
        cache[key] = found
    return dict(found)


def _run(names: list[str], actor: Any, deadline: float, *, shared: bool) -> dict[str, int]:
    found: dict[str, int] = {}
    for name in names:
        left = int((deadline - time.monotonic()) * 1000)
        if left < 1:
            logger.warning(
                "navigation_counts_slow", extra={"event": "navigation_counts_slow", "app_label": name.split(":", 1)[0]}
            )
            break
        try:
            with nullcontext() if shared else transaction.atomic():
                with bounded_statements(left):
                    value = _counts[name](actor=actor)
                if value is not None and type(value) is not int:
                    raise TypeError("A navigation count returns an int or None.")
        except PermissionDenied:
            value = None
        except Exception as error:  # noqa: BLE001 - a number never takes the page down
            if shared:
                raise SharedSavepointFailed from error
            logger.warning(
                "navigation_count_failed",
                extra={
                    "event": "navigation_count_failed",
                    "app_label": name.split(":", 1)[0],
                    "error_class": type(error).__name__,
                },
            )
            continue
        if shared and transaction_broken():
            raise SharedSavepointFailed
        if value and value > 0:
            found[name] = value
    return found
