"""The operations of the tickets: one writer for a ticket, its conversation and its flow.

Every operation runs in the caller's transaction and decides, in this order:

1. **Which ticket.** In an organization, only through ``authorized_queryset`` (``read``): the
   requester owns it, the organization's administrator reads every ticket, and the agents of an
   organization queue read the tickets shared with their group. A ticket of the platform queue
   is read only by the administration and, while in the group of the platform requesters
   profile, by whoever opened it (#1329). On the platform, only inside ``in_organization``
   (``system:platform:support``) and only tickets of the platform queue.
2. **Which side.** ``agent`` (the platform, or an agent of an organization queue) or
   ``requester`` (who opened it; for the platform queue, any administrator of the organization,
   or the member of the platform requesters group who opened it).
3. **Which revision.** Every change takes ``expected_revision`` of the ticket, under
   ``select_for_update``: two answers to the same revision have one winner (``stale_revision``).
4. **Which step.** The ticket's ``status`` mirrors the step its flow waits on; the operation
   sends the flow's signal and writes the mirror together, so a refused signal changes nothing.

Writing a message needs to read the ticket, like a comment, not to own it: the agents of a
queue answer tickets that other people opened. The decision is this module's, made from the
core's access (profiles, groups and visibility) and recorded in docs/adr.md.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.access.policies import authorized_queryset, has_table_permission
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, as_uuid
from skeleton.tenancy.context import current_context

from . import flows
from .models import Ticket, TicketMessage
from .queues import AGENTS_PROFILE, PLATFORM_QUEUE, PLATFORM_REQUESTERS_PROFILE, QueueSpec, get_queue

PLATFORM_SOURCE = "system:platform:support"
# Only the organization's administrator holds both (skeleton.access.capabilities).
ADMIN_MARKERS = frozenset({"integrations.manage", "access.manage"})
AGENT, REQUESTER = "agent", "requester"
MAX_SUBJECT = 200
MAX_BODY = 20000
MAX_KEY = 200
OPEN_STATUSES = (Ticket.Status.OPEN, Ticket.Status.IN_PROGRESS)
CLOSED_STATUSES = (Ticket.Status.CLOSED, Ticket.Status.CANCELLED)
# What the core's queue index records as the side that must act.
INDEX_AWAITING = {
    Ticket.Awaiting.AGENT: "platform",
    Ticket.Awaiting.REQUESTER: "organization",
    Ticket.Awaiting.NOBODY: "nobody",
}


# --- Who is acting ------------------------------------------------------------------------------


def on_platform() -> bool:
    """Whether the call runs as the platform inside ``in_organization`` (a platform page)."""
    context = current_context()
    return bool(
        context.system and context.platform_admin and context.organization_id and context.source == PLATFORM_SOURCE
    )


def actor_id(actor: Any) -> UUID:
    identifier = getattr(actor, "pk", None) or current_context().actor
    if identifier is None:
        raise Forbidden(gettext("A operação exige um ator."), code="actor_mismatch")
    return UUID(str(identifier))


def is_organization_admin(actor: Any) -> bool:
    from skeleton.service_api.access import AccessService

    return ADMIN_MARKERS <= set(AccessService().capabilities(actor=actor))


def agents_group(actor: Any) -> UUID | None:
    """The group of this app's agents profile in the organization (``None`` before the first activation)."""
    from skeleton.service_api.access import AccessService

    group = AccessService().profile_group(actor=actor, profile_id=AGENTS_PROFILE)
    return group.sysid if group is not None else None


def is_platform_requester(actor: Any) -> bool:
    """A member of the group of the platform requesters profile (#1329).

    Read at every call, never cached: leaving the group takes the right away at once.
    """
    from skeleton.service_api.access import AccessService

    service = AccessService()
    group = service.profile_group(actor=actor, profile_id=PLATFORM_REQUESTERS_PROFILE)
    return group is not None and any(item.sysid == group.sysid for item in service.my_groups(actor=actor))


def is_agent(actor: Any, ticket: Ticket) -> bool:
    """An agent of an organization queue: a member of the group the ticket is shared with."""
    from skeleton.service_api.access import AccessService

    if ticket.owning_group_id is None or ticket.queue == PLATFORM_QUEUE:
        return False
    return any(group.sysid == ticket.owning_group_id for group in AccessService().my_groups(actor=actor))


