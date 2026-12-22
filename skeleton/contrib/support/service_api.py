"""Public service API of the support tickets (``org.skeleton.support``, docs/service-api.md).

Other apps build on the tickets only through this module: they register queues of their own
(``register_queue``, in ``AppConfig.ready``), open and follow tickets for their people, react to
the events ``skeleton_support.ticket_opened`` and ``skeleton_support.ticket_changed`` and
contribute to the slot ``skeleton_support.ticket_panels``. Every method authorizes inside: a
call in code grants nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from skeleton.service_api import InvalidInput, Page, ServiceAPI, paginate, service_method

from .queues import QueueSpec, all_queues, register_queue

__all__ = [
    "CategoryInfo",
    "MessageInfo",
    "QueueInfo",
    "QueueSpec",
    "SupportService",
    "TicketInfo",
    "TicketSummary",
    "register_queue",
]

SINCE = "0.25.0"


@dataclass(frozen=True, slots=True)
class CategoryInfo:
    id: str
    label: str


@dataclass(frozen=True, slots=True)
class QueueInfo:
    key: str
    label: str
    audience: str
    description: str
    categories: tuple[CategoryInfo, ...]


@dataclass(frozen=True, slots=True)
class TicketSummary:
    sysid: UUID
    code: str
    queue: str
    subject: str
    category: str
    priority: str
    status: str
    status_label: str
    awaiting: str
    revision: int
    opened_at: datetime
    last_activity_at: datetime
    closed_at: datetime | None
    opened_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class TicketInfo:
    """A ticket as its reader sees it, with what the reader may do now (``actions``)."""

    sysid: UUID
    code: str
    queue: str
    queue_label: str
    subject: str
    body: str
    category: str
    category_label: str
    priority: str
    status: str
    status_label: str
    awaiting: str
    revision: int
    opened_by: UUID
    opened_at: datetime
    last_activity_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    flow_instance: UUID | None
    side: str | None
    actions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MessageInfo:
    sysid: UUID
    side: str
    kind: str
    body: str
    author_id: UUID
    created_at: datetime


def _queue_info(spec: QueueSpec) -> QueueInfo:
    return QueueInfo(
        key=spec.key,
        label=str(spec.label),
        audience=spec.audience,
        description=str(spec.description or ""),
        categories=tuple(CategoryInfo(identifier, str(label)) for identifier, label in spec.categories),
    )


def _summary(ticket: Any) -> TicketSummary:
    return TicketSummary(
        sysid=ticket.pk,
        code=ticket.code,
        queue=ticket.queue,
        subject=ticket.subject,
        category=ticket.category,
        priority=ticket.priority,
        status=ticket.status,
        status_label=str(ticket.get_status_display()),
        awaiting=ticket.awaiting,
        revision=ticket.revision,
        opened_at=ticket.created_at,
        last_activity_at=ticket.last_activity_at,
        closed_at=ticket.closed_at,
        opened_by=ticket.owner_id,
    )


def available_actions(side: str | None, status: str) -> tuple[str, ...]:
    """What the side may do in the status: the buttons of the ticket's page."""
    from .models import Ticket
    from .services import AGENT, REQUESTER

    if side is None or status in (Ticket.Status.CLOSED, Ticket.Status.CANCELLED):
        return ()
    if side == AGENT:
        return ("reply", "resolve") if status in (Ticket.Status.OPEN, Ticket.Status.IN_PROGRESS) else ("reply",)
    if side == REQUESTER and status == Ticket.Status.RESOLVED:
        return ("confirm", "reopen")
    return ("reply", "cancel")


def _info(actor: Any, ticket: Any) -> TicketInfo:
    from .queues import get_queue
    from .services import side_of

    try:
        queue = get_queue(ticket.queue)
        queue_label, category_label = str(queue.label), str(queue.category_label(ticket.category))
    except KeyError:  # A queue whose app left: the ticket is still read, with its raw values.
        queue_label, category_label = ticket.queue, ticket.category
    side = side_of(actor, ticket)
    return TicketInfo(
        sysid=ticket.pk,
        code=ticket.code,
        queue=ticket.queue,
        queue_label=queue_label,
        subject=ticket.subject,
        body=ticket.body,
        category=ticket.category,
        category_label=category_label,
        priority=ticket.priority,
        status=ticket.status,
        status_label=str(ticket.get_status_display()),
        awaiting=ticket.awaiting,
        revision=ticket.revision,
        opened_by=ticket.owner_id,
        opened_at=ticket.created_at,
        last_activity_at=ticket.last_activity_at,
        resolved_at=ticket.resolved_at,
        closed_at=ticket.closed_at,
        flow_instance=ticket.flow_instance,
        side=side,
        actions=available_actions(side, ticket.status),
    )


