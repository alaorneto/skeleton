"""Internal helpers of the ledger service API (#929): book and record lookups, validation, authorizers."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied

from .models import Account, AccountBinding, Book, CostCenter, Entry, RecurringTitle, Title
from .posting import LineDraft as PostingLine
from .registry import Key, PostingRule
from .service_types import (
    EntryInfo,
    ReportRow,
    entry_info,
)

APP_LABEL = "skeleton_ledger"


def _readable_book(actor: Any, book_id: Any = None) -> Book:
    """The book ``book_id`` (the default one when ``None``) if the actor reads it; NotFound otherwise."""
    from skeleton.service_api import NotFound, as_uuid

    from .policies import readable_books

    try:
        rows = readable_books(actor)
    except PermissionDenied:
        raise NotFound() from None
    book = (
        rows.filter(is_default=True).first()
        if book_id is None
        else rows.filter(pk=as_uuid(book_id, field="book_id")).first()
    )
    if book is None:
        raise NotFound()
    return book


def _managed_book(actor: Any, book_id: Any = None) -> Book:
    """A readable book the actor manages; Forbidden when it only reads it."""
    from skeleton.service_api import Forbidden

    from .policies import can_manage

    book = _readable_book(actor, book_id)
    if not can_manage(actor, book):
        raise Forbidden()
    return book


def _uuid(value: Any, field: str) -> UUID:
    from skeleton.service_api import as_uuid

    return as_uuid(value, field=field)


def _account(actor: Any, account_id: Any, *, manage: bool = False) -> Account:
    """The account if the actor reads its book (NotFound) and, with ``manage``, manages it (Forbidden)."""
    from skeleton.service_api import Forbidden, NotFound

    from .policies import can_manage, readable_books

    try:
        account = (
            Account.objects.select_related("book")
            .filter(pk=_uuid(account_id, "account_id"), book__in=readable_books(actor))
            .first()
        )
    except PermissionDenied:
        account = None
    if account is None:
        raise NotFound()
    if manage and not can_manage(actor, account.book):
        raise Forbidden()
    return account


def _app_active(app_label: str) -> bool:
    """Whether the app that owns a key or a rule is active in the organization (#543)."""
    from skeleton.system.applications import application_state

    if app_label == APP_LABEL:
        return True
    try:
        state = application_state(app_label)
    except KeyError:
        return False
    return bool(state["effective"])


MAX_WINDOW_DAYS = 5 * 366


def _date_window(start: Any, end: Any) -> tuple[date, date]:
    from datetime import datetime

    from skeleton.service_api import InvalidInput

    if not all(isinstance(value, date) and not isinstance(value, datetime) for value in (start, end)):
        raise InvalidInput({"start": ["Use datas."]})
    if end < start or (end - start).days > MAX_WINDOW_DAYS:
        raise InvalidInput({"end": ["Use uma janela de até cinco anos, com o fim depois do início."]})
    return start, end


def _key(value: Any, *, required: bool = True) -> str:
    import re

    from skeleton.service_api import InvalidInput

    if not required and value in ("", None):
        return ""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9:._-]{1,200}", value):
        raise InvalidInput({"idempotency_key": ["Use de 1 a 200 letras, dígitos e : . _ -."]})
    return value


def _create(*, book: Book, lines: Any, date: Any, description: Any, kind: str, actor: Any, **values: Any) -> Entry:
    from . import posting

    return posting.create_entry(
        book=book,
        lines=lines,
        date=date,
        description=description,
        kind=kind,
        actor_id=getattr(actor, "pk", None),
        **values,
    )


def _post(function: Any) -> EntryInfo:
    """Run a posting and translate its refusals to the public errors."""
    from skeleton.service_api import Conflict

    from . import posting

    try:
        return entry_info(function())
    except posting.PeriodLocked:
        raise Conflict("period_locked") from None
    except posting.AlreadyReversed:
        raise Conflict("already_reversed") from None
    except posting.ManagedByTitle:
        raise Conflict("managed_by_title") from None


def _entry(actor: Any, entry_id: Any, *, manage: bool = False) -> Entry:
    """A sealed entry of a book the actor reads (NotFound) and, with ``manage``, manages (Forbidden)."""
    from skeleton.service_api import Forbidden, NotFound

    from .policies import can_manage, readable_books

    try:
        entry = (
            Entry.objects.select_related("book")
            .filter(pk=_uuid(entry_id, "entry_id"), book__in=readable_books(actor), sealed_at__isnull=False)
            .first()
        )
    except PermissionDenied:
        entry = None
    if entry is None:
        raise NotFound()
    if manage and not can_manage(actor, entry.book):
        raise Forbidden()
    return entry


