"""F2 (#889): block direct reversal of accrual/settlement entries, bound composed settlement keys,
and keep a title or recurrence in its own book's currency and accounts.
"""

import datetime as dt

import pytest

from skeleton.contrib.ledger.models import Book, Entry
from skeleton.contrib.ledger.service_api import LedgerService
from skeleton.contrib.ledger.testing import account_id, enable_ledger, prepare_book
from skeleton.service_api import Conflict
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import acting_as

pytestmark = pytest.mark.usefixtures("skeleton_db")
DAY = dt.date(2027, 5, 10)


def _setup_org(slug: str):
    from skeleton.accounts.models import User
    from skeleton.tenancy.services import create_organization

    with system_context(reason="test:ledger-f2-user"):
        admin = User.objects.create_user(email=f"admin-{slug}@example.com", password="StrongPassword123!")
    org = create_organization(name=f"Org {slug}", slug=slug, owner=admin)
    enable_ledger(org)
    return org, admin


def test_reverse_rejects_accrual_and_settlement_entries_while_title_flows_work():
    org, admin = _setup_org("f2-reverse")
    service = LedgerService()
    with acting_as(admin, org) as actor:
        prepare_book(actor, basis="accrual")
        cash = account_id(actor, "1.1")
        title = service.create_title(
            actor=actor,
            direction="receivable",
            amount=5000,
            due_date=DAY,
            issue_date=DAY,
            description="Honorarios",
            category_key="ledger.revenue",
            idempotency_key="f2-t1",
        )
        # Direct reverse of accrual entry is refused with Conflict("managed_by_title").
        accrual = Entry.objects.get(kind=Entry.Kind.ACCRUAL)
        with pytest.raises(Conflict) as err:
            service.reverse(actor=actor, entry_id=accrual.pk, date=DAY, reason="direto")
        assert err.value.code == "managed_by_title"

        settlement = service.settle_title(
            actor=actor,
            title_id=title.sysid,
            amount=5000,
            date=DAY,
            payment_account_id=cash,
            method="pix",
            expected_revision=title.revision,
            idempotency_key="f2-s1",
        )
        # Direct reverse of settlement entry is refused with Conflict("managed_by_title").
        with pytest.raises(Conflict) as err:
            service.reverse(actor=actor, entry_id=settlement.entry_id, date=DAY, reason="direto")
        assert err.value.code == "managed_by_title"

        # Proper flows: reverse_settlement and cancel_title continue working.
        updated = service.title(actor=actor, title_id=title.sysid)
        reopened = service.reverse_settlement(
            actor=actor,
            settlement_id=settlement.sysid,
            date=DAY,
            expected_revision=updated.revision,
            reason="estorno",
        )
        assert reopened.status == "open"
        cancelled = service.cancel_title(
            actor=actor,
            title_id=title.sysid,
            expected_revision=reopened.revision,
            reason="cancelado",
            date=DAY,
        )
        assert cancelled.status == "cancelled"


def test_settle_title_accepts_180_char_idempotency_key_and_replays():
    org, admin = _setup_org("f2-longkey")
    service = LedgerService()
    long_key = "k" * 180
    with acting_as(admin, org) as actor:
        prepare_book(actor)
        cash = account_id(actor, "1.1")
        title = service.create_title(
            actor=actor,
            direction="receivable",
            amount=10000,
            due_date=DAY,
            issue_date=DAY,
            description="Venda longa",
            category_key="ledger.revenue",
            idempotency_key="f2-long-title",
        )
        first = service.settle_title(
            actor=actor,
            title_id=title.sysid,
            amount=10000,
            date=DAY,
            payment_account_id=cash,
            method="pix",
            expected_revision=title.revision,
            idempotency_key=long_key,
        )
        replayed = service.settle_title(
            actor=actor,
            title_id=title.sysid,
            amount=10000,
            date=DAY,
            payment_account_id=cash,
            method="pix",
            expected_revision=title.revision,
            idempotency_key=long_key,
        )
        assert replayed.sysid == first.sysid
        assert len(Entry.objects.get(pk=first.entry_id).idempotency_key) <= 200


def test_a_title_and_a_recurrence_stay_in_their_own_book_and_currency():
    org, admin = _setup_org("f2-multibook")
    service = LedgerService()
    with acting_as(admin, org) as actor:
        prepare_book(actor)
        # Create a second book in JPY (exponent 0: 1500 means ¥1500, not ¥15.00).
        book_jpy = Book(
            organization=org,
            owner=admin,
            name="Livro JPY",
            currency="JPY",
            basis=Book.Basis.CASH,
            is_default=False,
            visibility=Book.Visibility.ORGANIZATION,
        )
        book_jpy.save()
        service.apply_chart(actor=actor, book_id=book_jpy.pk)
        jpy_cash = account_id(actor, "1.1", book_id=book_jpy.pk)
        title = service.create_title(
            actor=actor,
            book_id=book_jpy.pk,
            direction="receivable",
            amount=1500,
            due_date=DAY,
            issue_date=DAY,
            description="Fatura JPY",
            category_key="ledger.revenue",
            idempotency_key="f2-jpy-t1",
        )
        rule = service.create_recurrence(
            actor=actor,
            book_id=book_jpy.pk,
            direction="receivable",
            amount=2500,
            description="Aluguel JPY",
            category_key="ledger.revenue",
            frequency="monthly",
            interval=1,
            start_date=DAY,
            idempotency_key="f2-jpy-r1",
        )

    # The amounts are integers in the JPY minor unit (exponent 0): 1500 means ¥1500, not ¥15.00.
    with acting_as(admin, org) as actor:
        assert service.title(actor=actor, title_id=title.sysid).amount == 1500
        assert [item.amount for item in service.recurrences(actor=actor, book_id=book_jpy.pk)] == [2500]
        settled = service.settle_title(
            actor=actor,
            title_id=title.sysid,
            amount=1500,
            date=DAY,
            payment_account_id=jpy_cash,
            method="transfer",
            expected_revision=title.revision,
            idempotency_key="jpy-settle",
        )
        assert service.title(actor=actor, title_id=title.sysid).status == "settled"
        assert Entry.objects.get(pk=settled.entry_id).book_id == book_jpy.pk
    assert rule.book_id == book_jpy.pk
