"""Small PostgreSQL helpers shared by job handlers and pages."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from django.core.exceptions import EmptyResultSet
from django.db import connections

LOCK_TIMEOUT_MS = 5000


def count_together(*querysets: Any | None) -> tuple[int, ...]:
    """``queryset.count()`` of each queryset, all in one statement (#1168).

    ``SELECT (SELECT COUNT(*) FROM (<q1>) AS c0), (SELECT COUNT(*) FROM (<q2>) AS c1), ...``:
    each part is the SQL Django compiles for that queryset, with its own parameters, so the
    managers, filters and row security of each one apply as in ``count()``. ``None`` and a
    queryset that can match nothing (``none()``, ``__in=[]``) count 0 without SQL; with nothing
    left to count there is no statement. All querysets use the same database.
    """
    present = [queryset for queryset in querysets if queryset is not None]
    using = present[0].db if present else "default"
    if any(queryset.db != using for queryset in present):
        raise ValueError("count_together counts querysets of one database.")
    parts: list[str] = []
    params: list[Any] = []
    positions: list[int | None] = []
    for queryset in querysets:
        if queryset is None:
            positions.append(None)
            continue
        try:
            ordered = queryset if queryset.query.is_sliced else queryset.order_by()  # A slice keeps its bound.
            sql, part_params = ordered.query.get_compiler(using=using).as_sql()
        except EmptyResultSet:
            positions.append(None)
            continue
        positions.append(len(parts))
        # Django's compiled SQL of the queryset; every value stays in ``params`` (never formatted in).
        parts.append(f"(SELECT COUNT(*) FROM ({sql}) AS skeleton_count_{len(parts)})")  # noqa: S608
        params.extend(part_params)
    if not parts:
        return tuple(0 for _ in querysets)
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT " + ", ".join(parts), params)
        row = cursor.fetchone()
    return tuple(0 if position is None else int(row[position]) for position in positions)


def bound_lock_waits(*, using: str = "default", milliseconds: int = LOCK_TIMEOUT_MS) -> None:
    """Make lock waits of the current transaction fail after ``milliseconds`` (#295).

    Without it a statement queues behind another transaction's row lock with no limit. The
    setting is local to the transaction (``set_config(..., is_local => true)``) and ends with it.
    The value is an integer formatted here and sent as a query parameter, never caller text.
    """
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, int) or not 1 <= milliseconds <= 600_000:
        raise ValueError("milliseconds must be an integer between 1 and 600000.")
    with connections[using].cursor() as cursor:
        cursor.execute("SELECT set_config('lock_timeout', %s, true)", [f"{milliseconds}ms"])


@contextmanager
def idle_transactions_allowed(*, milliseconds: int) -> Iterator[None]:
    """Keep the open transactions alive while the block waits outside the database (#1480).

    ``skeleton_runtime`` ends a session whose transaction is idle for 60 s
    (``idle_in_transaction_session_timeout``, ``deploy/postgres/bootstrap.sql``). A job that waits
    longer for a provider would lose its connection, and its work, with the answer already paid.
    The limit is raised to ``milliseconds``, never lowered, only in the current transaction, and
    goes back to what it was when the block ends. Outside a transaction there is nothing to keep.
    """
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, int) or not 1 <= milliseconds <= 600_000:
        raise ValueError("milliseconds must be an integer between 1 and 600000.")
    raised: list[tuple[Any, int]] = []
    for connection in connections.all(initialized_only=True):
        if connection.vendor != "postgresql" or not connection.in_atomic_block or connection.needs_rollback:
            continue
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT setting::integer FROM pg_catalog.pg_settings WHERE name = 'idle_in_transaction_session_timeout'"
            )
            current = int(cursor.fetchone()[0])
            if 0 < current < milliseconds:
                _set_idle_limit(cursor, milliseconds)
                raised.append((connection, current))
    try:
        yield
    finally:
        for connection, previous in raised:
            if connection.in_atomic_block and not connection.needs_rollback:
                with connection.cursor() as cursor:
                    _set_idle_limit(cursor, previous)


def _set_idle_limit(cursor: Any, milliseconds: int) -> None:
    cursor.execute("SELECT set_config('idle_in_transaction_session_timeout', %s, true)", [f"{milliseconds}ms"])