def _message(row: Any) -> MessageInfo:
    return MessageInfo(row.pk, row.side, row.kind, row.body, row.author, row.created_at)


class SupportService(ServiceAPI):
    """Queues, tickets and their conversation; each method decides the side of the actor itself."""

    app_label = "skeleton_support"

    @service_method(read_only=True, since=SINCE)
    def queues(self, *, actor: AbstractBaseUser) -> tuple[QueueInfo, ...]:
        """The queues where the actor may open a ticket now.

        Autorização: a fila da plataforma para a administração da organização e para o grupo do
        perfil Solicitantes à plataforma (desde 0.28.0, #1329); uma fila de
        organização para quem tem ``create`` na tabela de chamados (perfil Solicitantes), enquanto
        a app dona da fila está efetiva.
        Erros: Unavailable com a app de chamados desativada.
        Efeitos: nenhum.
        """
        from skeleton.service_api import ServiceError

        from .services import _require_queue_owner, may_open

        result = []
        for spec in all_queues():
            if not may_open(actor, spec):
                continue
            try:
                _require_queue_owner(actor, spec)
            except ServiceError:
                continue
            result.append(_queue_info(spec))
        return tuple(result)

    @service_method(read_only=False, since=SINCE)
    def open_ticket(
        self,
        *,
        actor: AbstractBaseUser,
        queue: str,
        subject: str,
        body: str,
        category: str = "",
        priority: str = "normal",
        idempotency_key: str | None = None,
    ) -> TicketInfo:
        """Open a ticket in a queue, numbered ``<PREFIX>-<ano>-<número>``, and start its flow.

        Autorização: a da fila (veja ``queues``). Um chamado de fila de organização é compartilhado
        com o grupo do perfil Atendentes; o da plataforma fica privado de quem abriu (a
        administração da organização lê todos; quem sai do grupo Solicitantes à plataforma deixa
        de ler os que abriu).
        Erros: Forbidden(cannot_open); InvalidInput para fila, assunto (até 200), texto (até
        20.000, Markdown do dialeto), categoria fora da fila, prioridade ou chave inválidos;
        Conflict(no_agents) numa fila de organização sem o grupo de atendentes.
        Efeitos: grava o chamado, o número da sequência da fila, a instância do fluxo, o índice da
        plataforma (fila da plataforma), o evento ``ticket_opened`` e o aviso aos atendentes. A
        mesma ``idempotency_key`` de quem abriu devolve o primeiro chamado.
        """
        from .services import Opening, open_ticket

        ticket, _ = open_ticket(
            actor,
            Opening(
                queue=queue,
                subject=subject,
                body=body,
                category=category,
                priority=priority,
                idempotency_key=idempotency_key,
            ),
        )
        return _info(actor, ticket)

    @service_method(read_only=True, since=SINCE)
    def tickets(
        self,
        *,
        actor: AbstractBaseUser,
        queue: str | None = None,
        status: str | tuple[str, ...] | None = None,
        mine: bool = False,
        page_size: int = 25,
        cursor: str | None = None,
    ) -> Page[TicketSummary]:
        """The tickets the actor reads: the ones waiting for an answer of the actor first, then the
        most recent activity.

        Autorização: ``read`` em cada chamado (quem abriu, os atendentes do grupo da fila e a
        administração da organização); um chamado da plataforma, só a administração e quem o
        abriu enquanto está no grupo Solicitantes à plataforma. ``mine`` limita aos abertos pelo ator.
        Erros: InvalidInput para status desconhecido ou cursor inválido.
        Efeitos: nenhum.
        """
        from django.db.models import Case, IntegerField, Value, When

        from .models import Ticket
        from .services import readable

        rows = readable(actor)
        if queue is not None:
            rows = rows.filter(queue=queue)
        if status is not None:
            statuses = (status,) if isinstance(status, str) else tuple(status)
            if not statuses or any(code not in Ticket.Status.values for code in statuses):
                raise InvalidInput({"status": [gettext("Status desconhecido.")]})
            rows = rows.filter(status__in=statuses)
        if mine:
            rows = rows.filter(owner_id=actor.pk)
        yours = When(owner_id=actor.pk, status=Ticket.Status.WAITING_REQUESTER, then=Value(0))
        rows = rows.annotate(turn=Case(yours, default=Value(1), output_field=IntegerField()))
        rows = rows.order_by("turn", "-last_activity_at", "-sysid")
        return paginate(rows, convert=_summary, page_size=page_size, cursor=cursor)

    @service_method(read_only=True, since=SINCE)
    def ticket(self, *, actor: AbstractBaseUser, ticket_id: UUID) -> TicketInfo:
        """One ticket the actor reads, with the actions open to the actor now.

        Autorização: ``read`` no chamado.
        Erros: NotFound para inexistente, de outra organização ou ilegível.
        Efeitos: nenhum.
        """
        from .services import ticket_for

        return _info(actor, ticket_for(actor, ticket_id))

    @service_method(read_only=True, since=SINCE)
    def messages(self, *, actor: AbstractBaseUser, ticket_id: UUID) -> tuple[MessageInfo, ...]:
        """The conversation of a ticket, oldest first.

        Autorização: ``read`` no chamado.
        Erros: NotFound.
        Efeitos: nenhum.
        """
        from .services import messages_of, ticket_for

        ticket = ticket_for(actor, ticket_id)
        return tuple(_message(row) for row in messages_of(actor, ticket))

    @service_method(read_only=False, since=SINCE)
    def reply(self, *, actor: AbstractBaseUser, ticket_id: UUID, body: str, expected_revision: int) -> TicketInfo:
        """Answer in the conversation; when it was the actor's side to act, the turn passes.

        Autorização: quem abriu (na fila da plataforma, a administração da organização ou quem o
        abriu no grupo Solicitantes à plataforma), um atendente da fila ou a plataforma
        (``in_organization``).
        Erros: NotFound; Forbidden(read_only); InvalidInput para texto; Conflict(stale_revision);
        Conflict(ticket_closed).
        Efeitos: grava a mensagem, avança o fluxo e o status, o índice, o evento e o aviso.
        """
        from .services import reply

        return _info(actor, reply(actor, ticket_id, body=body, expected_revision=expected_revision))

    @service_method(read_only=False, since=SINCE)
    def resolve(self, *, actor: AbstractBaseUser, ticket_id: UUID, body: str, expected_revision: int) -> TicketInfo:
        """Give the solution: the ticket waits for whoever opened it to confirm or reopen.

        Autorização: o atendimento (atendente da fila ou plataforma).
        Erros: NotFound; Forbidden(agents_only); Conflict(stale_revision, not_with_agent, ticket_closed).
        Efeitos: mensagem de solução, fluxo em "Resolvido" com o fechamento automático agendado.
        """
        from .services import resolve

        return _info(actor, resolve(actor, ticket_id, body=body, expected_revision=expected_revision))

    @service_method(read_only=False, since=SINCE)
    def confirm(self, *, actor: AbstractBaseUser, ticket_id: UUID, expected_revision: int) -> TicketInfo:
        """Accept the solution: the ticket closes.

        Autorização: quem abriu.
        Erros: NotFound; Forbidden(requester_only); Conflict(stale_revision, not_resolved, ticket_closed).
        Efeitos: fluxo concluído.
        """
        from .services import confirm

        return _info(actor, confirm(actor, ticket_id, expected_revision=expected_revision))

    @service_method(read_only=False, since=SINCE)
    def reopen(self, *, actor: AbstractBaseUser, ticket_id: UUID, body: str, expected_revision: int) -> TicketInfo:
        """Refuse the solution with a reason: the ticket goes back to the agents.

        Autorização: quem abriu.
        Erros: como ``confirm`` e InvalidInput para o motivo.
        Efeitos: mensagem de reabertura e fluxo de volta ao atendimento.
        """
        from .services import reopen

        return _info(actor, reopen(actor, ticket_id, body=body, expected_revision=expected_revision))

    @service_method(read_only=False, since=SINCE)
    def cancel(
        self, *, actor: AbstractBaseUser, ticket_id: UUID, expected_revision: int, reason: str = ""
    ) -> TicketInfo:
        """Give up a ticket that is not closed yet.

        Autorização: quem abriu.
        Erros: NotFound; Forbidden(requester_only); Conflict(stale_revision, ticket_closed).
        Efeitos: o fluxo é cancelado e o motivo, se houver, vira mensagem.
        """
        from .services import cancel

        return _info(actor, cancel(actor, ticket_id, reason=reason, expected_revision=expected_revision))
