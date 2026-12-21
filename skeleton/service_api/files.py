"""FileService: attach, list, download and remove files of records, authorized by the target (#109)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, BinaryIO
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .dto import DEFAULT_PAGE_SIZE, Page, as_utc, as_uuid, paginate
from .errors import Conflict, Forbidden, InvalidInput, NotFound


@dataclass(frozen=True, slots=True)
class AttachmentInfo:
    """Public metadata; the storage key never leaves the core."""

    sysid: UUID
    table_key: str
    record_id: UUID
    filename: str
    content_type: str
    size: int
    sha256: str
    state: str
    revision: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class InlineImageUpload:
    """What an editor needs to send images for one formatted text field (#1373).

    ``record_id`` names the record being edited; for a new record it is ``None`` and ``draft`` is
    the signed draft, whose ``draft_record_id`` the app gives to the record it creates. Pass it to
    ``MarkdownTextarea(features=..., images=...)``.
    """

    url: str
    organization_id: UUID
    table_key: str
    field: str
    record_id: UUID | None
    draft: str | None
    draft_record_id: UUID | None
    types: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class InlineImageInfo:
    """An image of formatted text: the address the Markdown cites, never the storage key."""

    sysid: UUID
    url: str
    width: int
    height: int
    state: str
    provisional: bool


def _spec(table_key: str) -> Any:
    from django.http import Http404

    from skeleton.files.services import attachment_spec

    try:
        return attachment_spec(table_key)
    except Http404:
        raise NotFound() from None


def _require_owning_app(spec: Any) -> None:
    """Without an actor (#1463): a system context of an organization, and the app that owns the table."""
    from skeleton.tenancy.context import current_context

    from .applications import calling_app_label
    from .errors import ContextRequired

    if current_context().organization_id is None:
        raise ContextRequired(gettext("O anexo sem pessoa é feito em system_context de uma organização."))
    if calling_app_label() != spec.model._meta.app_label:
        raise Forbidden(gettext("Só a app dona da tabela anexa sem pessoa."), code="caller_not_owner")


def _info(attachment: Any) -> AttachmentInfo:
    return AttachmentInfo(
        sysid=attachment.pk,
        table_key=attachment.target_table.model_label,
        record_id=attachment.target_sysid,
        filename=attachment.filename,
        content_type=attachment.content_type,
        size=attachment.size,
        sha256=attachment.sha256,
        state=attachment.state,
        revision=attachment.revision,
        created_at=as_utc(attachment.created_at),
    )


# The largest file ``FileService.content`` hands to a job (#1469), as a job's outbound body.
CONTENT_MAX_BYTES = 16 * 1024 * 1024


def _attachment(attachment_id: UUID) -> Any:
    """The attachment and its spec; anything not found in the current tenant is NotFound."""
    from skeleton.files.models import Attachment

    attachment = (
        Attachment.objects.select_related("target_table")
        .filter(pk=as_uuid(attachment_id, field="attachment_id"), purpose=Attachment.Purpose.ATTACHMENT)
        .first()
    )
    if attachment is None or not attachment.target_table.model_label:
        raise NotFound()
    return attachment, _spec(attachment.target_table.model_label)


class FileService(ServiceAPI):
    """No direct storage access for apps: bytes go in and out only through these methods and views."""

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def attach(
        self,
        *,
        actor: AbstractBaseUser | None,
        table_key: str,
        record_id: UUID,
        filename: str,
        stream: BinaryIO,
        content_type: str | None = None,
    ) -> AttachmentInfo:
        """Attach a file to a record; the type is proven by the content, ``content_type`` is advisory.

        Desde 0.40.0 (#1463), um job ou consumidor de uma app anexa sem pessoa: em ``system_context``
        de uma organização, ``actor=None`` anexa a um registro de uma tabela da própria app chamadora
        (o arquivo que ela baixou de um host do manifesto, por exemplo), com as mesmas regras de
        tipo, tamanho, cota, selo e antivírus.
        Autorização: update no registro alvo (leitura sem update: Forbidden); sem ator, a app
        chamadora dona da tabela, na organização do contexto.
        Erros: NotFound para tabela sem opt-in e alvo inexistente, de outra organização ou ilegível;
        Forbidden sem update, ``caller_not_owner`` sem ator para tabela de outra app (ou fora de uma
        app) e ``actor_mismatch`` sem ator fora de ``system_context``; ContextRequired sem ator e sem
        organização no contexto; InvalidInput para tipo não permitido, nome inválido ou arquivo acima
        do limite; Conflict("quota_exceeded") acima da cota da organização.
        Efeitos: grava os bytes no armazenamento privado e o metadado na transação do chamador.
        """
        from skeleton.files import services

        spec = _spec(table_key)
        if actor is None:
            _require_owning_app(spec)
        try:
            attachment = services.upload(
                spec, as_uuid(record_id, field="record_id"), user=actor, stream=stream, filename=filename
            )
        except services.QuotaExceeded:
            raise Conflict("quota_exceeded") from None
        except services.StorageChanged:
            raise Conflict("storage_changed") from None
        except services.UploadTooLarge:
            raise InvalidInput({"file": [gettext("O arquivo excede o limite permitido.")]}) from None
        except services.UnsupportedFileType:
            raise InvalidInput({"file": [gettext("Tipo de arquivo não permitido.")]}) from None
        return _info(attachment)

    @service_method(read_only=True, since="0.1.0")
    def list(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Page[AttachmentInfo]:
        """A page of the record's live attachments, oldest first.

        Autorização: leitura do registro alvo.
        Erros: NotFound para tabela sem opt-in e alvo inexistente, de outra organização, excluído
        ou ilegível; InvalidInput para cursor ou tamanho de página inválidos.
        Efeitos: nenhum.
        """
        from skeleton.files import services

        rows = services.attachments_for(_spec(table_key), as_uuid(record_id, field="record_id"), user=actor)
        return paginate(
            rows.select_related("target_table"),
            convert=_info,
            page_size=page_size,
            cursor=cursor,
            key=("created_at", "sysid"),
        )

    @service_method(read_only=True, since="0.40.0", allow_system=True)
    def content(self, *, actor: AbstractBaseUser | None, attachment_id: UUID) -> bytes:
        """The bytes of an available attachment, checked by size and SHA-256 (#1469).

        For an app that sends its own file to a provider in a job (the recording a job transcribes):
        with ``actor=None`` in ``system_context`` of an organization, only a record of a table of the
        calling app; with a person, the reading of the record, as the download. Up to
        ``CONTENT_MAX_BYTES`` (16 MiB); a larger file is read by its download, never here.
        Autorização: leitura do registro alvo; sem ator, a app chamadora dona da tabela.
        Erros: NotFound para anexo inexistente, de outra organização, ilegível, pendente, em
        quarentena ou cujos bytes não conferem; Forbidden ``caller_not_owner`` sem ator e de outra
        app; ContextRequired sem ator e sem organização; InvalidInput acima de 16 MiB.
        Efeitos: nenhum; o conteúdo nunca vai para log.
        """
        import hashlib

        from skeleton.files import services, storage
        from skeleton.files.models import Attachment

        attachment, spec = _attachment(attachment_id)
        if actor is None:
            _require_owning_app(spec)
            record = spec.model.objects.filter(pk=attachment.target_sysid).first()
            if record is None or getattr(record, "deleted_at", None) is not None:
                raise NotFound()
        else:
            services.readable_target(spec, attachment.target_sysid, user=actor)
        if attachment.state != Attachment.State.AVAILABLE:
            raise NotFound()
        if attachment.size > CONTENT_MAX_BYTES:
            raise InvalidInput({"attachment_id": [gettext("O anexo passa de 16 MiB.")]})
        try:
            with storage.open_object(attachment.storage_key) as stream:
                data = stream.read(attachment.size + 1)
        except (OSError, storage.StorageError):
            raise NotFound() from None
        if len(data) != attachment.size or hashlib.sha256(data).hexdigest() != attachment.sha256:
            raise NotFound()
        return data

    @service_method(read_only=True, since="0.1.0")
    def download_url(self, *, actor: AbstractBaseUser, attachment_id: UUID) -> str:
        """Return the internal download URL; the view re-authorizes on every request.

        Autorização: leitura do registro alvo e anexo no estado ``available``.
        Erros: NotFound para anexo inexistente, de outra organização, ilegível, pendente ou em
        quarentena.
        Efeitos: nenhum.
        """
        from django.urls import reverse

        from skeleton.files import services
        from skeleton.files.models import Attachment

        attachment, spec = _attachment(attachment_id)
        services.readable_target(spec, attachment.target_sysid, user=actor)
        if attachment.state != Attachment.State.AVAILABLE:
            raise NotFound()
        return reverse(
            "files:download",
            kwargs={
                "organization_id": attachment.organization_id,
                "table_key": spec.model._meta.label_lower,
                "sysid": attachment.target_sysid,
                "attachment_id": attachment.pk,
            },
        )

    @service_method(read_only=True, since="0.1.0", allow_external=True)
    def external_download_url(self, *, actor: AbstractBaseUser, attachment_id: UUID) -> str:
        """The portal download URL of an attachment, for an external person (#534); the view re-checks it.

        Autorização: só no portal; o ``external_reader`` do ``AttachmentPolicy`` da tabela decide pelo
        registro alvo vivo, e o anexo precisa estar ``available``.
        Erros: NotFound para anexo inexistente, de outra organização, de tabela sem leitor externo, ou
        quando o leitor nega; Forbidden fora do portal.
        Efeitos: nenhum.
        """
        from django.http import Http404
        from django.urls import reverse

        from skeleton.files import services
        from skeleton.tenancy.context import current_context

        if not current_context().external:
            raise Forbidden(code="external_only")
        try:
            attachment = services.external_attachment(as_uuid(attachment_id, field="attachment_id"), user=actor)
        except Http404:
            raise NotFound() from None
        return reverse(
            "files:portal-download",
            kwargs={"organization_id": attachment.organization_id, "attachment_id": attachment.pk},
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def remove(self, *, actor: AbstractBaseUser | None, attachment_id: UUID, expected_revision: int | None) -> None:
        """Remove (soft delete) an attachment with CAS.

        Desde 0.40.0 (#1463), ``actor=None`` em ``system_context`` de uma organização remove o anexo
        de um registro de tabela da própria app chamadora (a retenção de um job, por exemplo), com o
        mesmo selo. Sem ator, ``expected_revision=None`` remove a revisão atual (#1465): o job não
        tem como ler a revisão, que a varredura do antivírus muda.
        Autorização: update no registro alvo; sem ator, a app chamadora dona da tabela.
        Erros: NotFound (inexistente, de outra organização, ilegível); Forbidden sem update ou
        ``caller_not_owner`` sem ator; ContextRequired sem ator e sem organização;
        InvalidInput sem revisão inteira (com ator, ``None`` também); Conflict("stale_revision")
        para revisão desatualizada.
        Efeitos: exclusão lógica auditada; os bytes ficam até o expurgo dos anexos excluídos.
        """
        from skeleton.files import services

        if type(expected_revision) is not int and not (actor is None and expected_revision is None):
            raise InvalidInput({"expected_revision": [gettext("Use a revisão inteira do anexo.")]})
        attachment, spec = _attachment(attachment_id)
        if actor is None:
            _require_owning_app(spec)
        services.remove(spec, attachment.target_sysid, attachment.pk, user=actor, revision=expected_revision)

    @service_method(read_only=True, since="0.33.0")
    def inline_image_upload(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        field: str,
        record_id: UUID | None = None,
        draft: str | None = None,
    ) -> InlineImageUpload:
        """The upload context of a formatted text field with images, for a form of the app.

        Autorização: ``update`` no registro (``record_id``) ou, sem registro, ``create`` na tabela;
        o campo precisa estar em ``AttachmentPolicy.image_fields``.
        Erros: NotFound para tabela ou campo sem imagens e registro inexistente, de outra
        organização ou ilegível; Forbidden sem ``update`` ou ``create``; InvalidInput para
        ``draft`` vencido ou de outra pessoa, tabela ou organização.
        Efeitos: nenhum; sem registro, assina um rascunho que reserva o ``sysid`` do registro novo
        (ou confere o ``draft`` que o formulário devolveu, para o envio do mesmo formulário).
        """
        from skeleton.access.policies import authorized_queryset, require_record_action
        from skeleton.files import inline_images, services

        spec = _image_spec(table_key, field)
        record = None
        user: Any = actor  # The policies take the project's User; the actor is that same person.
        if record_id is not None:
            record = services.readable_target(spec, as_uuid(record_id, field="record_id"), user=actor)
            require_record_action(record, user=user, action="update")
        else:
            authorized_queryset(spec.model, user=user, action="create")
        if draft is not None and record is None:
            inline_images.draft_sysid(draft, spec, user=actor)  # Vencido ou alheio: InvalidInput.
        context = inline_images.upload_context(spec, field, user=actor, record=record, draft=draft)
        if context is None:
            raise Forbidden()
        draft_record = inline_images.draft_sysid(context.draft, spec, user=actor) if context.draft is not None else None
        return InlineImageUpload(
            url=context.url,
            organization_id=context.organization_id,
            table_key=context.table_key,
            field=context.field,
            record_id=context.record_id,
            draft=context.draft,
            draft_record_id=draft_record,
            types=context.types,
        )

    @service_method(read_only=False, since="0.33.0")
    def upload_inline_image(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        field: str,
        filename: str,
        stream: BinaryIO,
        record_id: UUID | None = None,
        draft: str | None = None,
    ) -> InlineImageInfo:
        """Store one image for a formatted text field of a record, or of the draft of a new one.

        Idempotente pelo conteúdo: a mesma imagem enviada de novo pela mesma pessoa para o mesmo
        registro devolve a já guardada, sem segunda cópia nem cota.
        Autorização: ``update`` no registro, ou ``create`` na tabela com o rascunho da própria pessoa.
        Erros: NotFound para tabela ou campo sem imagens e registro inexistente ou ilegível;
        Forbidden sem ``update``/``create``; InvalidInput para tipo fora da política, SVG, imagem
        truncada, pixels ou bytes acima do limite e rascunho vencido ou alheio;
        Conflict("quota_exceeded"), Conflict("storage_changed") e Conflict("record_sealed").
        Efeitos: grava os bytes sem metadados no armazenamento da organização e a linha na transação
        do chamador; a imagem de rascunho é provisória até ``bind_inline_images`` ou o salvamento.
        """
        from skeleton.common.exceptions import RecordSealed
        from skeleton.files import inline_images, services

        spec = _image_spec(table_key, field)
        if record_id is None and not draft:
            raise InvalidInput({"record_id": [gettext("Informe o registro ou o rascunho da imagem.")]})
        try:
            image = inline_images.upload_image(
                spec,
                field,
                user=actor,
                stream=stream,
                filename=filename,
                record_id=as_uuid(record_id, field="record_id") if record_id is not None else None,
                draft=draft,
            )
        except services.QuotaExceeded:
            raise Conflict("quota_exceeded") from None
        except services.StorageChanged:
            raise Conflict("storage_changed") from None
        except RecordSealed:
            raise Conflict("record_sealed") from None
        except services.UploadTooLarge:
            raise InvalidInput({"file": [gettext("A imagem excede o limite permitido.")]}) from None
        except services.UnsupportedFileType:
            raise InvalidInput({"file": [gettext("Tipo de imagem não permitido.")]}) from None
        return InlineImageInfo(
            sysid=image.pk,
            url=inline_images.image_url(image),
            width=image.width,
            height=image.height,
            state=image.state,
            provisional=image.provisional_until is not None,
        )

    @service_method(read_only=False, since="0.33.0")
    def bind_inline_images(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        texts: Mapping[str, str],
        expected_revision: int,
    ) -> None:
        """Check the images cited by ``texts`` (field → Markdown) and make the record own them.

        For an app that writes the record through its own service: call it in the same
        transaction, after saving, with the revision just written. The record gateway already does
        this on every create and update.
        Autorização: ``update`` no registro; os campos precisam estar em ``image_fields``.
        Erros: NotFound para tabela sem imagens e registro inexistente, de outra organização ou
        ilegível; Forbidden sem ``update``; Conflict("stale_revision") para revisão divergente;
        InvalidInput para campo sem imagens ou citação de imagem de outro registro, de outra
        pessoa ou de outra organização.
        Efeitos: as imagens provisórias da pessoa citadas pelo texto deixam de ser provisórias.
        """
        from skeleton.files import inline_images, services

        if type(expected_revision) is not int:
            raise InvalidInput({"expected_revision": [gettext("Use a revisão inteira do registro.")]})
        if not isinstance(texts, Mapping) or not texts:
            raise InvalidInput({"texts": [gettext("Informe os campos de texto.")]})
        spec = _spec(table_key)
        for name, text in texts.items():
            if not inline_images.accepts_images(spec, name) or not isinstance(text, str):
                raise InvalidInput({str(name): [gettext("Este campo não aceita imagens.")]})
        record = services.writable_target(spec, as_uuid(record_id, field="record_id"), user=actor)
        locked = type(record).objects.select_for_update().get(pk=record.pk)
        if locked.revision != expected_revision:
            raise Conflict("stale_revision")
        inline_images.bind_images(spec, locked, dict(texts), user=actor)


def _image_spec(table_key: str, field: str) -> Any:
    from django.http import Http404

    from skeleton.files.inline_images import image_spec

    try:
        return image_spec(table_key, field)
    except Http404:
        raise NotFound() from None