def side_of(actor: Any, ticket: Ticket) -> str | None:
    """``agent``, ``requester`` or ``None`` (only reads)."""
    if ticket.queue == PLATFORM_QUEUE:
        if on_platform():
            return AGENT
        if is_organization_admin(actor):
            return REQUESTER
        return REQUESTER if ticket.owner_id == actor_id(actor) and is_platform_requester(actor) else None
    if is_agent(actor, ticket):
        return AGENT
    return REQUESTER if ticket.owner_id == actor_id(actor) else None


# --- Reading ------------------------------------------------------------------------------------


def readable(actor: Any) -> Any:
    """The tickets the actor reads in the organization (never on the platform)."""
    if on_platform():
        return Ticket.objects.filter(queue=PLATFORM_QUEUE)
    try:
        queryset = authorized_queryset(Ticket, user=actor, action="read")
    except PermissionDenied:  # No read on the table: no ticket, the same answer as an empty list.
        return Ticket.objects.none()
    if not is_organization_admin(actor) and not is_platform_requester(actor):
        # Whoever opened a platform ticket and left the platform requesters reads it no more (#1329).
        queryset = queryset.exclude(queue=PLATFORM_QUEUE)
    return queryset


def ticket_for(actor: Any, ticket_id: Any, *, lock: bool = False) -> Ticket:
    """One readable ticket; ``NotFound`` for a missing, foreign or unreadable one alike."""
    identifier = as_uuid(ticket_id, field="ticket_id")
    queryset = readable(actor).filter(pk=identifier)
    if lock:
        # The lock reads the row the authorized queryset found, by its key only.
        if not queryset.exists():
            raise NotFound()
        queryset = Ticket.objects.select_for_update().filter(pk=identifier)
    ticket = queryset.first()
    if ticket is None:
        raise NotFound()
    return ticket


def messages_of(actor: Any, ticket: Ticket) -> Any:
    """The conversation of a ticket already read by ``ticket_for``."""
    return TicketMessage.objects.filter(ticket=ticket).order_by("created_at", "sysid")


# --- Validation ---------------------------------------------------------------------------------


def _text(value: Any, field: str, maximum: int, *, lines: bool) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidInput({field: [gettext("Preencha este campo.")]})
    if len(value) > maximum:
        raise InvalidInput({field: [gettext("Use no máximo %(count)s caracteres.") % {"count": maximum}]})
    allowed = "\n\r\t" if lines else ""
    if any((ord(char) < 32 and char not in allowed) or ord(char) == 127 for char in value):
        raise InvalidInput({field: [gettext("Retire os caracteres de controle.")]})
    return value.strip() if not lines else value.replace("\r\n", "\n").strip("\n")


def _markdown(value: Any, field: str) -> str:
    """The text of a ticket or message: Markdown of the core's dialect, always rendered escaped."""
    from skeleton.common.markdown import MarkdownTooLong, render_html

    text = _text(value, field, MAX_BODY, lines=True)
    try:
        render_html(text)
    except MarkdownTooLong:
        raise InvalidInput({field: [gettext("O texto passa do limite de formatação.")]}) from None
    return text


def _revision(ticket: Ticket, expected_revision: Any) -> None:
    if type(expected_revision) is not int or expected_revision != ticket.revision:
        raise Conflict("stale_revision", gettext("O chamado mudou desde que você o abriu."))


# --- Effects of every change --------------------------------------------------------------------


def _publish_index(actor: Any, ticket: Ticket) -> None:
    """The line of the platform's queue (core index), for tickets of the platform queue only."""
    if ticket.queue != PLATFORM_QUEUE:
        return
    from skeleton.service_api.platform_support import PlatformSupportService

    PlatformSupportService().publish(
        actor=None if on_platform() else actor,
        ticket_id=ticket.pk,
        code=ticket.code,
        title=ticket.subject,
        status=ticket.status,
        awaiting=INDEX_AWAITING[Ticket.Awaiting(ticket.awaiting)],
        opened_at=ticket.created_at,
        priority=ticket.priority,
        category=ticket.category,
        closed_at=ticket.closed_at,
    )


def _event(actor: Any, ticket: Ticket, code: str) -> None:
    from skeleton.service_api.events import EventService

    EventService().publish(
        actor=None if on_platform() else actor,
        event_type=code,
        record_id=ticket.pk,
        data=(
            ("code", ticket.code),
            ("queue", ticket.queue),
            ("status", ticket.status),
            ("awaiting", ticket.awaiting),
        ),
    )


