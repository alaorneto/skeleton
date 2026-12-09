"""MailService: email from an app to one address (#1205), sent by a retried job.

The app gives the address, the subject, the text and, optionally, the HTML, with an idempotency
key of its own (the ``sysid`` of the record that motivates the message, for instance): a repeated
key with the same content returns the first receipt and sends nothing; with other content it is a
``Conflict``. The message is sent after the caller's transaction commits, by the
``integrations.app_mail`` job, with new attempts on failure. The address never goes to a log, an
event, the audit or the job payload, and it is blanked once the message is sent or given up.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import Conflict, ContextRequired, Forbidden, InvalidInput

MAX_SUBJECT = 200
MAX_TEXT = 100_000
MAX_HTML = 200_000


@dataclass(frozen=True, slots=True)
class MailReceipt:
    """The queued message: ``duplicate`` when the idempotency key was already used with this content."""

    sysid: UUID
    state: str
    duplicate: bool


def _control(value: str, *, allow_newlines: bool) -> bool:
    allowed = {"\n", "\r", "\t"} if allow_newlines else set()
    return any((ord(character) < 32 or ord(character) == 127) and character not in allowed for character in value)


class MailService(ServiceAPI):
    """Emails of the calling app in the current organization."""

    @service_method(read_only=False, since="0.22.0", allow_system=True)
    def send(
        self,
        *,
        actor: AbstractBaseUser | None,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        idempotency_key: str,
    ) -> MailReceipt:
        """Queue an email of the calling app to one address; sent by a retried job after the commit.

        Autorização: a app chamadora, ativa na organização; ``actor`` é quem motiva o envio (ou
        ``None`` em ``system_context``).
        Erros: ContextRequired sem organização; Forbidden ``caller_not_app`` fora de uma app;
        InvalidInput para endereço inválido, quebra de linha ou caractere de controle no endereço ou
        no assunto, texto vazio ou acima do limite, chave de idempotência vazia ou acima de 200
        caracteres; Conflict ``idempotency_mismatch`` para a mesma chave com outro conteúdo;
        Unavailable com a app desativada.
        Efeitos: grava a mensagem e enfileira o job na transação do chamador; o envio é externo,
        pelo menos uma vez. O endereço nunca vai para log, evento, auditoria ou payload do job.
        """
        from skeleton.integrations.app_mail.delivery import queue
        from skeleton.tenancy.context import current_context

        from .applications import calling_app_label
        from .outbound import _require_enabled

        if current_context().organization_id is None:
            raise ContextRequired()
        caller = calling_app_label()
        if caller is None:
            raise Forbidden(gettext("Só uma app registrada envia email por este serviço."), code="caller_not_app")
        _require_enabled(caller)
        errors: dict[str, list[str]] = {}
        address = to if isinstance(to, str) else ""
        if (
            not address
            or address != address.strip()
            or len(address) > 254
            or _control(address, allow_newlines=False)
            or "," in address
        ):
            errors["to"] = [gettext("Informe um único endereço de email válido.")]
        else:
            try:
                validate_email(address)
            except ValidationError:
                errors["to"] = [gettext("Informe um único endereço de email válido.")]
        if not isinstance(subject, str) or not subject.strip() or len(subject) > MAX_SUBJECT:
            errors["subject"] = [gettext("Informe um assunto de até 200 caracteres.")]
        elif _control(subject, allow_newlines=False):
            errors["subject"] = [gettext("O assunto não pode ter quebra de linha nem caractere de controle.")]
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            errors["text"] = [gettext("Informe o texto da mensagem (até 100 mil caracteres).")]
        if html is not None and (not isinstance(html, str) or len(html) > MAX_HTML):
            errors["html"] = [gettext("HTML inválido ou acima de 200 mil caracteres.")]
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
            errors["idempotency_key"] = [gettext("Informe uma chave de idempotência de até 200 caracteres.")]
        if errors:
            raise InvalidInput(errors)
        try:
            row, created = queue(
                app_label=caller,
                recipient=address,
                subject=subject.strip(),
                text=text,
                html=html or "",
                idempotency_key=idempotency_key,
            )
        except ValueError:
            raise Conflict("idempotency_mismatch") from None
        return MailReceipt(sysid=row.pk, state=row.state, duplicate=not created)
