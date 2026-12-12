"""AppSecretService: the secrets kept for the calling app, of the organization (#1202) or of the instance (#1208).

An app declares its secrets in ``runtime.secret_fields`` (name, label, help, scope). A secret of
``"scope": "organization"`` (the default) is written by the organization's app manager on the
app's configuration screen; one of ``"scope": "instance"`` by the platform operator on the app's
platform page, once for every organization (a provider's signing secret shared by all clinics).
Both are written in a field that never shows the value. The app reads one only in system context
(a job, an event consumer, the verifier of an inbound webhook) and only its own: ``get`` returns a
``SealedSecret`` whose ``reveal()`` gives the plaintext at the moment of use. Never put the
plaintext in a log, event, error message, URL or file name.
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
    """The calling app's own secrets: of the current organization or of the instance."""

    @service_method(read_only=True, since="0.22.0", allow_system=True)
    def get(self, *, actor: AbstractBaseUser | None, name: str) -> SealedSecret | None:
        """The secret ``name`` of the calling app, or None when not set.

        A secret of ``"scope": "organization"`` is read in the current organization; one of
        ``"scope": "instance"`` (desde 0.23.0) is the single value the platform wrote for the whole
        instance, the same in every organization.
        Autorização: só a app que declarou o segredo em ``runtime.secret_fields``, ativa na
        organização, e só em ``system_context`` de uma organização (job, consumidor de evento,
        verificador de webhook recebido); ``actor=None``. Isso vale também para o segredo da
        instância: ele é o mesmo em todas, mas só é lido onde a app está ativa. Uma requisição
        comum nunca lê segredo.
        Erros: ContextRequired fora de ``system_context`` com organização; Forbidden
        ``caller_not_app`` fora de uma app; InvalidInput para nome não declarado pela app
        chamadora; Unavailable com a app desativada.
        Efeitos: nenhum; o texto só aparece em ``reveal()``.
        """
        from skeleton.system.app_registry import get_app
        from skeleton.system.app_secrets import INSTANCE, read_instance_secret, read_secret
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
            declared = {item.name: item.scope for item in get_app(caller).secret_fields}
        except KeyError:
            raise Forbidden(gettext("Só uma app registrada lê os próprios segredos."), code="caller_not_app") from None
        if not isinstance(name, str) or name not in declared:
            raise InvalidInput({"name": [gettext("Segredo não declarado em runtime.secret_fields.")]})
        _require_enabled(caller)
        if declared[name] == INSTANCE:
            stored = read_instance_secret(caller, name)  # One value for every organization (#1208).
        else:
            stored = read_secret(caller, name)
        if stored is None:
            return None
        return SealedSecret(token=stored.token, keyring=stored.keyring)
