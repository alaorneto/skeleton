"""Service API of the ledger (docs/service-api.md): the only module other apps may import (#542).

Besides ``LedgerService``, it re-exports the registration functions an app calls in ``ready()``
to declare its account keys and posting rules (#543, #545).

The methods live in one module per subject (``service_books``, ``service_entries``,
``service_titles``, ``service_recurrences`` and ``service_reports``), the DTOs in
``service_types`` and the internal helpers in ``service_support`` (#929). This module stays the
only one other apps import: it composes ``LedgerService`` and re-exports every name it had.
"""

from __future__ import annotations

from skeleton.service_api import ServiceAPI

from .posting import LineDraft as PostingLine
from .registry import AccountKey, Key, Param, PostingRule, RuleLine, register_account_key, register_posting_rule
from .service_books import BookMethods
from .service_entries import EntryMethods
from .service_recurrences import RecurrenceMethods
from .service_reports import ReportMethods
from .service_support import APP_LABEL as APP_LABEL
from .service_support import MAX_WINDOW_DAYS as MAX_WINDOW_DAYS
from .service_titles import TitleMethods
from .service_types import AccountInfo as AccountInfo
from .service_types import AccountKeyInfo as AccountKeyInfo
from .service_types import AgingBucket as AgingBucket
from .service_types import AgingInfo as AgingInfo
from .service_types import BalanceInfo as BalanceInfo
from .service_types import BookInfo as BookInfo
from .service_types import CashFlowInfo as CashFlowInfo
from .service_types import CashFlowMonth as CashFlowMonth
from .service_types import CostCenterInfo as CostCenterInfo
from .service_types import EntryInfo as EntryInfo
from .service_types import EntryLineInfo as EntryLineInfo
from .service_types import IncomeStatementInfo as IncomeStatementInfo
from .service_types import RecurrenceInfo as RecurrenceInfo
from .service_types import ReportRow as ReportRow
from .service_types import SettlementInfo as SettlementInfo
from .service_types import StatementInfo as StatementInfo
from .service_types import StatementLine as StatementLine
from .service_types import TitleInfo as TitleInfo
from .service_types import TrialBalanceInfo as TrialBalanceInfo
from .service_types import account_info as account_info
from .service_types import book_info as book_info
from .service_types import cost_center_info as cost_center_info
from .service_types import entry_info as entry_info
from .service_types import recurrence_info as recurrence_info
from .service_types import report_row as report_row
from .service_types import settlement_info as settlement_info
from .service_types import title_info as title_info

__all__ = [
    "AccountInfo",
    "AccountKey",
    "AccountKeyInfo",
    "AgingBucket",
    "AgingInfo",
    "BalanceInfo",
    "BookInfo",
    "CashFlowInfo",
    "CashFlowMonth",
    "CostCenterInfo",
    "EntryInfo",
    "EntryLineInfo",
    "IncomeStatementInfo",
    "LedgerService",
    "Key",
    "Param",
    "PostingLine",
    "PostingRule",
    "RecurrenceInfo",
    "ReportRow",
    "RuleLine",
    "SettlementInfo",
    "StatementInfo",
    "StatementLine",
    "TitleInfo",
    "TrialBalanceInfo",
    "register_posting_rule",
    "register_account_key",
]


class LedgerService(BookMethods, EntryMethods, TitleMethods, RecurrenceMethods, ReportMethods, ServiceAPI):
    """Books, chart of accounts, entries, titles and reports of the current organization."""

    app_label = APP_LABEL