def _rule(code: Any) -> PostingRule:
    from skeleton.service_api import InvalidInput

    from .registry import get_rule

    try:
        return get_rule(code)
    except (KeyError, TypeError):
        raise InvalidInput({"rule": ["Regra de lançamento desconhecida."]}) from None


def _authorize_source(actor: Any, table_key: str, record_id: Any, action: str) -> None:
    """The actor may ``action`` the source record; the system context needs the record in the tenant.

    ``AccessService.require`` decides as ``require_record_action`` does, so a source of a derived
    table (``TableSpec.access_parent``) is authorized through its anchor (#565).
    """
    from django.apps import apps

    from skeleton.service_api import NotFound, Unavailable
    from skeleton.service_api.access import AccessService
    from skeleton.system.applications import require_application_enabled

    try:
        model = apps.get_model(table_key)
    except (LookupError, ValueError, TypeError, AttributeError):
        raise NotFound() from None
    try:
        require_application_enabled(model._meta.app_label)
    except PermissionDenied:
        raise Unavailable() from None
    identifier = _uuid(record_id, "record_id")
    if actor is None:
        if not model.objects.filter(pk=identifier).exists():
            raise NotFound()
        return
    AccessService().require(actor=actor, action=action, table_key=table_key, record_id=identifier)


def _posting_book(book_id: Any) -> Book:
    """The book an authorized posting goes to, read without the poster's book permission (#545)."""
    from skeleton.service_api import NotFound

    rows = Book.objects.all()
    book = (
        rows.filter(is_default=True).first() if book_id is None else rows.filter(pk=_uuid(book_id, "book_id")).first()
    )
    if book is None:
        raise NotFound()
    return book


def _rule_lines(
    book: Book,
    rule: PostingRule,
    amounts: Any,
    accounts: Any,
    cost_center_id: Any,
    party_ref: Any,
    party_kind: Any,
) -> tuple[PostingLine, ...]:
    """Resolve the accounts and amounts of a rule; a zero component drops its lines."""
    from skeleton.service_api import Conflict, InvalidInput

    if not isinstance(amounts, dict) or not all(type(value) is int and value >= 0 for value in amounts.values()):
        raise InvalidInput({"amounts": ["Valores são inteiros não negativos da menor unidade da moeda."]})
    if not isinstance(accounts, dict):
        raise InvalidInput({"accounts": ["Informe as contas por nome de parâmetro."]})
    if (
        not isinstance(party_ref, str)
        or len(party_ref) > 100
        or not isinstance(party_kind, str)
        or len(party_kind) > 50
    ):
        raise InvalidInput({"party_ref": ["Referência opaca de até 100 caracteres."]})
    bindings = dict(AccountBinding.objects.filter(book=book).values_list("key", "account_id"))
    center = _uuid(cost_center_id, "cost_center_id") if cost_center_id is not None else None
    lines = []
    for line in rule.lines:
        amount = amounts.get(line.amount, 0)
        if amount == 0:
            continue
        if isinstance(line.account, Key):
            account_id = bindings.get(line.account.code)
            if account_id is None:
                raise Conflict("account_not_bound", f"Vincule a chave {line.account.code} a uma conta do livro.")
        else:
            if line.account.name not in accounts:
                raise InvalidInput({"accounts": [f"Informe a conta {line.account.name}."]})
            account_id = _uuid(accounts[line.account.name], "accounts")
        lines.append(
            PostingLine(
                account_id=account_id,
                debit=amount if line.side == "debit" else 0,
                credit=amount if line.side == "credit" else 0,
                cost_center_id=center,
                party_ref=party_ref,
                party_kind=party_kind,
            )
        )
    return tuple(lines)


def _entry_to_change(actor: Any, entry_id: Any) -> Entry:
    """An entry to reverse: by the source record of its rule, or by the management of its book."""
    from skeleton.service_api import NotFound

    from .registry import get_rule

    entry = Entry.objects.select_related("book").filter(pk=_uuid(entry_id, "entry_id"), sealed_at__isnull=False).first()
    if entry is None:
        raise NotFound()
    if entry.source_table and entry.source_id is not None:
        try:
            action = get_rule(entry.rule).source_action
        except KeyError:
            action = "update"
        _authorize_source(actor, entry.source_table, entry.source_id, action)
        return entry
    if actor is None:
        raise NotFound()
    return _entry(actor, entry.pk, manage=True)


