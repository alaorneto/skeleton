"""DTOs of the ledger service API and the converters from rows (#929).

Imported by other apps only through ``skeleton.contrib.ledger.service_api``, which re-exports them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from skeleton.service_api.dto import Page

from .models import Account, Book, CostCenter, Entry, EntryLine, RecurringTitle, Settlement, Title


@dataclass(frozen=True, slots=True)
class BookInfo:
    sysid: UUID
    name: str
    currency: str
    basis: str
    is_default: bool
    locked_until: date | None
    revision: int
    writable: bool = False  # Whether the actor manages the book (update on it).


def book_info(book: Book, *, writable: bool = False) -> BookInfo:
    return BookInfo(
        sysid=book.pk,
        name=book.name,
        currency=book.currency,
        basis=book.basis,
        is_default=book.is_default,
        locked_until=book.locked_until,
        revision=book.revision,
        writable=writable,
    )


@dataclass(frozen=True, slots=True)
class AccountInfo:
    sysid: UUID
    book_id: UUID
    code: str
    name: str
    kind: str
    parent_id: UUID | None
    is_group: bool
    is_active: bool
    revision: int


def account_info(account: Account) -> AccountInfo:
    return AccountInfo(
        account.pk,
        account.book_id,
        account.code,
        account.name,
        account.kind,
        account.parent_id,
        account.is_group,
        account.is_active,
        account.revision,
    )


@dataclass(frozen=True, slots=True)
class AccountKeyInfo:
    """A registered account key and the account the book binds it to (``None``: not bound)."""

    code: str
    label: str
    kind: str
    account_id: UUID | None


@dataclass(frozen=True, slots=True)
class CostCenterInfo:
    sysid: UUID
    book_id: UUID
    code: str
    name: str
    is_active: bool
    revision: int


def cost_center_info(center: CostCenter) -> CostCenterInfo:
    return CostCenterInfo(center.pk, center.book_id, center.code, center.name, center.is_active, center.revision)


@dataclass(frozen=True, slots=True)
class EntryLineInfo:
    sysid: UUID
    account_id: UUID
    debit: int
    credit: int
    memo: str
    cost_center_id: UUID | None
    party_ref: str
    party_kind: str


@dataclass(frozen=True, slots=True)
class EntryInfo:
    sysid: UUID
    book_id: UUID
    year: int
    number: int
    date: date
    description: str
    kind: str
    rule: str
    source_app: str
    source_table: str
    source_id: UUID | None
    reverses_id: UUID | None
    reversed_by_id: UUID | None
    total: int
    sealed: bool
    digest: str
    lines: tuple[EntryLineInfo, ...]
    revision: int = 0


def entry_info(entry: Entry) -> EntryInfo:
    lines = tuple(
        EntryLineInfo(
            line.pk,
            line.account_id,
            line.debit,
            line.credit,
            line.memo,
            line.cost_center_id,
            line.party_ref,
            line.party_kind,
        )
        for line in EntryLine.objects.filter(entry=entry).order_by("sysid")
    )
    reversal = Entry.objects.filter(reverses=entry).values_list("pk", flat=True).first()
    return EntryInfo(
        sysid=entry.pk,
        book_id=entry.book_id,
        year=entry.year,
        number=entry.number,
        date=entry.date,
        description=entry.description,
        kind=entry.kind,
        rule=entry.rule,
        source_app=entry.source_app,
        source_table=entry.source_table,
        source_id=entry.source_id,
        reverses_id=entry.reverses_id,
        reversed_by_id=reversal,
        total=entry.total,
        sealed=entry.sealed_at is not None,
        digest=entry.seal_digest,
        lines=lines,
        revision=entry.revision,
    )


@dataclass(frozen=True, slots=True)
class TitleInfo:
    sysid: UUID
    book_id: UUID
    direction: str
    description: str
    counterparty_name: str
    party_ref: str
    party_kind: str
    category_account_id: UUID
    cost_center_id: UUID | None
    amount: int
    amount_settled: int
    balance: int
    issue_date: date
    due_date: date
    status: str
    source_table: str
    source_id: UUID | None
    installment_number: int | None
    installment_count: int | None
    revision: int


def title_info(title: Title) -> TitleInfo:
    return TitleInfo(
        sysid=title.pk,
        book_id=title.book_id,
        direction=title.direction,
        description=title.description,
        counterparty_name=title.counterparty_name,
        party_ref=title.party_ref,
        party_kind=title.party_kind,
        category_account_id=title.category_account_id,
        cost_center_id=title.cost_center_id,
        amount=title.amount,
        amount_settled=title.amount_settled,
        balance=title.balance,
        issue_date=title.issue_date,
        due_date=title.due_date,
        status=title.status,
        source_table=title.source_table,
        source_id=title.source_id,
        installment_number=title.installment_number,
        installment_count=title.installment_count,
        revision=title.revision,
    )


@dataclass(frozen=True, slots=True)
class SettlementInfo:
    sysid: UUID
    title_id: UUID
    date: date
    amount: int
    discount: int
    interest: int
    fee: int
    payment_account_id: UUID
    method: str
    entry_id: UUID
    reversal_entry_id: UUID | None
    revision: int


def settlement_info(settlement: Settlement) -> SettlementInfo:
    return SettlementInfo(
        settlement.pk,
        settlement.title_id,
        settlement.date,
        settlement.amount,
        settlement.discount,
        settlement.interest,
        settlement.fee,
        settlement.payment_account_id,
        settlement.method,
        settlement.entry_id,
        settlement.reversal_entry_id,
        settlement.revision,
    )


@dataclass(frozen=True, slots=True)
class RecurrenceInfo:
    sysid: UUID
    book_id: UUID
    direction: str
    description: str
    counterparty_name: str
    category_account_id: UUID
    cost_center_id: UUID | None
    amount: int
    frequency: str
    interval: int
    day_of_month: int | None
    start_date: date
    end_date: date | None
    max_occurrences: int | None
    next_due: date | None
    generated_count: int
    days_ahead: int
    is_active: bool
    ended: bool
    revision: int


def recurrence_info(rule: RecurringTitle) -> RecurrenceInfo:
    from .recurrence import ended

    return RecurrenceInfo(
        sysid=rule.pk,
        book_id=rule.book_id,
        direction=rule.direction,
        description=rule.description,
        counterparty_name=rule.counterparty_name,
        category_account_id=rule.category_account_id,
        cost_center_id=rule.cost_center_id,
        amount=rule.amount,
        frequency=rule.frequency,
        interval=rule.interval,
        day_of_month=rule.day_of_month,
        start_date=rule.start_date,
        end_date=rule.end_date,
        max_occurrences=rule.max_occurrences,
        next_due=None if ended(rule, rule.next_due) else rule.next_due,
        generated_count=rule.generated_count,
        days_ahead=rule.days_ahead,
        is_active=rule.is_active,
        ended=ended(rule, rule.next_due),
        revision=rule.revision,
    )


@dataclass(frozen=True, slots=True)
class BalanceInfo:
    """Balance of an account on ``as_of``, in the natural sign of its kind (groups sum descendants)."""

    account_id: UUID
    code: str
    name: str
    kind: str
    is_group: bool
    as_of: date
    debit: int
    credit: int
    balance: int


@dataclass(frozen=True, slots=True)
class ReportRow:
    """One account of a trial balance or an income statement: ``closing = opening ± (debit - credit)``."""

    account_id: UUID
    code: str
    name: str
    kind: str
    parent_id: UUID | None
    is_group: bool
    opening: int
    debit: int
    credit: int
    closing: int


@dataclass(frozen=True, slots=True)
class TrialBalanceInfo:
    start: date
    end: date
    rows: tuple[ReportRow, ...]
    total_debit: int
    total_credit: int


@dataclass(frozen=True, slots=True)
class IncomeStatementInfo:
    start: date
    end: date
    revenue: int
    expense: int
    result: int
    rows: tuple[ReportRow, ...]


@dataclass(frozen=True, slots=True)
class StatementLine:
    line_id: UUID
    entry_id: UUID
    date: date
    year: int
    number: int
    description: str
    memo: str
    debit: int
    credit: int
    balance: int


@dataclass(frozen=True, slots=True)
class StatementInfo:
    account_id: UUID
    start: date
    end: date
    opening: int
    page: Page[StatementLine]


@dataclass(frozen=True, slots=True)
class CashFlowMonth:
    month: date
    realized_in: int
    realized_out: int
    forecast_in: int
    forecast_out: int


@dataclass(frozen=True, slots=True)
class CashFlowInfo:
    start: date
    end: date
    opening: int
    realized_in: int
    realized_out: int
    closing: int
    forecast_in: int
    forecast_out: int
    months: tuple[CashFlowMonth, ...]


@dataclass(frozen=True, slots=True)
class AgingBucket:
    name: str
    amount: int
    count: int


@dataclass(frozen=True, slots=True)
class AgingInfo:
    as_of: date
    direction: str
    total: int
    buckets: tuple[AgingBucket, ...]


def report_row(node: Any) -> ReportRow:
    account = node.account
    return ReportRow(
        account_id=account.pk,
        code=account.code,
        name=account.name,
        kind=account.kind,
        parent_id=account.parent_id,
        is_group=account.is_group,
        opening=node.opening,
        debit=node.debit,
        credit=node.credit,
        closing=node.closing,
    )
