"""Books, chart of accounts, account keys, cost centers and the period lock (#543, #929)."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied

from skeleton.service_api import service_method
from skeleton.service_api.dto import DEFAULT_PAGE_SIZE, Page, paginate

from .models import Account, AccountBinding, Book, CostCenter
from .service_support import (
    _account,
    _app_active,
    _managed_book,
    _readable_book,
    _uuid,
)
from .service_types import (
    AccountInfo,
    AccountKeyInfo,
    BookInfo,
    CostCenterInfo,
    account_info,
    book_info,
    cost_center_info,
)


class BookMethods:
    """Methods of ``LedgerService`` on books and their chart of accounts."""

    __slots__ = ()

    @service_method(read_only=True, since="0.1.0")
    def books(self, *, actor: Any) -> tuple[BookInfo, ...]:
        """Books the actor reads in the current organization, the default one first.

        Autorização: TablePermission read em skeleton_ledger.book e visibilidade dos registros.
        Erros: Forbidden sem a permissão de tabela; Unavailable com a app desativada.
        Efeitos: nenhum.
        """
        from skeleton.service_api import Forbidden

        from .policies import readable_books, writable_books

        try:
            rows = list(readable_books(actor))
            writable = set(writable_books(actor).values_list("pk", flat=True))
        except PermissionDenied:
            raise Forbidden() from None
        return tuple(book_info(book, writable=book.pk in writable) for book in rows)

    @service_method(read_only=False, since="0.1.0")
    def create_default_book(self, *, actor: Any, basis: str = "cash", currency: str = "BRL") -> BookInfo:
        """The organization's default book, created on the first call (one per organization).

        Autorização: TablePermission create em skeleton_ledger.book para criar; quem só lê recebe o
        livro existente se o ler.
        Erros: Forbidden sem a permissão de criar quando ainda não há livro padrão; NotFound se o livro
        padrão existe mas o ator não o lê; InvalidInput para regime ou moeda inválidos.
        Efeitos: cria o livro padrão (moeda e regime imutáveis) na transação do chamador.
        """
        from skeleton.service_api import Forbidden, InvalidInput, NotFound

        from .policies import can_manage, readable_books
        from .services import ensure_default_book

        if basis not in Book.Basis.values:
            raise InvalidInput({"basis": ["Use cash ou accrual."]})
        try:
            book = ensure_default_book(actor, basis=basis, currency=currency)
        except PermissionDenied:
            raise Forbidden() from None
        if not readable_books(actor).filter(pk=book.pk).exists():
            raise NotFound()
        return book_info(book, writable=can_manage(actor, book))

    # ----------------------------------------------------------- chart of accounts (#543)

    @service_method(read_only=True, since="0.1.0")
    def accounts(
        self, *, actor: Any, book_id: UUID | None = None, cursor: str | None = None, page_size: int = DEFAULT_PAGE_SIZE
    ) -> Page[AccountInfo]:
        """The chart of accounts of a book, by code.

        Autorização: leitura do livro.
        Erros: NotFound para livro inexistente, ilegível ou de outra organização; InvalidInput para
        cursor ou tamanho de página inválidos.
        Efeitos: nenhum.
        """
        book = _readable_book(actor, book_id)
        return paginate(
            Account.objects.filter(book=book).order_by("code", "sysid"),
            convert=account_info,
            page_size=page_size,
            cursor=cursor,
        )

    @service_method(read_only=False, since="0.1.0")
    def apply_chart(self, *, actor: Any, book_id: UUID | None = None, template: str = "services") -> int:
        """Create the accounts and the base key bindings of a chart template in a book; idempotent.

        Autorização: gestão do livro (update).
        Erros: NotFound; Forbidden se só lê; InvalidInput para modelo desconhecido.
        Efeitos: cria só o que falta (contas e vínculos) e devolve quantas linhas criou.
        """
        from skeleton.service_api import InvalidInput

        from .chart import TEMPLATES, apply_chart

        if template not in TEMPLATES:
            raise InvalidInput({"template": ["Modelo de plano de contas desconhecido."]})
        return apply_chart(_managed_book(actor, book_id), template)

    @service_method(read_only=False, since="0.1.0")
    def create_account(
        self,
        *,
        actor: Any,
        code: str,
        name: str,
        kind: str,
        book_id: UUID | None = None,
        parent_id: UUID | None = None,
        is_group: bool = False,
    ) -> AccountInfo:
        """Create an account; the parent is a group account of the same book and kind.

        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; InvalidInput para código repetido, tipo inválido ou pai de outro
        livro, de outro tipo ou que não é grupo.
        Efeitos: grava a conta (auditada) na transação do chamador.
        """
        from skeleton.service_api import as_uuid

        book = _managed_book(actor, book_id)
        account = Account(
            organization_id=book.organization_id,
            book=book,
            code=code,
            name=name,
            kind=kind,
            parent_id=as_uuid(parent_id, field="parent_id") if parent_id is not None else None,
            is_group=bool(is_group),
        )
        account.save()
        return account_info(account)

    @service_method(read_only=False, since="0.1.0")
    def update_account(
        self,
        *,
        actor: Any,
        account_id: UUID,
        expected_revision: int,
        name: str | None = None,
        is_active: bool | None = None,
    ) -> AccountInfo:
        """Rename or (de)activate an account, with CAS; code, kind, parent and group never change.

        Autorização: gestão do livro da conta.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); InvalidInput.
        Efeitos: grava a alteração.
        """
        from skeleton.service_api import Conflict

        account = _account(actor, account_id, manage=True)
        if type(expected_revision) is not int or account.revision != expected_revision:
            raise Conflict("stale_revision")
        changed: set[str] = set()
        if name is not None:
            account.name = name
            changed.add("name")
        if is_active is not None:
            account.is_active = bool(is_active)
            changed.add("is_active")
        account.save(update_fields=changed)
        return account_info(account)

    @service_method(read_only=False, since="0.1.0")
    def delete_account(self, *, actor: Any, account_id: UUID, expected_revision: int) -> None:
        """Soft delete an account without children, bindings or lines (live references), with CAS.

        Autorização: gestão do livro da conta.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); Conflict("live_references").
        Efeitos: exclusão lógica da conta.
        """
        from skeleton.service_api import Conflict

        account = _account(actor, account_id, manage=True)
        if type(expected_revision) is not int or account.revision != expected_revision:
            raise Conflict("stale_revision")
        account.delete()

    @service_method(read_only=True, since="0.1.0")
    def account_keys(self, *, actor: Any, book_id: UUID | None = None) -> tuple[AccountKeyInfo, ...]:
        """Registered account keys of active apps with the account the book binds each to.

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from .registry import all_keys

        book = _readable_book(actor, book_id)
        bound = dict(AccountBinding.objects.filter(book=book).values_list("key", "account_id"))
        return tuple(
            AccountKeyInfo(key.code, str(key.label), key.kind, bound.get(key.code))
            for key in all_keys()
            if _app_active(key.app_label)
        )

    @service_method(read_only=False, since="0.1.0")
    def bind_key(self, *, actor: Any, key: str, account_id: UUID, book_id: UUID | None = None) -> AccountKeyInfo:
        """Bind an account key to an analytic, active account of the book of the key's kind.

        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; InvalidInput para chave desconhecida ou de app desativada, conta
        de outro livro, conta-grupo, inativa ou de outro tipo.
        Efeitos: cria o vínculo ou troca a conta dele.
        """
        from skeleton.service_api import InvalidInput

        from .registry import get_key

        book = _managed_book(actor, book_id)
        try:
            declared = get_key(key)
        except KeyError:
            raise InvalidInput({"key": ["Chave de conta desconhecida."]}) from None
        if not _app_active(declared.app_label):
            raise InvalidInput({"key": ["A app da chave não está ativa."]})
        account = Account.objects.filter(pk=_uuid(account_id, "account_id"), book=book).first()
        if account is None or account.is_group or not account.is_active or account.kind != declared.kind:
            raise InvalidInput({"account_id": ["Use uma conta analítica, ativa, deste livro e do tipo da chave."]})
        binding = AccountBinding.objects.filter(book=book, key=key).first()
        if binding is None:
            AccountBinding(organization_id=book.organization_id, book=book, key=key, account=account).save()
        elif binding.account_id != account.pk:
            binding.account = account
            binding.save(update_fields={"account"})
        return AccountKeyInfo(declared.code, str(declared.label), declared.kind, account.pk)

    @service_method(read_only=True, since="0.1.0")
    def cost_centers(self, *, actor: Any, book_id: UUID | None = None) -> tuple[CostCenterInfo, ...]:
        """Cost centers of a book (at most 500).

        Autorização: leitura do livro.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        book = _readable_book(actor, book_id)
        return tuple(cost_center_info(row) for row in CostCenter.objects.filter(book=book)[:500])

    @service_method(read_only=False, since="0.1.0")
    def create_cost_center(self, *, actor: Any, code: str, name: str, book_id: UUID | None = None) -> CostCenterInfo:
        """Create a cost center in a book.

        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; InvalidInput para código repetido ou vazio.
        Efeitos: grava o centro de custo.
        """
        book = _managed_book(actor, book_id)
        center = CostCenter(organization_id=book.organization_id, book=book, code=code, name=name)
        center.save()
        return cost_center_info(center)

    @service_method(read_only=False, since="0.1.0")
    def set_lock(
        self, *, actor: Any, locked_until: date | None, expected_revision: int, book_id: UUID | None = None
    ) -> BookInfo:
        """Move the period lock of a book (entries on or before it are refused), with CAS.

        Autorização: gestão do livro.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); InvalidInput para data inválida.
        Efeitos: grava a trava (auditada); recuar a trava também.
        """
        from . import posting

        book = _managed_book(actor, book_id)
        return book_info(
            posting.set_lock(book=book, locked_until=locked_until, expected_revision=expected_revision), writable=True
        )