def _notify(actor: Any, ticket: Ticket, *, to: str) -> None:
    """Tell the other side: the requester (the ticket's owner) or the agents of the queue.

    The platform side is told by the core (``platform.support_ticket``) when the index changes.
    """
    from skeleton.service_api.notifications import NotificationService, Recipients

    from .registration import TICKET_UPDATED

    if to == REQUESTER:
        recipients = Recipients(users=(ticket.owner_id,))
    elif ticket.queue != PLATFORM_QUEUE and ticket.owning_group_id is not None:
        recipients = Recipients(groups=(ticket.owning_group_id,))
    else:
        return
    NotificationService().notify(
        actor=None if on_platform() else actor,
        type_code=TICKET_UPDATED,
        recipients=recipients,
        payload=(("code", ticket.code), ("status", str(Ticket.Status(ticket.status).label))),
        target_table_key="skeleton_support.ticket",
        target_id=ticket.pk,
        dedupe_key=f"ticket:{ticket.pk}:{ticket.revision}",
    )


def _signal(actor: Any, ticket: Ticket, name: str, data: tuple[tuple[str, str], ...] = ()) -> None:
    from skeleton.service_api.flows import FlowService

    if ticket.flow_instance is None:
        raise Conflict("flow_missing", gettext("O chamado não tem processo."))
    receipt = FlowService().signal(
        actor=None if on_platform() else actor, instance_id=ticket.flow_instance, name=name, data=data
    )
    if not receipt.delivered:
        # The flow is not where the mirror says: refuse, never write a state the flow did not reach.
        raise Conflict("flow_out_of_sync", gettext("O processo do chamado não está nesta etapa."))


def _message(actor: Any, ticket: Ticket, *, side: str, body: str, kind: str = TicketMessage.Kind.MESSAGE) -> None:
    message = TicketMessage(
        organization_id=ticket.organization_id,
        ticket=ticket,
        side=side_value(side),
        kind=kind,
        body=body,
        author=actor_id(actor),
    )
    message.full_clean()
    message.save()


def side_value(side: str) -> str:
    return TicketMessage.Side.PLATFORM if side == AGENT else TicketMessage.Side.REQUESTER


def _save(actor: Any, ticket: Ticket, *fields: str, event: str = "skeleton_support.ticket_changed") -> Ticket:
    ticket.last_activity_at = timezone.now()
    ticket.save(update_fields={*fields, "last_activity_at"})
    _publish_index(actor, ticket)
    _event(actor, ticket, event)
    return ticket


# --- Opening ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Opening:
    queue: str
    subject: str
    body: str
    category: str = ""
    priority: str = Ticket.Priority.NORMAL
    idempotency_key: str | None = None


def _queue(key: Any) -> QueueSpec:
    try:
        return get_queue(key)
    except (KeyError, TypeError):
        raise InvalidInput({"queue": [gettext("Fila desconhecida.")]}) from None


def _require_queue_owner(actor: Any, queue: QueueSpec) -> None:
    """An organization queue works only while the app that registered it is effective here."""
    from skeleton.service_api.applications import ApplicationService

    if queue.owner_app == "skeleton_support":
        return
    # ``app_id`` also takes the label; an app that is not installed is never enabled.
    if not ApplicationService().is_enabled(actor=actor, app_id=queue.owner_app):
        raise InvalidInput({"queue": [gettext("Fila indisponível nesta organização.")]})


def may_open(actor: Any, queue: QueueSpec) -> bool:
    if on_platform():
        return False
    if queue.is_platform:
        return is_organization_admin(actor) or is_platform_requester(actor)
    return has_table_permission(Ticket, user=actor, action="create")