def _title_values(actor: Any, **raw: Any) -> dict[str, Any]:
    """Validated scalar fields of a new title (the book and the category are resolved apart)."""
    from datetime import datetime

    from django.utils import timezone

    from skeleton.service_api import InvalidInput

    if raw["direction"] not in Title.Direction.values:
        raise InvalidInput({"direction": ["Use receivable ou payable."]})
    if type(raw["amount"]) is not int or raw["amount"] <= 0:
        raise InvalidInput({"amount": ["Valor inteiro positivo da menor unidade da moeda."]})
    issue = raw["issue_date"] or timezone.localdate()
    for name, value in (("due_date", raw["due_date"]), ("issue_date", issue)):
        if not isinstance(value, date) or isinstance(value, datetime):
            raise InvalidInput({name: ["Use uma data."]})
    description = raw["description"]
    if not isinstance(description, str) or not description.strip() or len(description) > 300:
        raise InvalidInput({"description": ["Descreva o título (até 300 caracteres)."]})
    for name, limit in (("counterparty_name", 200), ("party_ref", 100), ("party_kind", 50)):
        if not isinstance(raw[name], str) or len(raw[name]) > limit:
            raise InvalidInput({name: [f"Até {limit} caracteres."]})
    source_table, source_id = raw["source_table"], raw["source_id"]
    if (source_table is None) != (source_id is None):
        raise InvalidInput({"source_table": ["Informe tabela e registro de origem juntos."]})
    return {
        "direction": raw["direction"],
        "amount": raw["amount"],
        "due_date": raw["due_date"],
        "issue_date": issue,
        "description": description.strip(),
        "counterparty_name": raw["counterparty_name"],
        "party_ref": raw["party_ref"],
        "party_kind": raw["party_kind"],
        "source_app": source_table.split(".", 1)[0] if source_table else "skeleton_ledger",
        "source_table": source_table or "",
        "source_id": _uuid(source_id, "source_id") if source_id is not None else None,
        "cost_center_id": _uuid(raw["cost_center_id"], "cost_center_id") if raw["cost_center_id"] is not None else None,
    }


def _title_book(actor: Any, source_table: Any, source_id: Any, book_id: Any) -> Book:
    """Book of a new title: authorized by the source record when there is one, else by the book."""
    if source_table:
        _authorize_source(actor, source_table, source_id, "update")
        return _posting_book(book_id)
    if actor is None:
        return _posting_book(book_id)
    return _managed_book(actor, book_id)


def _category(book: Book, key: Any) -> Account:
    from skeleton.service_api import Conflict, InvalidInput

    from .registry import get_key

    try:
        get_key(key)
    except (KeyError, TypeError):
        raise InvalidInput({"category_key": ["Chave de conta desconhecida."]}) from None
    account = Account.objects.filter(bindings__book=book, bindings__key=key, bindings__deleted_at__isnull=True).first()
    if account is None:
        raise Conflict("account_not_bound", f"Vincule a chave {key} a uma conta do livro.")
    return account


def _book_replay_authorizer(actor: Any) -> Any:
    """Re-authorize a replayed object by read access on its book via ``authorized_queryset`` (#888)."""
    from .policies import readable_books

    def _allowed(row: Any) -> bool:
        if actor is None:
            return True
        try:
            return readable_books(actor).filter(pk=row.book_id).exists()
        except PermissionDenied:
            return False

    return _allowed


def _source_or_book_replay_authorizer(actor: Any, *, source_table: str, source_id: Any) -> Any:
    """Re-authorize a replayed object by its already-authorized source or by book read access (#888)."""
    if source_table and source_id is not None:
        return lambda row: row.source_table == source_table and row.source_id == source_id
    return _book_replay_authorizer(actor)


def _create_title_rows(actor: Any, book: Book, rows: list[dict[str, Any]]) -> list[Title]:
    from django.db import transaction

    from skeleton.tenancy.context import current_context

    from . import titles

    created: list[Title] = []
    with transaction.atomic(using=current_context().using):
        for values in rows:
            created.append(titles.create_title(book=book, actor_id=getattr(actor, "pk", None), values=values))
    return created


def _title_call(function: Any) -> Any:
    """Run a title operation and translate its refusals to the public errors."""
    from skeleton.service_api import Conflict

    from . import posting, titles

    try:
        return function()
    except titles.AccountNotBound as error:
        raise Conflict("account_not_bound", f"Vincule a chave {error.key} a uma conta do livro.") from None
    except titles.TitleHasSettlements:
        raise Conflict("title_has_settlements") from None
    except posting.PeriodLocked:
        raise Conflict("period_locked") from None
    except posting.AlreadyReversed:
        raise Conflict("already_reversed") from None
    except posting.ManagedByTitle:
        raise Conflict("managed_by_title") from None


