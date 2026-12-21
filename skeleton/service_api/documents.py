"""DocumentService: issue printable PDF documents from records and read them, authorized by the target (#1187).

The rendering always runs in the job ``documents.render``: ``issue`` only validates and queues, and
returns the document as ``pending``. ``download_url`` gives the internal path of the view, which
authorizes again on every request; ``content`` gives the PDF itself, checked against the sealed size
and SHA-256 (#1356), for an app that works on the file (a digital signature); ``derive`` stores the
PDF the app made from it, an incremental update such as the signed one, on the same target and read
like it (#1394). The storage key never leaves the core.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser

from .base import ServiceAPI, service_method
from .dto import DEFAULT_PAGE_SIZE, Page, as_utc, as_uuid, paginate
from .errors import Conflict, Forbidden, InvalidInput, NotFound


@dataclass(frozen=True, slots=True)
class DocumentTemplateInfo:
    """A template a person may choose for a table: the organization's or a model shipped by an app."""

    code: str
    name: str
    source: str
    is_default: bool


@dataclass(frozen=True, slots=True)
class DocumentInfo:
    """Public metadata of an issued document; the storage key and the body never leave the core."""

    sysid: UUID
    table_key: str
    record_id: UUID
    template_code: str
    title: str
    number: str
    state: str
    error_code: str
    page_count: int
    size: int
    sha256: str
    sealed: bool
    revision: int
    created_at: datetime
    rendered_at: datetime | None
    # The document this one was derived from, and the label shown for it (#1394); None and "" otherwise.
    derived_from: UUID | None = None
    derivation_label: str = ""


def _spec(table_key: Any) -> Any:
    from django.http import Http404

    from skeleton.documents.services import document_spec

    if not isinstance(table_key, str):
        raise InvalidInput({"table_key": ("Informe a tabela.",)})
    try:
        return document_spec(table_key)
    except Http404:
        raise NotFound() from None


def _info(document: Any) -> DocumentInfo:
    return DocumentInfo(
        sysid=document.pk,
        table_key=document.target_table.model_label,
        record_id=document.target_sysid,
        template_code=document.template_code,
        title=document.title,
        number=document.number,
        state=document.state,
        error_code=document.error_code,
        page_count=document.page_count or 0,
        size=document.size or 0,
        sha256=document.sha256,
        sealed=document.sealed_at is not None,
        revision=document.revision,
        created_at=as_utc(document.created_at),
        rendered_at=as_utc(document.rendered_at) if document.rendered_at else None,
        derived_from=document.derived_from_id,
        derivation_label=document.derivation_label,
    )


def _document(actor: Any, document_id: Any) -> Any:
    from django.http import Http404

    from skeleton.documents.services import readable_document

    try:
        return readable_document(as_uuid(document_id, field="document_id"), user=actor)
    except Http404:
        raise NotFound() from None


