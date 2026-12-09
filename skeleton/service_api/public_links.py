"""Public links of apps (#1204): a page of one record for someone without an account.

The app declares each scope in ``runtime.public_links`` and registers its handler in ``ready()``::

    register_public_link("notes.confirm", confirm_note)

``PublicLinkService().issue`` returns the link once (``IssuedLink.url``, on the organization's own
host when its site is enabled); only the SHA-256 of the token is stored. ``/l/<org>/<token>/``
answers a link that is unknown, expired, used, revoked or of another organization with the same
neutral page. The handler gets a ``PublicLinkVisit`` (organization, scope, record, method, form
data), never the request, a session or a member, and runs in ``system_context`` of the
organization; it returns an ``HttpResponse`` or a ``PublicLinkPage``. A GET never spends a use; a
POST whose answer is not an error spends one, under a row lock.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils import timezone
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import ContextRequired, Forbidden, InvalidInput, NotFound


@dataclass(frozen=True)
class PublicLinkVisit:
    """What a public link handler sees: never the request, a session or a member."""

    organization_id: UUID
    link_id: UUID
    scope: str
    table_key: str
    record_id: UUID
    method: str
    form: dict[str, str] = field(default_factory=dict)
    uses_left: int = 0
    expires_at: datetime | None = None


@dataclass(frozen=True)
class PublicLinkPage:
    """A template the core renders for the handler, with the visitor's request (CSRF) but no member."""

    template: str
    context: Mapping[str, Any] = field(default_factory=dict)
    status: int = 200


def register_public_link(scope: str, handler: Callable[..., Any]) -> None:
    """Bind ``"<app_label>.<scope>"`` (declared in ``runtime.public_links``) to its handler.

    ``handler(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage``. Call it in the app's
    ``AppConfig.ready()``; ``skeleton.E068`` checks the pairing.
    """
    from skeleton.integrations.public_links.services import register

    register(scope, handler)


@dataclass(frozen=True, slots=True)
class IssuedLink:
    """A link as issued: ``token`` and ``url`` exist only in this answer."""

    sysid: UUID
    scope: str
    path: str
    url: str
    expires_at: datetime
    max_uses: int
    token: str = field(repr=False)


def _caller_with_scope(scope: Any) -> str:
    from skeleton.integrations.public_links.services import get_registration
    from skeleton.system.app_registry import get_app

    from .applications import calling_app_label
    from .outbound import _require_enabled

    caller = calling_app_label()
    if caller is None:
        raise Forbidden(gettext("Só uma app registrada emite links públicos."), code="caller_not_app")
    if (
        not isinstance(scope, str)
        or scope not in get_app(caller).public_links
        or get_registration(caller, scope) is None
    ):
        raise InvalidInput({"scope": [gettext("Escopo não declarado em runtime.public_links ou sem handler.")]})
    _require_enabled(caller)
    return caller


class PublicLinkService(ServiceAPI):
    """Issue and revoke the calling app's public links in the current organization."""

    @service_method(read_only=False, since="0.22.0", allow_system=True)
    def issue(
        self,
        *,
        actor: AbstractBaseUser | None,
        scope: str,
        table_key: str,
        record_id: UUID,
        expires_at: datetime,
        max_uses: int = 1,
    ) -> IssuedLink:
        """Issue a link to one record of the calling app for ``scope``; the token is returned only here.

        Autorização: a app chamadora, ativa, que declarou o escopo e registrou o handler, numa
        tabela dela; com ``actor``, a pessoa precisa ler o registro (``AccessService.can``); em
        ``system_context``, ``actor=None`` e o registro precisa existir na organização.
        Erros: ContextRequired sem organização; Forbidden ``caller_not_app`` fora de uma app ou
        ``foreign_table`` para tabela de outra app; InvalidInput para escopo, validade (futura, até
        90 dias) ou ``max_uses`` (1 a 100) inválidos; NotFound para registro inexistente, ilegível
        ou de outra organização; Unavailable com a app desativada.
        Efeitos: grava o link (só o digest do token, auditado) na transação do chamador.
        """
        from skeleton.integrations.public_links import services
        from skeleton.system.registry import get_spec
        from skeleton.tenancy.context import current_context
        from skeleton.tenancy.site import shareable_url

        from .access import AccessService
        from .dto import as_uuid

        context = current_context()
        if context.organization_id is None:
            raise ContextRequired()
        caller = _caller_with_scope(scope)
        identifier = as_uuid(record_id, field="record_id")
        try:
            spec = get_spec(table_key)
        except (KeyError, TypeError):
            raise NotFound() from None
        if spec.model._meta.app_label != caller:
            raise Forbidden(gettext("Links públicos abrem só registros da própria app."), code="foreign_table")
        now = timezone.now()
        if (
            not isinstance(expires_at, datetime)
            or timezone.is_naive(expires_at)
            or not now < expires_at <= now + timedelta(days=services.MAX_DAYS)
        ):
            raise InvalidInput({"expires_at": [gettext("Use uma validade futura de até 90 dias.")]})
        if type(max_uses) is not int or not 1 <= max_uses <= services.MAX_USES:
            raise InvalidInput({"max_uses": [gettext("Use de 1 a 100 usos.")]})
        if actor is not None:
            if not AccessService().can(actor=actor, action="read", table_key=table_key, record_id=identifier):
                raise NotFound()
        elif not spec.model.objects.filter(pk=identifier).exists():
            raise NotFound()
        link, token = services.issue(
            app_label=caller,
            scope=scope,
            table_key=table_key,
            record_id=identifier,
            expires_at=expires_at,
            max_uses=max_uses,
        )
        path = f"/l/{link.organization_id}/{token}/"
        return IssuedLink(
            sysid=link.pk,
            scope=scope,
            path=path,
            url=shareable_url(None, link.organization_id, path) or "",
            expires_at=link.expires_at,
            max_uses=link.max_uses,
            token=token,
        )

    @service_method(read_only=False, since="0.22.0", allow_system=True)
    def revoke(self, *, actor: AbstractBaseUser | None, link_id: UUID) -> bool:
        """Revoke a link of the calling app; False when it was already revoked.

        Autorização: só a app que emitiu o link, na organização dele; ``actor`` é quem pede (ou
        ``None`` em ``system_context``).
        Erros: Forbidden ``caller_not_app`` fora de uma app; InvalidInput para identificador
        inválido; NotFound para link inexistente, de outra organização ou de outra app.
        Efeitos: marca o link como revogado (auditado) na transação do chamador.
        """
        from skeleton.integrations.public_links import services
        from skeleton.integrations.public_links.models import PublicLink

        from .applications import calling_app_label
        from .dto import as_uuid

        caller = calling_app_label()
        if caller is None:
            raise Forbidden(gettext("Só uma app registrada revoga links públicos."), code="caller_not_app")
        identifier = as_uuid(link_id, field="link_id")
        if not PublicLink.objects.filter(pk=identifier, app_label=caller).exists():
            raise NotFound()
        return services.revoke(app_label=caller, link_id=identifier)


__all__ = ["IssuedLink", "PublicLinkPage", "PublicLinkService", "PublicLinkVisit", "register_public_link"]
