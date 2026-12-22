"""PlatformSupportService: the support channel between organizations and the platform (#1283).

One installed app is the **support channel**: it keeps the tickets in its own tables, in each
organization, and registers itself with :func:`register_support_channel` in ``AppConfig.ready()``.
The core then gives it three things, and only to it:

- :meth:`PlatformSupportService.publish`, in the organization's transaction of each write of a
  ticket addressed to the platform: what the platform's queue lists (code, title, status, who
  must act, dates), never the text, the messages or the people. When the ticket passes to the
  platform, its administrators receive the notice ``platform.support_ticket`` after the commit.
- :meth:`PlatformSupportService.queue` and :meth:`PlatformSupportService.queue_entry`, for the
  platform administrator on the channel's platform screen, outside any organization.
- :func:`in_organization`, the only way the platform reads or answers a ticket:
  ``system_context(reason="platform:support")`` for one organization per transaction, for the
  platform administrator on a platform page, where the channel app is effective
  ([decisão](../../docs/access-control.md#decisão-suporte-da-plataforma)).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.utils.translation import gettext

from skeleton.support.channel import SupportChannel, register_support_channel, support_channel
from skeleton.support.drafts import TicketDraft, ticket_draft

from .applications import require_owning_app
from .base import ServiceAPI, service_method
from .dto import DEFAULT_PAGE_SIZE, Page, paginate
from .errors import Forbidden, InvalidInput, NotFound

__all__ = [
    "PlatformSupportService",
    "SupportChannel",
    "SupportQueueEntry",
    "SupportQueueTotals",
    "TicketDraft",
    "in_organization",
    "register_support_channel",
    "ticket_draft",
]

AWAITING = ("platform", "organization", "nobody")


@dataclass(frozen=True, slots=True)
class SupportQueueEntry:
    organization_id: UUID
    organization_name: str
    ticket_id: UUID
    code: str
    title: str
    status: str
    priority: str
    category: str
    awaiting: str
    opened_at: datetime
    last_activity_at: datetime
    closed_at: datetime | None
    awaiting_since: datetime | None = None  # When the ticket passed to who must act now (#1491).


@dataclass(frozen=True, slots=True)
class SupportQueueTotals:
    """The open tickets of the platform's queue, counted (#1491)."""

    waiting_platform: int
    waiting_organization: int
    urgent: int  # Of the ones waiting for the platform.
    oldest_since: datetime | None  # The longest wait for the platform.


def _entry(row: Any) -> SupportQueueEntry:
    return SupportQueueEntry(
        organization_id=row.subject_organization_id,
        organization_name=row.subject_organization.name,
        ticket_id=row.ticket_id,
        code=row.code,
        title=row.title,
        status=row.status,
        priority=row.priority,
        category=row.category,
        awaiting=row.awaiting,
        opened_at=row.opened_at,
        last_activity_at=row.last_activity_at,
        closed_at=row.closed_at,
        awaiting_since=row.awaiting_since or row.last_activity_at,
    )


def _channel_app() -> str:
    """The channel's label, when the caller is the channel app; ``Forbidden`` otherwise."""
    channel = support_channel()
    message = gettext("Só a app registrada como canal de suporte usa o canal da plataforma.")
    if channel is None:
        raise Forbidden(message)
    require_owning_app(channel.owner_app, message)
    return channel.owner_app