def open_ticket(actor: Any, opening: Opening) -> tuple[Ticket, bool]:
    """Open a ticket and start its flow; ``(ticket, created)``, the same key returning the first one."""
    from skeleton.service_api.flows import FlowService
    from skeleton.service_api.sequences import SequenceService

    queue = _queue(opening.queue)
    if not may_open(actor, queue):
        raise Forbidden(
            gettext("Você não pode abrir chamados para a plataforma. Peça à administração da organização.")
            if queue.is_platform
            else gettext("Você não pode abrir chamados nesta fila."),
            code="cannot_open",
        )
    _require_queue_owner(actor, queue)
    owner = actor_id(actor)
    key = opening.idempotency_key
    if key is not None:
        key = _text(key, "idempotency_key", MAX_KEY, lines=False)
        found = readable(actor).filter(owner_id=owner, idempotency_key=key).first()
        if found is not None:
            return found, False
    subject = _text(opening.subject, "subject", MAX_SUBJECT, lines=False)
    body = _markdown(opening.body, "body")
    categories = dict(queue.categories)
    if (categories and opening.category not in categories) or (not categories and opening.category):
        raise InvalidInput({"category": [gettext("Escolha uma categoria da fila.")]})
    if opening.priority not in Ticket.Priority.values:
        raise InvalidInput({"priority": [gettext("Prioridade desconhecida.")]})
    group = None
    if not queue.is_platform:
        group = agents_group(actor)
        if group is None:
            raise Conflict("no_agents", gettext("A fila ainda não tem atendentes nesta organização."))
    code = SequenceService().next_number(actor=actor, key=queue.sequence_key).formatted
    organization_id = current_context().organization_id
    if organization_id is None:  # The service method already required it; narrowed for the type.
        raise NotFound()
    ticket = Ticket(
        organization_id=organization_id,
        owner_id=owner,
        visibility=Ticket.Visibility.GROUP if group else Ticket.Visibility.PRIVATE,
        owning_group_id=group,
        code=code,
        queue=queue.key,
        subject=subject,
        body=body,
        category=opening.category,
        priority=opening.priority,
        status=Ticket.Status.OPEN,
        awaiting=Ticket.Awaiting.AGENT,
        last_activity_at=timezone.now(),
        idempotency_key=key or "",
    )
    ticket.full_clean()
    try:
        with transaction.atomic():
            ticket.save()
    except IntegrityError:
        if key is None:
            raise
        found = readable(actor).filter(owner_id=owner, idempotency_key=key).first()
        if found is None:
            raise
        return found, False
    receipt = FlowService().start(
        actor=actor,
        flow_key=flows.flow_key_for(queue.is_platform),
        subject_id=ticket.pk,
        idempotency_key=f"ticket:{ticket.pk}",
    )
    ticket.flow_instance = receipt.sysid
    ticket.save(update_fields={"flow_instance"})
    _publish_index(actor, ticket)
    _event(actor, ticket, "skeleton_support.ticket_opened")
    _notify(actor, ticket, to=AGENT)
    return ticket, True


# --- The conversation and the lifecycle ---------------------------------------------------------


def _changing(actor: Any, ticket_id: Any, expected_revision: Any) -> tuple[Ticket, str]:
    ticket = ticket_for(actor, ticket_id, lock=True)
    side = side_of(actor, ticket)
    if side is None:
        raise Forbidden(gettext("Você só pode ler este chamado."), code="read_only")
    _revision(ticket, expected_revision)
    if ticket.status in CLOSED_STATUSES:
        raise Conflict("ticket_closed", gettext("O chamado está encerrado."))
    return ticket, side


def reply(actor: Any, ticket_id: Any, *, body: Any, expected_revision: Any) -> Ticket:
    """Answer in the conversation; it passes the turn when it was the author's side to act."""
    ticket, side = _changing(actor, ticket_id, expected_revision)
    text = _markdown(body, "body")
    _message(actor, ticket, side=side, body=text)
    fields = set()
    if side == AGENT and ticket.status in OPEN_STATUSES:
        _signal(actor, ticket, flows.SIGNAL_AGENT, (("agent_action", "reply"),))
        ticket.status, ticket.awaiting = Ticket.Status.WAITING_REQUESTER, Ticket.Awaiting.REQUESTER
        fields = {"status", "awaiting"}
    elif side == REQUESTER and ticket.status == Ticket.Status.WAITING_REQUESTER:
        _signal(actor, ticket, flows.SIGNAL_REQUESTER)
        ticket.status, ticket.awaiting = Ticket.Status.IN_PROGRESS, Ticket.Awaiting.AGENT
        fields = {"status", "awaiting"}
    elif side == AGENT and ticket.status == Ticket.Status.OPEN:
        ticket.status = Ticket.Status.IN_PROGRESS
        fields = {"status"}
    _save(actor, ticket, *fields)
    _notify(actor, ticket, to=REQUESTER if side == AGENT else AGENT)
    return ticket


def resolve(actor: Any, ticket_id: Any, *, body: Any, expected_revision: Any) -> Ticket:
    """The agent's solution: the ticket waits for the requester to confirm or reopen it."""
    ticket, side = _changing(actor, ticket_id, expected_revision)
    if side != AGENT:
        raise Forbidden(gettext("Só o atendimento resolve o chamado."), code="agents_only")
    if ticket.status not in OPEN_STATUSES:
        raise Conflict("not_with_agent", gettext("Responda à organização antes de resolver."))
    text = _markdown(body, "body")
    _message(actor, ticket, side=side, body=text, kind=TicketMessage.Kind.RESOLUTION)
    _signal(actor, ticket, flows.SIGNAL_AGENT, (("agent_action", "resolve"),))
    ticket.status, ticket.awaiting, ticket.resolved_at = (
        Ticket.Status.RESOLVED,
        Ticket.Awaiting.REQUESTER,
        timezone.now(),
    )
    _save(actor, ticket, "status", "awaiting", "resolved_at")
    _notify(actor, ticket, to=REQUESTER)
    return ticket


