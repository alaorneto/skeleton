"""AppSecretService: the secrets kept for the calling app, of the organization (#1202) or of the instance (#1208).

An app declares its secrets in ``runtime.secret_fields`` (name, label, help, scope). A secret of
``"scope": "organization"`` (the default) is written by the organization's app manager on the
app's configuration screen; one of ``"scope": "instance"`` by the platform operator on the app's
platform page, once for every organization (a provider's signing secret shared by all clinics).
Both are written in a field that never shows the value. The app reads one only in system context
(a job, an event consumer, the verifier of an inbound webhook) and only its own: ``get`` returns a
``SealedSecret`` whose ``reveal()`` gives the plaintext at the moment of use. Never put the
plaintext in a log, event, error message, URL or file name.

A credential of a record, not of the app (the token of each connected account, the key of each
uploaded certificate), lives in a column of the app's own model: ``AppSecretField`` (#1341)
encrypts it with ``APP_SECRET_ENCRYPTION_KEYS``, reads back a ``SealedSecret`` and is covered by
``rotate_encryption_keys`` and the checks ``skeleton.E026``/``E027`` like the core's columns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from skeleton.common.crypto import EncryptedTextField
from skeleton.common.crypto import SealedSecret as _StoredSecret

from .base import ServiceAPI, service_method
from .errors import ContextRequired, Forbidden, InvalidInput

_REDACTED = "SealedSecret(****)"
APP_SECRET_KEYS = "APP_SECRET_ENCRYPTION_KEYS"  # noqa: S105 - the name of a keyring setting


@dataclass(frozen=True, slots=True, repr=False)
class SealedSecret:
    """A secret as stored, encrypted; ``reveal()`` decrypts it, ``repr`` and ``str`` never show it."""

    token: str = field(repr=False)
    keyring: str

    def reveal(self) -> str:
        return _StoredSecret(self.token, keyring=self.keyring).reveal()

    def __repr__(self) -> str:
        return _REDACTED

    __str__ = __repr__


def _stored(value: Any) -> Any:
    """The core's form of a public SealedSecret; anything else unchanged."""
    return _StoredSecret(value.token, keyring=value.keyring) if isinstance(value, SealedSecret) else value


def _public(value: Any) -> Any:
    """The public SealedSecret of a stored one; the empty text and None unchanged."""
    return SealedSecret(token=value.token, keyring=value.keyring) if isinstance(value, _StoredSecret) else value


class AppSecretField(EncryptedTextField):  # type: ignore[type-arg]  # A TextField: text in, sealed out.
    """A column of an app's own model holding a credential, encrypted with ``APP_SECRET_ENCRYPTION_KEYS`` (#1341).

    Assign the plaintext in the app's service; reading gives a ``SealedSecret`` (``reveal()`` at the
    moment of use) and the empty text stays empty. The keyring is always the apps' one: an app never
    chooses a keyring of the core. Declare the column in ``TableSpec.sensitive_fields`` (check
    ``skeleton.E026``) and never in ``read_fields``, a DTO, a form's initial value or an export;
    ``rotate_encryption_keys --keyring APP_SECRET_ENCRYPTION_KEYS`` re-encrypts it with the others.
    """

    description = "Encrypted app secret"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if "keyring" in kwargs and kwargs["keyring"] != APP_SECRET_KEYS:
            raise TypeError("AppSecretField always uses APP_SECRET_ENCRYPTION_KEYS; an app never chooses a keyring.")
        kwargs["keyring"] = APP_SECRET_KEYS
        super().__init__(*args, **kwargs)

    def deconstruct(self) -> tuple[Any, ...]:
        name, _path, args, kwargs = super().deconstruct()
        kwargs.pop("keyring", None)
        return name, "skeleton.service_api.app_secrets.AppSecretField", args, kwargs

    # The overrides below give the app the public SealedSecret instead of the core's own form.
    def from_db_value(  # type: ignore[override]
        self, value: str | None, expression: Any, connection: Any
    ) -> SealedSecret | str | None:
        return _public(super().from_db_value(value, expression, connection))

    def to_python(self, value: Any) -> SealedSecret | str | None:  # type: ignore[override]
        return _public(super().to_python(_stored(value)))

    def get_prep_value(self, value: Any) -> str | None:
        return super().get_prep_value(_stored(value))

    def value_to_string(self, obj: Any) -> str:
        # Serialization (dumpdata) carries the ciphertext, never the plaintext.
        value = self.value_from_object(obj)
        return value.token if isinstance(value, SealedSecret | _StoredSecret) else super().value_to_string(obj)

    def rotate(self, value: Any) -> SealedSecret | str:  # type: ignore[override]
        return _public(super().rotate(_stored(value)))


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