class PlatformSupportService(ServiceAPI):
    """The index of the platform's queue; usable only by the registered support channel app."""

    @service_method(read_only=False, since="0.25.0", allow_system=True)
    def publish(
        self,
        *,
        actor: AbstractBaseUser | None,
        ticket_id: UUID,
        code: str,
        title: str,
        status: str,
        awaiting: str,
        opened_at: datetime,
        priority: str = "",
        category: str = "",
        closed_at: datetime | None = None,
    ) -> None:
        """Record a ticket addressed to the platform in its queue; the same ticket updates its line.

        Autorização: só a app canal de suporte; a organização é a do contexto, e um ``ticket_id``
        de outra organização é recusado. ``awaiting`` diz quem deve agir: ``platform``,
        ``organization`` ou ``nobody`` (resolvido, fechado ou cancelado). ``actor=None`` só em
        ``system_context`` com organização (um job da app).
        Erros: Forbidden para outra app ou ticket de outra organização; InvalidInput para texto
        além do limite, com caracteres de controle, ``awaiting`` desconhecido ou data sem fuso.
        Efeitos: grava o índice na transação do chamador; quando o chamado passa para a
        plataforma, avisa os administradores da plataforma depois do commit (só o código e os
        identificadores).
        """
        from skeleton.support.services import publish

        app_label = _channel_app()
        publish(
            app_label=app_label,
            ticket_id=ticket_id,
            code=code,
            title=title,
            status=status,
            awaiting=awaiting,
            opened_at=opened_at,
            priority=priority,
            category=category,
            closed_at=closed_at,
        )

    @service_method(read_only=True, since="0.25.0", tenant=False)
    def queue(
        self,
        *,
        actor: AbstractBaseUser,
        awaiting: str | None = None,
        include_closed: bool = False,
        only_closed: bool = False,
        page_size: int = DEFAULT_PAGE_SIZE,
        cursor: str | None = None,
    ) -> Page[SupportQueueEntry]:
        """The platform's queue of the channel, in the order of who waits.

        ``awaiting="platform"`` traz os mais urgentes primeiro e, na mesma prioridade, quem espera há
        mais tempo; ``awaiting="organization"``, quem está há mais tempo sem responder;
        ``only_closed``, o último encerrado primeiro; sem filtro, a atividade mais recente primeiro.
        Autorização: só a app canal, para o administrador da plataforma, fora de organização.
        Erros: Forbidden para outra app, outra pessoa ou dentro de uma organização; InvalidInput
        para ``awaiting`` desconhecido ou cursor inválido.
        """
        from skeleton.support.services import queue

        app_label = _channel_app()
        if awaiting is not None and awaiting not in AWAITING:
            raise InvalidInput({"awaiting": [gettext("Valor desconhecido.")]})
        rows = queue(
            user=actor, app_label=app_label, awaiting=awaiting, include_closed=include_closed, only_closed=only_closed
        )
        return paginate(rows, convert=_entry, page_size=page_size, cursor=cursor)

    @service_method(read_only=True, since="0.42.0", tenant=False)
    def queue_totals(self, *, actor: AbstractBaseUser) -> SupportQueueTotals:
        """How many open tickets wait for the platform and for the organizations.

        Autorização: como ``queue``. Erros: Forbidden para outra app, outra pessoa ou dentro de uma
        organização.
        """
        from skeleton.support.services import queue_totals

        totals = queue_totals(user=actor, app_label=_channel_app())
        return SupportQueueTotals(
            waiting_platform=totals["waiting_platform"],
            waiting_organization=totals["waiting_organization"],
            urgent=totals["urgent"],
            oldest_since=totals["oldest_since"],
        )

    @service_method(read_only=True, since="0.25.0", tenant=False)
    def queue_entry(self, *, actor: AbstractBaseUser, organization_id: UUID, ticket_id: UUID) -> SupportQueueEntry:
        """One line of the platform's queue: the ticket's organization comes from the index.

        Autorização: como ``queue``. Erros: NotFound para ticket que não está no índice da app.
        """
        from skeleton.support.services import indexed, require_platform_admin

        app_label = _channel_app()
        require_platform_admin(actor)
        row = indexed(app_label=app_label, organization_id=organization_id, ticket_id=ticket_id)
        if row is None:
            raise NotFound()
        return _entry(row)


@contextmanager
def in_organization(*, actor: AbstractBaseUser, organization_id: UUID) -> Iterator[None]:
    """Act as the platform in one organization's tickets: ``system_context(reason="platform:support")``.

    Only for the channel app, the platform administrator (``actor``, the request's actor) on a
    platform page, and an organization where the channel app is effective. Inside it, the app
    reads and writes its own tables of that organization; every row it writes is audited by the
    database with the platform administrator as the actor. It must touch only tickets addressed
    to the platform: the index (``queue_entry``) tells which ones are.
    Erros: Forbidden for another app, another person or inside an organization; NotFound where
    the channel app is not effective.
    """
    from skeleton.support import services
    from skeleton.tenancy.context import current_context

    app_label = _channel_app()
    if current_context().actor is None or getattr(actor, "pk", None) != current_context().actor:
        raise Forbidden(gettext("O ator não corresponde ao contexto da chamada."), code="actor_mismatch")
    with ExitStack() as stack:
        try:
            stack.enter_context(
                services.in_organization(user=actor, app_label=app_label, organization_id=organization_id)
            )
        except PermissionDenied:
            raise Forbidden() from None
        except Http404:
            raise NotFound() from None
        yield
