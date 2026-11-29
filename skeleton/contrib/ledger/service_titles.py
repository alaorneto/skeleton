"""Titles, installments and settlements (#546, #929)."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from skeleton.service_api import service_method
from skeleton.service_api.dto import DEFAULT_PAGE_SIZE, Page, paginate

from .models import Account, Settlement, Title
from .service_support import (
    _authorize_source,
    _category,
    _create_title_rows,
    _key,
    _readable_book,
    _source_or_book_replay_authorizer,
    _title_book,
    _title_call,
    _title_to_change,
    _title_to_read,
    _title_values,
    _uuid,
)
from .service_types import (
    SettlementInfo,
    TitleInfo,
    settlement_info,
    title_info,
)


class TitleMethods:
    """Methods of ``LedgerService`` on titles and settlements."""

    __slots__ = ()

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def create_title(
        self,
        *,
        actor: Any,
        direction: str,
        amount: int,
        due_date: date,
        description: str,
        category_key: str,
        idempotency_key: str,
        issue_date: date | None = None,
        counterparty_name: str = "",
        party_ref: str = "",
        party_kind: str = "",
        source_table: str | None = None,
        source_id: UUID | None = None,
        cost_center_id: UUID | None = None,
        book_id: UUID | None = None,
    ) -> TitleInfo:
        """Create a receivable or a payable; in an accrual book it posts the recognition entry.

        Autorização: com origem, ``update`` no registro de origem (sem leitura do livro); sem origem,
        gestão do livro; ``actor=None`` só em ``system_context``.
        Erros: NotFound; Forbidden; Unavailable com a app da origem desativada;
        Conflict("account_not_bound") com a chave da categoria ou de contrapartida sem vínculo;
        InvalidInput para direção, valor, datas, descrição ou chave inválidos.
        Efeitos: grava o título (e o lançamento de reconhecimento) na transação do chamador; a mesma
        ``idempotency_key`` da mesma origem devolve o título já criado.
        """
        values = _title_values(
            actor,
            direction=direction,
            amount=amount,
            due_date=due_date,
            description=description,
            issue_date=issue_date,
            counterparty_name=counterparty_name,
            party_ref=party_ref,
            party_kind=party_kind,
            source_table=source_table,
            source_id=source_id,
            cost_center_id=cost_center_id,
        )
        from skeleton.service_api import Conflict

        from . import idempotency

        book = _title_book(actor, source_table, source_id, book_id)
        key = _key(idempotency_key)
        scope = {"book_id": book.pk, "source_table": values["source_table"], "source_id": values["source_id"]}
        authorize = _source_or_book_replay_authorizer(
            actor, source_table=values["source_table"], source_id=values["source_id"]
        )
        if Title.objects.filter(source_app=values["source_app"], idempotency_key__startswith=f"{key}#").exists():
            raise Conflict("idempotency_conflict")

        def _make() -> Title:
            values["category_account"] = _category(book, category_key)
            return _title_call(lambda: _create_title_rows(actor, book, [{**values, "idempotency_key": key}])[0])

        return title_info(
            idempotency.create_or_replay(
                Title,
                source_app=values["source_app"],
                key=key,
                scope=scope,
                create=_make,
                authorize=authorize,
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def create_installments(
        self,
        *,
        actor: Any,
        direction: str,
        amount: int,
        count: int,
        first_due_date: date,
        description: str,
        category_key: str,
        idempotency_key: str,
        issue_date: date | None = None,
        counterparty_name: str = "",
        party_ref: str = "",
        party_kind: str = "",
        source_table: str | None = None,
        source_id: UUID | None = None,
        cost_center_id: UUID | None = None,
        book_id: UUID | None = None,
    ) -> tuple[TitleInfo, ...]:
        """Split ``amount`` in ``count`` monthly titles; the rounding rest goes to the last one.

        Due dates keep the day of ``first_due_date``, capped at the last day of shorter months.
        Autorização: a de ``create_title``.
        Erros: os de ``create_title``; InvalidInput para ``count`` fora de 2 a 120.
        Efeitos: grava as parcelas na transação do chamador; a mesma ``idempotency_key`` devolve as já
        criadas.
        """
        from skeleton.service_api import InvalidInput

        from . import titles

        if type(count) is not int or not 2 <= count <= 120:
            raise InvalidInput({"count": ["Use de 2 a 120 parcelas."]})
        values = _title_values(
            actor,
            direction=direction,
            amount=amount,
            due_date=first_due_date,
            description=description,
            issue_date=issue_date,
            counterparty_name=counterparty_name,
            party_ref=party_ref,
            party_kind=party_kind,
            source_table=source_table,
            source_id=source_id,
            cost_center_id=cost_center_id,
        )
        if amount < count:
            raise InvalidInput({"amount": ["Valor menor que o número de parcelas."]})
        from . import idempotency

        book = _title_book(actor, source_table, source_id, book_id)
        key = _key(idempotency_key)
        scope = {"book_id": book.pk, "source_table": values["source_table"], "source_id": values["source_id"]}
        authorize = _source_or_book_replay_authorizer(
            actor, source_table=values["source_table"], source_id=values["source_id"]
        )

        def _make() -> tuple[Title, ...]:
            values["category_account"] = _category(book, category_key)
            rows = []
            for number, part in enumerate(titles.split(amount, count), start=1):
                rows.append(
                    {
                        **values,
                        "amount": part,
                        "due_date": titles.add_months(first_due_date, number - 1),
                        "installment_number": number,
                        "installment_count": count,
                        "idempotency_key": f"{key}#{number}",
                        "description": f"{values['description']} ({number}/{count})"[:300],
                    }
                )
            return tuple(_title_call(lambda: _create_title_rows(actor, book, rows)))

        created = idempotency.create_or_replay_installments(
            Title,
            source_app=values["source_app"],
            key=key,
            count=count,
            scope=scope,
            create=_make,
            authorize=authorize,
        )
        return tuple(title_info(row) for row in created)

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def settle_title(
        self,
        *,
        actor: Any,
        title_id: UUID,
        amount: int,
        date: date,
        payment_account_id: UUID,
        method: str,
        expected_revision: int,
        idempotency_key: str,
        discount: int = 0,
        interest: int = 0,
        fee: int = 0,
    ) -> SettlementInfo:
        """Receive or pay all or part of a title's balance, posting the settlement entry.

        Autorização: a do título (origem ou gestão do livro).
        Erros: NotFound; Forbidden; Conflict("stale_revision") com a revisão do título divergente;
        Conflict("title_settled") com o título já baixado; Conflict("period_locked");
        Conflict("account_not_bound"); InvalidInput para valor acima do saldo, valores negativos,
        conta de pagamento inválida ou forma desconhecida.
        Efeitos: grava a baixa, o lançamento e o saldo do título na transação do chamador; a mesma
        ``idempotency_key`` no mesmo título devolve a baixa já feita.
        """
        from skeleton.service_api import Conflict

        from . import titles

        title = _title_to_change(actor, title_id)
        key = _key(idempotency_key)
        done = Settlement.objects.filter(title=title, idempotency_key=key).first()
        if done is not None:
            return settlement_info(done)
        if title.revision != expected_revision:
            raise Conflict("stale_revision")
        if title.status == Title.Status.SETTLED:
            raise Conflict("title_settled")
        account = Account.objects.filter(pk=_uuid(payment_account_id, "payment_account_id"), book=title.book).first()
        if account is None:
            from skeleton.service_api import InvalidInput

            raise InvalidInput({"payment_account_id": ["Use uma conta do livro."]})
        return _title_call(
            lambda: settlement_info(
                titles.settle(
                    title=title,
                    actor_id=getattr(actor, "pk", None),
                    amount=amount,
                    date=date,
                    payment_account=account,
                    method=method,
                    discount=discount,
                    interest=interest,
                    fee=fee,
                    idempotency_key=key,
                )
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def reverse_settlement(
        self, *, actor: Any, settlement_id: UUID, date: date, expected_revision: int, reason: str = ""
    ) -> TitleInfo:
        """Reverse a settlement: its entry is reversed and the balance goes back; the row stays.

        Autorização: a do título.
        Erros: NotFound; Forbidden; Conflict("stale_revision") com a revisão do título divergente;
        Conflict("already_reversed"); Conflict("period_locked").
        Efeitos: grava o estorno e o saldo na transação do chamador.
        """
        from skeleton.service_api import Conflict

        from . import titles

        settlement = Settlement.objects.filter(pk=_uuid(settlement_id, "settlement_id")).first()
        if settlement is None:
            from skeleton.service_api import NotFound

            raise NotFound()
        title = _title_to_change(actor, settlement.title_id)
        if title.revision != expected_revision:
            raise Conflict("stale_revision")
        if settlement.reversal_entry_id is not None:
            raise Conflict("already_reversed")
        return _title_call(
            lambda: title_info(
                titles.reverse_settlement(
                    settlement=settlement, title=title, actor_id=getattr(actor, "pk", None), date=date, reason=reason
                )
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def cancel_title(
        self, *, actor: Any, title_id: UUID, expected_revision: int, reason: str = "", date: date | None = None
    ) -> TitleInfo:
        """Cancel a title without live settlements; in an accrual book its recognition is reversed.

        Autorização: a do título.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); Conflict("title_has_settlements");
        Conflict("period_locked").
        Efeitos: grava o cancelamento (e o estorno do reconhecimento) na transação do chamador.
        """
        from django.utils import timezone

        from skeleton.service_api import Conflict

        from . import titles

        title = _title_to_change(actor, title_id)
        if title.revision != expected_revision:
            raise Conflict("stale_revision")
        when = date or timezone.localdate()
        return _title_call(
            lambda: title_info(
                titles.cancel(title=title, actor_id=getattr(actor, "pk", None), date=when, reason=reason)
            )
        )

    @service_method(read_only=True, since="0.1.0")
    def titles(
        self,
        *,
        actor: Any,
        book_id: UUID | None = None,
        direction: str | None = None,
        status: str | None = None,
        due_until: date | None = None,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Page[TitleInfo]:
        """Titles of a book, by due date, filtered by direction, status and due date.

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para filtro, cursor ou página inválidos.
        Efeitos: nenhum.
        """
        from skeleton.service_api import InvalidInput

        book = _readable_book(actor, book_id)
        rows = Title.objects.filter(book=book)
        if direction is not None:
            if direction not in Title.Direction.values:
                raise InvalidInput({"direction": ["Use receivable ou payable."]})
            rows = rows.filter(direction=direction)
        if status is not None:
            if status not in Title.Status.values:
                raise InvalidInput({"status": ["Situação desconhecida."]})
            rows = rows.filter(status=status)
        if due_until is not None:
            rows = rows.filter(due_date__lte=due_until)
        return paginate(rows.order_by("due_date", "sysid"), convert=title_info, page_size=page_size, cursor=cursor)

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def titles_for_source(self, *, actor: Any, table_key: str, record_id: UUID) -> tuple[TitleInfo, ...]:
        """Titles of one source record (at most 200): whoever reads the source knows its counterparty.

        Autorização: leitura do registro de origem; ``actor=None`` só em ``system_context``, com o
        registro vivo na organização do contexto (desde 0.2.0, #577).
        Erros: NotFound; InvalidInput.
        Efeitos: nenhum.
        """
        _authorize_source(actor, table_key, record_id, "read")
        rows = Title.objects.filter(source_table=table_key, source_id=_uuid(record_id, "record_id")).order_by(
            "due_date", "installment_number", "sysid"
        )[:200]
        return tuple(title_info(row) for row in rows)

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def title(self, *, actor: Any, title_id: UUID) -> TitleInfo:
        """One title, for its page, or for the revision that ``cancel_title`` and ``settle_title`` need.

        Autorização: leitura do livro, ou do registro de origem quando há origem; ``actor=None`` só
        em ``system_context``, como nas escritas do título (desde 0.2.0, #577).
        Erros: NotFound para inexistente, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        return title_info(_title_to_read(actor, title_id))

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def settlements(self, *, actor: Any, title_id: UUID) -> tuple[SettlementInfo, ...]:
        """Settlements of a title, oldest first.

        Autorização: leitura do livro do título, ou do registro de origem dele; ``actor=None`` só em
        ``system_context``, como nas escritas do título (desde 0.2.0, #577).
        Erros: NotFound.
        Efeitos: nenhum.
        """
        title = _title_to_read(actor, title_id)
        return tuple(settlement_info(row) for row in Settlement.objects.filter(title=title).order_by("date", "sysid"))