class DocumentService(ServiceAPI):
    """Printable documents of records of tables that declare ``DocumentPolicy``."""

    @service_method(read_only=True, since="0.22.0")
    def list_templates(self, *, actor: AbstractBaseUser, table_key: str) -> tuple[DocumentTemplateInfo, ...]:
        """The templates offered for the table: the allowed active ones of the organization and the apps' models.

        Autorização: membro da organização do contexto; a tabela precisa declarar ``DocumentPolicy``.
        Erros: NotFound para tabela inexistente ou sem política; InvalidInput para ``table_key`` não textual.
        Efeitos: nenhum.
        """
        from skeleton.documents.services import offered_templates

        offered = offered_templates(_spec(table_key))
        return tuple(
            DocumentTemplateInfo(
                code=item.code,
                name=item.name,
                source="organization" if item.template is not None else "app",
                is_default=bool(item.template is not None and item.template.is_default),
            )
            for item in offered
        )

    @service_method(read_only=False, since="0.22.0")
    def issue(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        template: str,
        title: str,
        body_markdown: str | None = None,
        values: Mapping[str, Any] | None = None,
        number: str = "",
        idempotency_key: str | None = None,
    ) -> DocumentInfo:
        """Validate and queue a document for the record; the PDF is rendered by the job ``documents.render``.

        ``template`` is the code of a template of the organization or ``<app_id>.<slug>`` of an app's
        model (the organization's active copy of it wins). ``body_markdown`` omitted uses the template's
        body. ``values`` fill the fields the table's policy declares, over what its ``values`` gives.
        A repeated ``idempotency_key`` of the same actor returns the document it created.

        Autorização: leitura e a ``issue_action`` da política (``update`` por padrão) no registro alvo.
        Erros: NotFound para tabela sem política e alvo inexistente, de outra organização, excluído ou
        ilegível; Forbidden sem a ``issue_action``; InvalidInput para template desconhecido, inativo ou
        não permitido, título, número, corpo, marcador ou valor inválido; Conflict("idempotency_conflict")
        para uma chave já usada em outro registro.
        Efeitos: grava o documento ``pending`` e enfileira ``documents.render`` na transação do chamador.
        """
        from skeleton.documents import services

        _spec(table_key)
        try:
            document = services.issue(
                actor=actor,
                table_key=table_key,
                record_sysid=as_uuid(record_id, field="record_id"),
                template=template,
                title=title,
                body_markdown=body_markdown,
                values=values,
                number=number,
                idempotency_key=idempotency_key,
            )
        except services.IdempotencyConflict:
            raise Conflict("idempotency_conflict") from None
        return _info(document)

    @service_method(read_only=True, since="0.22.0")
    def get(self, *, actor: AbstractBaseUser, document_id: UUID) -> DocumentInfo:
        """One document, in any state.

        Autorização: leitura do registro alvo, conferida a cada chamada.
        Erros: NotFound para documento inexistente, de outra organização ou de alvo ilegível.
        Efeitos: nenhum.
        """
        return _info(_document(actor, document_id))

    @service_method(read_only=True, since="0.22.0")
    def list_for_record(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Page[DocumentInfo]:
        """A page of the record's documents, newest first.

        Autorização: leitura do registro alvo.
        Erros: NotFound para tabela sem política e alvo inexistente, de outra organização, excluído ou
        ilegível; InvalidInput para cursor ou tamanho de página inválidos.
        Efeitos: nenhum.
        """
        from django.http import Http404

        from skeleton.documents.services import documents_for

        spec = _spec(table_key)
        try:
            rows = documents_for(spec, as_uuid(record_id, field="record_id"), user=actor)
        except Http404:
            raise NotFound() from None
        return paginate(
            rows.select_related("target_table"),
            convert=_info,
            page_size=page_size,
            cursor=cursor,
            key=("-created_at", "sysid"),
        )

    @service_method(read_only=True, since="0.22.0")
    def download_url(self, *, actor: AbstractBaseUser, document_id: UUID) -> str:
        """The internal download path of an ``available`` document; the view authorizes again on every request.

        Autorização: leitura do registro alvo e documento ``available``.
        Erros: NotFound para documento inexistente, de outra organização, de alvo ilegível ou ainda não
        disponível (pendente, em geração ou com falha).
        Efeitos: nenhum.
        """
        from django.urls import reverse

        from skeleton.documents.models import Document

        document = _document(actor, document_id)
        if document.state != Document.State.AVAILABLE:
            raise NotFound()
        return reverse(
            "documents:download",
            kwargs={"organization_id": document.organization_id, "document_id": document.pk},
        )

    @service_method(read_only=True, since="0.35.0", allow_external=True)
    def external_documents(
        self, *, actor: AbstractBaseUser, table_key: str, record_id: UUID
    ) -> tuple[DocumentInfo, ...]:
        """The ``available`` documents of a record, for an external person in the portal (#1445).

        Newest first, at most 20: the ones ``external_download_url`` hands over. The app lists them in
        its portal page and builds each address from them.

        Autorização: só no portal; o ``external_reader`` da ``DocumentPolicy`` da tabela decide pelo
        registro alvo vivo, e a app da tabela precisa estar ativa.
        Erros: NotFound para tabela sem política ou sem leitor externo, registro inexistente, de outra
        organização, excluído ou recusado pelo leitor e app desligada; Forbidden fora do portal.
        Efeitos: nenhum.
        """
        from django.http import Http404

        from skeleton.documents.services import external_documents_for
        from skeleton.system.registry import get_spec
        from skeleton.tenancy.context import current_context

        if not current_context().external:
            raise Forbidden(code="external_only")
        if not isinstance(table_key, str):
            raise InvalidInput({"table_key": ("Informe a tabela.",)})
        try:
            spec = get_spec(table_key)
            rows = external_documents_for(spec, as_uuid(record_id, field="record_id"), user=actor)
        except (Http404, KeyError, LookupError, TypeError):
            raise NotFound() from None
        return tuple(_info(row) for row in rows.select_related("target_table")[:20])

    @service_method(read_only=True, since="0.35.0", allow_external=True)
    def external_download_url(self, *, actor: AbstractBaseUser, document_id: UUID) -> str:
        """The portal download path of an ``available`` document, for an external person (#1445).

        The view of the path authorizes again on every request, exactly like this method.

        Autorização: só no portal; o ``external_reader`` da ``DocumentPolicy`` da tabela decide pelo
        registro alvo vivo, a app da tabela precisa estar ativa e o documento ``available``.
        Erros: NotFound para documento inexistente, de outra organização, de tabela sem leitor externo,
        quando o leitor nega ou ainda não disponível (pendente, em geração ou com falha); Forbidden
        fora do portal.
        Efeitos: nenhum.
        """
        from django.http import Http404
        from django.urls import reverse

        from skeleton.documents.services import external_document
        from skeleton.tenancy.context import current_context

        if not current_context().external:
            raise Forbidden(code="external_only")
        try:
            document = external_document(as_uuid(document_id, field="document_id"), user=actor)
        except Http404:
            raise NotFound() from None
        return reverse(
            "documents:portal-download",
            kwargs={"organization_id": document.organization_id, "document_id": document.pk},
        )

    @service_method(read_only=True, since="0.30.0")
    def content(self, *, actor: AbstractBaseUser, document_id: UUID) -> bytes:
        """The bytes of an ``available`` document's PDF, exactly as sealed (#1356).

        Read from the private storage up to the sealed size (bounded by the render limit when it was
        issued) and checked against the sealed SHA-256: a file changed or gone from the storage is never
        handed over. The read touches the storage, which may be remote: call it from a job.

        Autorização: leitura do registro alvo e documento ``available``, como em ``download_url``.
        Erros: NotFound para documento inexistente, de outra organização, de alvo ilegível ou ainda não
        disponível (pendente, em geração ou com falha); Conflict("document_changed") quando o arquivo
        sumiu do armazenamento ou difere do tamanho ou do SHA-256 gravados.
        Efeitos: nenhum.
        """
        from skeleton.documents import services
        from skeleton.documents.models import Document

        document = _document(actor, document_id)
        if document.state != Document.State.AVAILABLE or not document.storage_key:
            raise NotFound()
        try:
            return services.sealed_content(document)
        except services.DocumentChanged:
            raise Conflict("document_changed") from None

    @service_method(read_only=False, since="0.31.0")
    def derive(
        self,
        *,
        actor: AbstractBaseUser,
        document_id: UUID,
        content: bytes,
        label: str,
        idempotency_key: str,
    ) -> DocumentInfo:
        """Store a PDF derived from an ``available`` document, such as the signed one, on the same target (#1394).

        ``content`` is an incremental update of the original: it starts with the original's sealed
        bytes, grows by at most 2 MiB and ends with ``%%EOF``. The core does not check what the update
        adds (the app that signs checks its signature). The new document is ``available`` and sealed,
        with the original's title, number, template and pages, ``derived_from`` and ``label`` (shown
        on its page and in the record's list, up to 80 characters). It is read, listed and downloaded
        like the original. The storage is written: call it from a job.

        Autorização: leitura do registro alvo e documento de origem ``available``, como em ``content``.
        Erros: NotFound para documento inexistente, de outra organização, de alvo ilegível ou ainda não
        disponível; InvalidInput para conteúdo que não é ``bytes``, não começa com o original, só o
        repete, cresce mais de 2 MiB ou não termina em ``%%EOF``, etiqueta vazia ou longa e chave
        inválida; Conflict("document_changed") quando o original sumiu ou mudou no armazenamento;
        Conflict("quota_exceeded") sem espaço na cota; Conflict("idempotency_conflict") para a chave já
        usada com outra origem ou outro conteúdo.
        Efeitos: grava o objeto e o documento selado, e conta o tamanho na cota de arquivos. A mesma
        chave com a mesma origem e o mesmo conteúdo devolve o mesmo documento.
        """
        from django.http import Http404

        from skeleton.documents import services

        try:
            document = services.derive(
                actor=actor,
                document_id=as_uuid(document_id, field="document_id"),
                content=content,
                label=label,
                idempotency_key=idempotency_key,
            )
        except Http404:
            raise NotFound() from None
        except services.IdempotencyConflict:
            raise Conflict("idempotency_conflict") from None
        except services.DocumentChanged:
            raise Conflict("document_changed") from None
        except services.QuotaExceeded:
            raise Conflict("quota_exceeded") from None
        return _info(document)
