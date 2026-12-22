"""Whether an app's menu entries appear to a person, decided by the app (#1078).

An app registers one predicate in ``AppConfig.ready()``::

    register_navigation_visibility("example_notes", lambda *, actor: NoteService().has_any(actor=actor))

The predicate answers whether the person has anything to use in the app; when it says ``False``
the app's entries leave the organization menu and the home page's apps block for that person.
It only hides: the app's pages still decide access on the server, so a direct URL answers exactly
as before, and an app without a predicate shows its entries as it always did. The name may also be
the route of one entry (``"example_notes:reviews"``, #1483): then only that entry leaves.

The predicate runs in the request's tenant context (never ``system_context``), inside a savepoint
with a short ``statement_timeout``. It fails open: an exception, a non-boolean answer or a query
cancelled by the time budget shows the entries, so an error of the app never hides them from whom
may use it. Each predicate runs at most once per request.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction

__all__ = [
    "NAVIGATION_VISIBILITY_BUDGET_MS",
    "bounded_statements",
    "navigation_visible",
    "register_navigation_visibility",
    "registered_navigation_visibility",
]

logger = logging.getLogger("skeleton.navigation")

# The database time a predicate may spend per request; above it the query is cancelled and the
# entries are shown.
NAVIGATION_VISIBILITY_BUDGET_MS = 200

_predicates: dict[str, Callable[..., Any]] = {}
_MEMO = "skeleton.system.navigation_visibility"


def register_navigation_visibility(app_label: str, predicate: Callable[..., Any]) -> None:
    """Register ``predicate(*, actor) -> bool`` of an app, or of one of its routes; the same one again is a no-op."""
    if not isinstance(app_label, str) or not app_label:
        raise ImproperlyConfigured("register_navigation_visibility needs the app_label of the app or a route of it.")
    if not callable(predicate):
        raise ImproperlyConfigured(f"The navigation visibility of {app_label} must be callable.")
    existing = _predicates.get(app_label)
    if existing is not None and existing is not predicate:
        raise ImproperlyConfigured(f"{app_label} already registered its navigation visibility.")
    _predicates[app_label] = predicate


def registered_navigation_visibility() -> frozenset[str]:
    """Labels of the apps, and routes, that registered a predicate."""
    return frozenset(_predicates)


@contextmanager
def bounded_statements(milliseconds: int) -> Iterator[None]:
    """Every statement inside is cancelled above ``milliseconds``; needs the savepoint of the caller.

    A failed savepoint undoes the ``SET LOCAL`` itself; one that holds (also after a refusal the
    caller handles) keeps it until the transaction ends, so the request's own timeout is put back.
    """
    from .slots import transaction_broken

    if connection.vendor != "postgresql":
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('statement_timeout')")
        previous = cursor.fetchone()[0]
        cursor.execute("SELECT set_config('statement_timeout', %s, true)", [f"{milliseconds}ms"])
    try:
        yield
    finally:
        if not transaction_broken():
            with connection.cursor() as cursor:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)", [previous])


def _evaluate(app_label: str, predicate: Callable[..., Any], actor: Any) -> bool:
    started = time.monotonic()
    try:
        with transaction.atomic(), bounded_statements(NAVIGATION_VISIBILITY_BUDGET_MS):
            answer = predicate(actor=actor)
    except Exception:  # noqa: BLE001 - fail open: an error of the app never hides its entries.
        logger.warning(
            "navigation_visibility_failed",
            extra={"event": "navigation_visibility_failed", "app_label": app_label},
        )
        return True
    elapsed_ms = (time.monotonic() - started) * 1000
    if elapsed_ms > NAVIGATION_VISIBILITY_BUDGET_MS:
        logger.warning(
            "navigation_visibility_slow",
            extra={"event": "navigation_visibility_slow", "app_label": app_label, "duration_ms": round(elapsed_ms)},
        )
    return answer is not False


def navigation_visible(app_label: str, *, actor: Any) -> bool:
    """Whether the entries of ``app_label`` appear to ``actor``: ``True`` without a predicate or on any failure."""
    predicate = _predicates.get(app_label)
    if predicate is None:
        return True
    from skeleton.tenancy.context import current_context, request_cache

    cache = request_cache()
    key = (_MEMO, current_context().organization_id, getattr(actor, "pk", None), app_label)
    if cache is not None and key in cache:
        return bool(cache[key])
    visible = _evaluate(app_label, predicate, actor)
    if cache is not None:
        cache[key] = visible
    return visible