def _requester_on_resolved(actor: Any, ticket_id: Any, expected_revision: Any) -> Ticket:
    ticket, side = _changing(actor, ticket_id, expected_revision)
    if side != REQUESTER:
        raise Forbidden(gettext("Só quem abriu responde à solução."), code="requester_only")
    if ticket.status != Ticket.Status.RESOLVED:
        raise Conflict("not_resolved", gettext("O chamado não está resolvido."))
    return ticket


def confirm(actor: Any, ticket_id: Any, *, expected_revision: Any) -> Ticket:
    """The requester accepts the solution: the ticket closes."""
    ticket = _requester_on_resolved(actor, ticket_id, expected_revision)
    _signal(actor, ticket, flows.SIGNAL_RESOLUTION, (("resolution_action", "confirm"),))
    ticket.status, ticket.awaiting, ticket.closed_at = Ticket.Status.CLOSED, Ticket.Awaiting.NOBODY, timezone.now()
    _save(actor, ticket, "status", "awaiting", "closed_at")
    _notify(actor, ticket, to=AGENT)
    return ticket


def reopen(actor: Any, ticket_id: Any, *, body: Any, expected_revision: Any) -> Ticket:
    """The requester refuses the solution: the ticket goes back to the agents, with the reason."""
    ticket = _requester_on_resolved(actor, ticket_id, expected_revision)
    text = _markdown(body, "body")
    _message(actor, ticket, side=REQUESTER, body=text, kind=TicketMessage.Kind.REOPENING)
    _signal(actor, ticket, flows.SIGNAL_RESOLUTION, (("resolution_action", "reopen"),))
    ticket.status, ticket.awaiting, ticket.resolved_at = Ticket.Status.IN_PROGRESS, Ticket.Awaiting.AGENT, None
    _save(actor, ticket, "status", "awaiting", "resolved_at")
    _notify(actor, ticket, to=AGENT)
    return ticket


def cancel(actor: Any, ticket_id: Any, *, reason: Any = "", expected_revision: Any) -> Ticket:
    """The requester gives up: the flow is cancelled and the ticket closes as cancelled."""
    from skeleton.service_api.flows import FlowService

    ticket, side = _changing(actor, ticket_id, expected_revision)
    if side != REQUESTER:
        raise Forbidden(gettext("Só quem abriu cancela o chamado."), code="requester_only")
    text = _markdown(reason, "reason") if isinstance(reason, str) and reason.strip() else ""
    if text:
        _message(actor, ticket, side=REQUESTER, body=text, kind=TicketMessage.Kind.CANCELLATION)
    if ticket.flow_instance is not None:
        service = FlowService()
        instance = service.instance(actor=actor, instance_id=ticket.flow_instance)
        if instance.status in ("running", "suspended"):
            service.cancel(actor=actor, instance_id=instance.sysid, expected_revision=instance.revision, reason="")
    ticket.status, ticket.awaiting, ticket.closed_at = Ticket.Status.CANCELLED, Ticket.Awaiting.NOBODY, timezone.now()
    _save(actor, ticket, "status", "awaiting", "closed_at")
    _notify(actor, ticket, to=AGENT)
    return ticket


def close_after_timeout(ticket_id: Any) -> None:
    """The flow's job closed a resolved ticket nobody answered (system context of its organization)."""
    ticket = Ticket.objects.select_for_update().filter(pk=ticket_id).first()
    if ticket is None or ticket.status != Ticket.Status.RESOLVED:
        return
    ticket.status, ticket.awaiting, ticket.closed_at = Ticket.Status.CLOSED, Ticket.Awaiting.NOBODY, timezone.now()
    _save(None, ticket, "status", "awaiting", "closed_at")
    _notify(None, ticket, to=REQUESTER)


# --- The platform's side ------------------------------------------------------------------------


@contextmanager
def as_platform(actor: Any, organization_id: Any) -> Iterator[None]:
    """The core's ``in_organization`` in its own transaction: one organization per request."""
    from skeleton.service_api.platform_support import in_organization

    with transaction.atomic(), in_organization(actor=actor, organization_id=as_uuid(organization_id)):
        yield
