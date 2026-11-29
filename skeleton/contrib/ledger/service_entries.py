"""Entries: manual and rule posting, reversal and reading (#544, #929)."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from skeleton.service_api import service_method
from skeleton.service_api.dto import DEFAULT_PAGE_SIZE, Page, paginate

from .models import Entry
from .posting import LineDraft as PostingLine
from .service_support import (
    _authorize_source,
    _book_replay_authorizer,
    _create,
    _date_window,
    _entry,
    _entry_to_change,
    _key,
    _managed_book,
    _post,
    _posting_book,
    _readable_book,
    _rule,
    _rule_lines,
    _source_or_book_replay_authorizer,
    _uuid,
)
from .service_types import (
    EntryInfo,
    entry_info,
)


class EntryMethods:
    """Methods of ``LedgerService`` on entries."""

    __slots__ = ()

    @service_method(read_only=False, since="0.1.0")
    def post_manual(
        self,
        *,
        actor: Any,
        lines: tuple[PostingLine, ...],
        date: date,
        description: str,
        idempotency_key: str,
        book_id: UUID | None = None,
    ) -> EntryInfo:
        """Post a manual entry with explicit lines: created, numbered and sealed in one transaction.

        Autorização: gestão do livro (update).
        Erros: NotFound; Forbidden; Conflict("period_locked") com a data na trava; InvalidInput para
        partidas que não fecham, uma só partida, conta-grupo, inativa ou de outro livro, data ou
        chave inválidas.
        Efeitos: grava o lançamento, as partidas e o selo na transação do chamador; a mesma
        ``idempotency_key`` devolve o lançamento já criado.
        """
        book = _managed_book(actor, book_id)
        return _post(
            lambda: _create(
                book=book,
                lines=lines,
                date=date,
                description=description,
                kind=Entry.Kind.MANUAL,
                actor=actor,
                idempotency_key=_key(idempotency_key),
                authorize_replay=_book_replay_authorizer(actor),
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def reverse(
        self,
        *,
        actor: Any,
        entry_id: UUID,
        date: date,
        reason: str = "",
        idempotency_key: str = "",
        expected_revision: int | None = None,
    ) -> EntryInfo:
        """Reverse an entry once: the inverse entry, linked by ``reverses``; a reversal is not reversible.

        Autorização: gestão do livro do lançamento; um lançamento com origem (#545) também pela ação
        da regra no registro de origem, sem ler o livro; ``actor=None`` só em ``system_context``.
        Erros: NotFound; Forbidden; Conflict("already_reversed"); Conflict("period_locked");
        Conflict("managed_by_title") para lançamentos de reconhecimento ou baixa de título;
        Conflict("idempotency_conflict"); Conflict("stale_revision") com ``expected_revision`` divergente;
        InvalidInput para estornar um estorno.
        Efeitos: grava o estorno selado na transação do chamador.
        """
        from skeleton.service_api import Conflict

        from . import posting

        entry = _entry_to_change(actor, entry_id)
        if expected_revision is not None and entry.revision != expected_revision:
            raise Conflict("stale_revision")
        return _post(
            lambda: posting.reverse_entry(
                entry=entry,
                date=date,
                reason=reason,
                actor_id=getattr(actor, "pk", None),
                idempotency_key=_key(idempotency_key, required=False),
                authorize_replay=_source_or_book_replay_authorizer(
                    actor, source_table=entry.source_table, source_id=entry.source_id
                ),
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def post(
        self,
        *,
        actor: Any,
        rule: str,
        amounts: dict[str, int],
        date: date,
        description: str,
        source_id: UUID,
        idempotency_key: str,
        accounts: dict[str, UUID] | None = None,
        book_id: UUID | None = None,
        cost_center_id: UUID | None = None,
        party_ref: str = "",
        party_kind: str = "",
    ) -> EntryInfo:
        """Post an entry by a rule declared in code, authorized by the source record (#545).

        Whoever may act on the source record (an appointment, a sale) posts without reading the book.
        The description cites the number of the source document, never the name of a person.
        Autorização: a ação da regra (``source_action``) no registro ``source_id`` da tabela de origem
        dela; ``actor=None`` só em ``system_context`` (a origem precisa existir na organização).
        Erros: NotFound para origem inexistente, ilegível ou de outra organização, ou sem livro
        padrão; Forbidden sem a ação na origem; Unavailable com a app da origem desativada;
        Conflict("account_not_bound") com a chave sem vínculo no livro; Conflict("period_locked");
        Conflict("idempotency_conflict"); InvalidInput para regra desconhecida, valores inválidos,
        ``Param`` ausente ou de outro livro e resultado desbalanceado.
        Efeitos: cria, parte e sela o lançamento na transação do chamador; a mesma chave da mesma
        origem, livro e tipo devolve o lançamento já criado.
        """
        from . import idempotency, posting

        definition = _rule(rule)
        _authorize_source(actor, definition.source_table_key, source_id, definition.source_action)
        book = _posting_book(book_id)
        key = _key(idempotency_key)
        source_uuid = _uuid(source_id, "source_id")
        authorize = _source_or_book_replay_authorizer(
            actor, source_table=definition.source_table_key, source_id=source_uuid
        )
        found = idempotency.find_replay(
            Entry,
            source_app=definition.app_label,
            key=key,
            scope=posting.entry_scope(
                book_id=book.pk,
                source_table=definition.source_table_key,
                source_id=source_uuid,
                kind=Entry.Kind.RULE,
            ),
            authorize=authorize,
        )
        if found is not None:
            return entry_info(found)
        lines = _rule_lines(book, definition, amounts, accounts or {}, cost_center_id, party_ref, party_kind)
        return _post(
            lambda: _create(
                book=book,
                lines=lines,
                date=date,
                description=description,
                kind=Entry.Kind.RULE,
                actor=actor,
                rule=definition.code,
                source_app=definition.app_label,
                source_table=definition.source_table_key,
                source_id=source_uuid,
                idempotency_key=key,
                authorize_replay=authorize,
            )
        )

    @service_method(read_only=True, since="0.1.0")
    def entries_for_source(self, *, actor: Any, table_key: str, record_id: UUID) -> tuple[EntryInfo, ...]:
        """The sealed entries of one source record (at most 200), for the app to show them next to it.

        Autorização: leitura do registro de origem (não exige leitura do livro).
        Erros: NotFound para origem inexistente, ilegível ou de outra organização; InvalidInput.
        Efeitos: nenhum.
        """
        _authorize_source(actor, table_key, record_id, "read")
        rows = Entry.objects.filter(
            source_table=table_key, source_id=_uuid(record_id, "record_id"), sealed_at__isnull=False
        ).order_by("date", "number", "sysid")[:200]
        return tuple(entry_info(row) for row in rows)

    @service_method(read_only=True, since="0.1.0")
    def entry(self, *, actor: Any, entry_id: UUID) -> EntryInfo:
        """One sealed entry with its lines.

        Autorização: leitura do livro.
        Erros: NotFound para lançamento inexistente, ilegível ou de outra organização.
        Efeitos: nenhum.
        """
        return entry_info(_entry(actor, entry_id))

    @service_method(read_only=True, since="0.1.0")
    def entries(
        self,
        *,
        actor: Any,
        start: date,
        end: date,
        book_id: UUID | None = None,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Page[EntryInfo]:
        """Sealed entries of a book in ``[start, end]`` (at most five years), by date and number.

        Autorização: leitura do livro.
        Erros: NotFound; InvalidInput para janela inválida, cursor ou página.
        Efeitos: nenhum.
        """
        book = _readable_book(actor, book_id)
        start, end = _date_window(start, end)
        rows = Entry.objects.filter(book=book, sealed_at__isnull=False, date__gte=start, date__lte=end).order_by(
            "date", "number", "sysid"
        )
        return paginate(rows, convert=entry_info, page_size=page_size, cursor=cursor)
