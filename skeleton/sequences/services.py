"""Gapless numbers per organization and period, allocated in the caller's transaction (#155).

The counter row of ``(organization, key, period)`` is locked with ``SELECT … FOR UPDATE``;
its first creation uses a savepoint and handles a concurrent unique conflict on
``sk_sequences_counter_period`` without acquiring ``organization_lock``, avoiding lock-order
inversions with callers that already hold the organization lock. Incrementing in the caller's
transaction is what makes the numbering gapless: a rollback of the business write also rolls
the counter back, and the next allocation reuses the number.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.common.exceptions import MissingTenantContext
from skeleton.tenancy.context import current_context

from .registry import get_sequence


@dataclass(frozen=True, slots=True)
class SequenceNumber:
    key: str
    period: str
    number: int
    formatted: str


def period_of(spec: Any, at: datetime) -> str:
    moment = at.astimezone(UTC)
    if spec.period == "year":
        return f"{moment.year:04d}"
    if spec.period == "month":
        return f"{moment.year:04d}-{moment.month:02d}"
    return ""


def _is_counter_unique_conflict(exc: IntegrityError) -> bool:
    cause = getattr(exc, "__cause__", None)
    constraint = getattr(getattr(cause, "diag", None), "constraint_name", None)
    return constraint == "sk_sequences_counter_period" or "sk_sequences_counter_period" in str(exc)


COUNTER_FIELDS = frozenset({"organization", "key", "period"})


def _is_counter_unique_violation(exc: ValidationError) -> bool:
    """The validation of the save saw the counter that another transaction committed meanwhile (#1263).

    Before that commit the ``INSERT`` meets the constraint (``IntegrityError``); after it, the
    uniqueness check of ``full_clean()`` finds the row first. Only the counter's own uniqueness
    counts: any other validation error is a real one.
    """
    errors = getattr(exc, "error_dict", None)
    if not errors or set(errors) != {NON_FIELD_ERRORS}:
        return False
    for error in errors[NON_FIELD_ERRORS]:
        check = (error.params or {}).get("unique_check")
        if error.code == "unique_together" and frozenset(check or ()) == COUNTER_FIELDS:
            continue
        if error.code == "unique":  # violation_error_code of sk_sequences_counter_period
            continue
        return False
    return True


def next_number(key: str, *, at: datetime | None = None) -> SequenceNumber:
    """The next number of ``key`` for the current organization; tenant context required."""
    from .models import SequenceCounter

    ctx = current_context()
    if ctx.organization_id is None:
        raise MissingTenantContext("Sequences are numbered per organization.")
    try:
        spec = get_sequence(key)
    except KeyError:
        raise ValidationError({"key": gettext("Sequência não declarada.")}) from None
    moment = at or timezone.now()
    if timezone.is_naive(moment):
        raise ValidationError({"at": gettext("Use data e hora com fuso.")})
    period = period_of(spec, moment)
    alias = ctx.using
    with transaction.atomic(using=alias):
        counter = SequenceCounter.objects.using(alias).select_for_update().filter(key=key, period=period).first()
        if counter is None:
            try:
                with transaction.atomic(using=alias):
                    counter = SequenceCounter(organization_id=ctx.organization_id, key=key, period=period, last_value=0)
                    counter.save(using=alias)
            except IntegrityError as exc:
                if not _is_counter_unique_conflict(exc):
                    raise
            except ValidationError as exc:
                if not _is_counter_unique_violation(exc):
                    raise
            counter = SequenceCounter.objects.using(alias).select_for_update().get(key=key, period=period)
        counter.last_value += 1
        counter.save(using=alias, update_fields={"last_value"})
    utc = moment.astimezone(UTC)
    formatted = spec.template.format(
        number=counter.last_value, year=f"{utc.year:04d}", month=f"{utc.month:02d}", period=period
    )
    return SequenceNumber(key=key, period=period, number=counter.last_value, formatted=formatted)
