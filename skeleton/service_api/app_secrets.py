"""AppSecretService: the secrets the organization keeps for the calling app (#1202).

An app declares its secrets in ``runtime.secret_fields`` (name, label, help); the organization's
app manager writes them on the app's configuration screen, in a field that never shows the value.
The app reads one only in system context (a job, an event consumer, the verifier of an inbound
webhook) and only its own: ``get`` returns a ``SealedSecret`` whose ``reveal()`` gives the plaintext
at the moment of use. Never put the plaintext in a log, event, error message, URL or file name.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import ContextRequired, Forbidden, InvalidInput

_REDACTED = "SealedSecret(****)"


@dataclass(frozen=True, slots=True, repr=False)
class SealedSecret:
    """A secret as stored, encrypted; ``reveal()`` decrypts it, ``repr`` and ``str`` never show it."""

    token: str = field(repr=False)
    keyring: str

    def reveal(self) -> str:
        from skeleton.common.crypto import SealedSecret as StoredSecret

        return StoredSecret(self.token, keyring=self.keyring).reveal()

    def __repr__(self) -> str:
        return _REDACTED

    __str__ = __repr__


class AppSecretService(ServiceAPI):
    """The calling app's own secrets in the current organization."""

    @service_method(read_only=True, since="0.22.0", allow_system=True)
    def get(self, *, actor: AbstractBaseUser | None, name: str) -> SealedSecret | None:
        """The secret ``name`` of the calling app in the current organization, or None when not set.

        Autorização: só a app que declarou o segredo em ``runtime.secret_fields``, ativa na
        organização, e só em ``system_context`` (job, consumidor de evento, verificador de webhook
        recebido); ``actor=None``. Uma requisição comum nunca lê segredo.
        Erros: ContextRequired fora de ``system_context`` com organização; Forbidden
        ``caller_not_app`` fora de uma app; InvalidInput para nome não declarado pela app chamadora;
        Unavailable com a app desativada.
        Efeitos: nenhum; o texto só aparece em ``reveal()``.
        """
        from skeleton.system.app_registry import get_app
        from skeleton.system.app_secrets import read_secret
        from skeleton.tenancy.context import current_context

        from .applications import calling_app_label
        from .outbound import _require_enabled

        context = current_context()
        if not context.system or context.organization_id is None:
            raise ContextRequired(gettext("Segredos de app são lidos em system_context de uma organização."))
        caller = calling_app_label()
        if caller is None:
            raise Forbidden(gettext("Só uma app registrada lê os próprios segredos."), code="caller_not_app")
        try:
            declared = {item.name for item in get_app(caller).secret_fields}
        except KeyError:
            raise Forbidden(gettext("Só uma app registrada lê os próprios segredos."), code="caller_not_app") from None
        if not isinstance(name, str) or name not in declared:
            raise InvalidInput({"name": [gettext("Segredo não declarado em runtime.secret_fields.")]})
        _require_enabled(caller)
        stored = read_secret(caller, name)
        if stored is None:
            return None
        return SealedSecret(token=stored.token, keyring=stored.keyring)