def _title_to_change(actor: Any, title_id: Any) -> Title:
    """A title locked for a change: by its source record, or by the management of its book."""
    from skeleton.service_api import NotFound

    title = Title.objects.select_related("book").filter(pk=_uuid(title_id, "title_id")).first()
    if title is None:
        raise NotFound()
    if title.source_table and title.source_id is not None:
        _authorize_source(actor, title.source_table, title.source_id, "update")
    elif actor is not None:
        _managed_book(actor, title.book_id)
    return Title.objects.select_related("book").select_for_update(of=("self",)).get(pk=title.pk)


def _title_to_read(actor: Any, title_id: Any) -> Title:
    """A title the actor reads; in ``system_context`` (``actor=None``) the same rule as ``_title_to_change``."""
    from skeleton.service_api import NotFound

    title = Title.objects.select_related("book").filter(pk=_uuid(title_id, "title_id")).first()
    if title is None:
        raise NotFound()
    if actor is None:
        # System reads mirror the system writes (#577): the tenant's own title, and with a source
        # only while the source record is alive in the organization.
        if title.source_table and title.source_id is not None:
            _authorize_source(None, title.source_table, title.source_id, "read")
        return title
    if title.source_table and title.source_id is not None:
        try:
            _authorize_source(actor, title.source_table, title.source_id, "read")
            return title
        except NotFound:
            pass
    _readable_book(actor, title.book_id)
    return title


_FREQUENCIES = ("weekly", "monthly", "yearly")


def _schedule(
    *,
    frequency: Any,
    interval: Any,
    day_of_month: Any,
    start_date: Any,
    end_date: Any,
    max_occurrences: Any,
    days_ahead: Any,
) -> dict[str, Any]:
    """Validated schedule fields of a recurring title."""
    from datetime import datetime

    from skeleton.service_api import InvalidInput

    def integer(value: Any, low: int, high: int) -> bool:
        return type(value) is int and low <= value <= high

    errors: dict[str, list[str]] = {}
    if frequency not in _FREQUENCIES:
        errors["frequency"] = ["Use weekly, monthly ou yearly."]
    if not integer(interval, 1, 52):
        errors["interval"] = ["Use de 1 a 52."]
    if day_of_month is not None and (frequency != "monthly" or not integer(day_of_month, 1, 31)):
        errors["day_of_month"] = ["Só em recorrência mensal, de 1 a 31."]
    for name, value in (("start_date", start_date), ("end_date", end_date)):
        if value is not None and (not isinstance(value, date) or isinstance(value, datetime)):
            errors[name] = ["Use uma data."]
    if start_date is None:
        errors["start_date"] = ["Use uma data."]
    if "start_date" not in errors and "end_date" not in errors and end_date is not None and end_date < start_date:
        errors["end_date"] = ["O fim vem depois do início."]
    if max_occurrences is not None and not integer(max_occurrences, 1, 100000):
        errors["max_occurrences"] = ["Use um inteiro positivo."]
    if not integer(days_ahead, 0, 366):
        errors["days_ahead"] = ["Use de 0 a 366 dias."]
    if errors:
        raise InvalidInput(errors)
    return {
        "frequency": frequency,
        "interval": interval,
        "day_of_month": day_of_month,
        "start_date": start_date,
        "end_date": end_date,
        "max_occurrences": max_occurrences,
        "days_ahead": days_ahead,
    }


def _book_cost_center(book: Book, cost_center_id: Any) -> Any:
    from skeleton.service_api import InvalidInput

    if cost_center_id is None:
        return None
    if not CostCenter.objects.filter(pk=cost_center_id, book=book, is_active=True).exists():
        raise InvalidInput({"cost_center_id": ["Use um centro de custo ativo do livro."]})
    return cost_center_id


def _recurrence_to_change(actor: Any, recurrence_id: Any, expected_revision: Any) -> RecurringTitle:
    from skeleton.service_api import Conflict, NotFound

    rule = RecurringTitle.objects.filter(pk=_uuid(recurrence_id, "recurrence_id")).first()
    if rule is None:
        raise NotFound()
    _managed_book(actor, rule.book_id)
    rule = RecurringTitle.objects.select_related("book").select_for_update(of=("self",)).get(pk=rule.pk)
    if type(expected_revision) is not int or rule.revision != expected_revision:
        raise Conflict("stale_revision", "A recorrência mudou.")
    return rule


def _as_of(value: Any) -> date:
    from datetime import datetime

    from skeleton.service_api import InvalidInput

    if not isinstance(value, date) or isinstance(value, datetime):
        raise InvalidInput({"as_of": ["Use uma data."]})
    return value


def _row_dict(row: ReportRow) -> dict[str, Any]:
    return {name: getattr(row, name) for name in ReportRow.__dataclass_fields__}
