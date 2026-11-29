"""Recurring titles (#929)."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from skeleton.service_api import service_method

from .models import RecurringTitle
from .service_support import (
    _book_cost_center,
    _book_replay_authorizer,
    _category,
    _key,
    _managed_book,
    _readable_book,
    _recurrence_to_change,
    _schedule,
    _title_values,
)
from .service_types import (
    RecurrenceInfo,
    recurrence_info,
)


class RecurrenceMethods:
    """Methods of ``LedgerService`` on recurring titles."""

    __slots__ = ()

    @service_method(read_only=False, since="0.1.0")
    def create_recurrence(
        self,
        *,
        actor: Any,
        direction: str,
        amount: int,
        description: str,
        category_key: str,
        frequency: str,
        start_date: date,
        idempotency_key: str,
        interval: int = 1,
        day_of_month: int | None = None,
        end_date: date | None = None,
        max_occurrences: int | None = None,
        days_ahead: int = 30,
        counterparty_name: str = "",
        party_ref: str = "",
        party_kind: str = "",
        cost_center_id: UUID | None = None,
        book_id: UUID | None = None,
    ) -> RecurrenceInfo:
        """Create a rule that generates a title per occurrence, ``days_ahead`` days before it falls due.

        ``frequency`` is ``weekly``, ``monthly`` or ``yearly``, every ``interval``; a monthly rule may fix
        ``day_of_month`` (days past the end of a shorter month fall on its last day). The rule ends at
        ``end_date`` or after ``max_occurrences`` titles. The job ``ledger.recurrences`` generates the
        titles daily.
        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; Conflict("account_not_bound"); InvalidInput.
        Efeitos: grava a recorrência na transação do chamador; a mesma ``idempotency_key`` devolve a
        recorrência já criada.
        """
        from .recurrence import first_due

        values = _title_values(
            actor,
            direction=direction,
            amount=amount,
            due_date=start_date,
            description=description,
            issue_date=start_date,
            counterparty_name=counterparty_name,
            party_ref=party_ref,
            party_kind=party_kind,
            source_table=None,
            source_id=None,
            cost_center_id=cost_center_id,
        )
        from . import idempotency

        book = _managed_book(actor, book_id)
        key = _key(idempotency_key)
        source_app = values["source_app"]
        scope = {"book_id": book.pk}
        authorize = _book_replay_authorizer(actor)

        def _make() -> RecurringTitle:
            schedule = _schedule(
                frequency=frequency,
                interval=interval,
                day_of_month=day_of_month,
                start_date=start_date,
                end_date=end_date,
                max_occurrences=max_occurrences,
                days_ahead=days_ahead,
            )
            rule = RecurringTitle(
                organization_id=book.organization_id,
                book=book,
                direction=values["direction"],
                description=values["description"],
                counterparty_name=values["counterparty_name"],
                party_ref=values["party_ref"],
                party_kind=values["party_kind"],
                category_account=_category(book, category_key),
                cost_center_id=_book_cost_center(book, values["cost_center_id"]),
                amount=values["amount"],
                source_app=source_app,
                idempotency_key=key,
                **schedule,
            )
            rule.next_due = first_due(rule)
            rule.save()
            return rule

        return recurrence_info(
            idempotency.create_or_replay(
                RecurringTitle,
                source_app=source_app,
                key=key,
                scope=scope,
                create=_make,
                authorize=authorize,
            )
        )

    @service_method(read_only=False, since="0.1.0")
    def update_recurrence(
        self, *, actor: Any, recurrence_id: UUID, data: dict[str, Any], expected_revision: int
    ) -> RecurrenceInfo:
        """Change the next occurrences of a rule, with CAS; the titles already generated stay as they are.

        ``data`` accepts ``amount``, ``description``, ``counterparty_name``, ``party_ref``,
        ``party_kind``, ``cost_center_id``, ``end_date``, ``max_occurrences`` and ``days_ahead``.
        Extending the end date or the occurrence limit of a rule that ended resumes it.
        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); InvalidInput.
        Efeitos: grava a alteração (auditada) na transação do chamador.
        """
        from skeleton.service_api import InvalidInput

        allowed = {
            "amount",
            "description",
            "counterparty_name",
            "party_ref",
            "party_kind",
            "cost_center_id",
            "end_date",
            "max_occurrences",
            "days_ahead",
        }
        if not isinstance(data, dict) or not data or set(data) - allowed:
            raise InvalidInput({"data": [f"Campos aceitos: {', '.join(sorted(allowed))}."]})
        rule = _recurrence_to_change(actor, recurrence_id, expected_revision)
        merged = {
            "direction": rule.direction,
            "amount": data.get("amount", rule.amount),
            "due_date": rule.start_date,
            "issue_date": rule.start_date,
            "description": data.get("description", rule.description),
            "counterparty_name": data.get("counterparty_name", rule.counterparty_name),
            "party_ref": data.get("party_ref", rule.party_ref),
            "party_kind": data.get("party_kind", rule.party_kind),
            "source_table": None,
            "source_id": None,
            "cost_center_id": data.get("cost_center_id", rule.cost_center_id),
        }
        values = _title_values(actor, **merged)
        schedule = _schedule(
            frequency=rule.frequency,
            interval=rule.interval,
            day_of_month=rule.day_of_month,
            start_date=rule.start_date,
            end_date=data.get("end_date", rule.end_date),
            max_occurrences=data.get("max_occurrences", rule.max_occurrences),
            days_ahead=data.get("days_ahead", rule.days_ahead),
        )
        rule.amount = values["amount"]
        rule.description = values["description"]
        rule.counterparty_name = values["counterparty_name"]
        rule.party_ref = values["party_ref"]
        rule.party_kind = values["party_kind"]
        rule.cost_center_id = _book_cost_center(rule.book, values["cost_center_id"])
        rule.end_date = schedule["end_date"]
        rule.max_occurrences = schedule["max_occurrences"]
        rule.days_ahead = schedule["days_ahead"]
        rule.save()
        return recurrence_info(rule)

    @service_method(read_only=False, since="0.1.0")
    def pause(self, *, actor: Any, recurrence_id: UUID, expected_revision: int) -> RecurrenceInfo:
        """Stop generating the titles of a rule, with CAS.

        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: grava a pausa; os títulos já gerados ficam.
        """
        rule = _recurrence_to_change(actor, recurrence_id, expected_revision)
        if rule.is_active:
            rule.is_active = False
            rule.save(update_fields={"is_active"})
        return recurrence_info(rule)

    @service_method(read_only=False, since="0.1.0")
    def resume(self, *, actor: Any, recurrence_id: UUID, expected_revision: int) -> RecurrenceInfo:
        """Generate the titles of a paused rule again, with CAS.

        The occurrences that fell due while it was paused are skipped: the job generates from today
        on, up to ``days_ahead`` days ahead.
        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: grava a retomada.
        """
        from django.utils import timezone

        from .recurrence import skip_past

        rule = _recurrence_to_change(actor, recurrence_id, expected_revision)
        if not rule.is_active:
            rule.is_active = True
            rule.next_due = skip_past(rule, timezone.localdate())
            rule.save(update_fields={"is_active", "next_due"})
        return recurrence_info(rule)

    @service_method(read_only=True, since="0.1.0")
    def recurrences(self, *, actor: Any, book_id: UUID | None = None) -> tuple[RecurrenceInfo, ...]:
        """The recurring titles of a book.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        book = _readable_book(actor, book_id)
        return tuple(recurrence_info(rule) for rule in RecurringTitle.objects.filter(book=book))
