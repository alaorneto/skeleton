"""Attendees and RSVP (#72): members of the same organization only, RSVP only for oneself."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext, gettext_lazy

from .models import EventAttendee

INVITED = "calendar.invited"
UPDATED = "calendar.updated"
CANCELLED = "calendar.cancelled"


def _member(actor: Any, user_id: Any) -> Any:
    """An active human member of the current organization, through the core service API (#343)."""
    from skeleton.service_api import InvalidInput
    from skeleton.service_api.organizations import OrganizationService

    try:
        refs = OrganizationService().member_refs(actor=actor, user_ids=(user_id,))
    except InvalidInput:
        refs = ()
    if not refs:
        raise ValidationError({"user": gettext("Convide só pessoas ativas desta organização (não contas de serviço).")})
    return refs[0]


def active_user_ids(user_ids: Any) -> set[UUID]:
    """Users among ``user_ids`` with an active membership in the current organization (jobs, #223)."""
    from skeleton.service_api.organizations import OrganizationService

    identifiers = tuple(dict.fromkeys(user_ids))
    if not identifiers:
        return set()
    refs = OrganizationService().member_refs(actor=None, user_ids=identifiers, include_service_accounts=True)
    return {ref.user_id for ref in refs}


def invite(*, actor: Any, event_id: Any, user_ids: tuple[UUID, ...], optional: bool = False) -> list[EventAttendee]:
    """Invite members to an event the actor may write; existing invitations are kept."""
    from .policies import require_writable_event
    from .services import refuse_managed

    event = require_writable_event(actor, event_id)
    refuse_managed(event)  # The app that owns a managed event decides its attendees (#537).
    created = []
    invited = []
    for user_id in dict.fromkeys(user_ids):
        ref = _member(actor, user_id)
        if EventAttendee.objects.filter(event=event, membership_id=ref.membership_id).exists():
            continue
        attendee = EventAttendee(
            organization_id=event.organization_id, event=event, membership_id=ref.membership_id, optional=optional
        )
        attendee.save()
        created.append(attendee)
        invited.append(ref.user_id)
    notify_attendees(event, INVITED, users=tuple(invited), actor=actor)
    return created


def remove(*, actor: Any, attendee_id: Any, expected_revision: int) -> None:
    """Remove an invitation, with CAS; the person stops reading the event on the next request."""
    from skeleton.service_api import Conflict

    from .policies import require_writable_event

    attendee = EventAttendee.objects.filter(pk=attendee_id).first()
    if attendee is None:
        raise PermissionDenied(gettext("Participante indisponível."))
    from .services import refuse_managed

    refuse_managed(require_writable_event(actor, attendee.event_id))
    if type(expected_revision) is not int or attendee.revision != expected_revision:
        raise Conflict("stale_revision", gettext("O convite mudou."))  # #344
    attendee.delete()


def respond(*, actor: Any, event_id: Any, response: str, expected_revision: int) -> EventAttendee:
    """RSVP of the actor, with CAS; someone else's invitation, or none, is missing (404)."""
    from skeleton.service_api import Conflict

    if response not in EventAttendee.Response.values:
        raise ValidationError({"response": gettext("Use accepted, declined, tentative ou needs_action.")})
    attendee = EventAttendee.objects.filter(
        event_id=event_id, membership__user_id=actor.pk, membership__is_active=True
    ).first()
    if attendee is None:
        raise PermissionDenied(gettext("Convite indisponível."))
    from .services import refuse_managed

    refuse_managed(attendee.event)  # The presence of a managed event is decided by its app (#537).
    if type(expected_revision) is not int or attendee.revision != expected_revision:
        raise Conflict("stale_revision", gettext("O convite mudou."))  # #344
    if attendee.response != response:
        attendee.response = response
        attendee.save(update_fields={"response"})
    return attendee


def sync_managed_attendees(event: Any, user_ids: Any, *, actor: Any) -> None:
    """Make the attendees exactly ``user_ids``, all accepted, without any notification (#537)."""
    from skeleton.service_api.organizations import OrganizationService

    identifiers = tuple(dict.fromkeys(user_ids))
    refs = OrganizationService().member_refs(actor=actor, user_ids=identifiers) if identifiers else ()
    if len(refs) != len(identifiers):
        raise ValidationError(
            {"attendee_user_ids": gettext("Convide só pessoas ativas desta organização (não contas de serviço).")}
        )
    wanted = {ref.membership_id for ref in refs}
    for attendee in EventAttendee.objects.filter(event=event):
        if attendee.membership_id not in wanted:
            attendee.delete()
        elif attendee.response != EventAttendee.Response.ACCEPTED:
            attendee.response = EventAttendee.Response.ACCEPTED
            attendee.save(update_fields={"response"})
    present = set(EventAttendee.objects.filter(event=event).values_list("membership_id", flat=True))
    for membership_id in sorted(wanted - present, key=str):
        EventAttendee(
            organization_id=event.organization_id,
            event=event,
            membership_id=membership_id,
            response=EventAttendee.Response.ACCEPTED,
        ).save()


def attendee_users(event: Any) -> tuple[UUID, ...]:
    return tuple(
        EventAttendee.objects.filter(event_id=event.series_id or event.pk, membership__is_active=True).values_list(
            "membership__user_id", flat=True
        )
    )


def notify_attendees(event: Any, type_code: str, *, users: tuple[UUID, ...] | None = None, actor: Any) -> None:
    """Tell the attendees, in the caller's transaction; the payload never carries private content."""
    from skeleton.service_api.notifications import NotificationService, Recipients

    targets = tuple(user for user in (attendee_users(event) if users is None else users) if user != actor.pk)
    if not targets:
        return
    title = event.title if not event.is_private else gettext("Ocupado")
    key = f"{type_code}:{event.pk}:{event.sequence}"
    if users is not None:
        # An invitation is addressed to specific people: two batches must not share a key (#235).
        # Only a digest of the UUIDs enters the key, never a name or an email.
        digest = hashlib.sha256(",".join(sorted(str(user) for user in targets)).encode()).hexdigest()[:16]
        key = f"{key}:{digest}"
    NotificationService().notify(
        actor=actor,
        type_code=type_code,
        recipients=Recipients(users=targets),
        # The start is a marker of the text (#806): a timed event has ``starts_at``, an all-day one
        # ``start_date``; the other one stays empty.
        payload=(
            ("title", title),
            ("event", str(event.series_id or event.pk)),
            ("starts_at", event.starts_at.isoformat() if not event.all_day and event.starts_at else None),
            ("start_date", event.start_date.isoformat() if event.all_day and event.start_date else None),
        ),
        dedupe_key=key,
    )


def event_url(user: Any, row: Any) -> str | None:
    """Where an event notification leads: the event's page in the app that manages it (#1111).

    The calendar is a library without pages: the link is the ``source_path`` of the managed event
    (or of its managed calendar) while the person reads the event and the source app is effective
    here; otherwise the notification has no link.
    """
    from django.urls import NoReverseMatch, reverse

    from skeleton.system.applications import application_state

    from .models import valid_source_path
    from .policies import readable_events

    try:
        event_id = UUID(str(row.payload.get("event")))
    except (TypeError, ValueError):
        return None
    event = readable_events(user).select_related("calendar").filter(pk=event_id).first()
    if event is None:
        return None
    source_app, source_path = event.source_app, event.source_path
    if not (source_app and source_path):
        source_app, source_path = event.calendar.source_app, event.calendar.source_path
    if not (source_app and source_path) or not valid_source_path(source_app, source_path):
        return None
    try:
        if not application_state(source_app)["effective"]:
            return None
    except KeyError:  # The source app is not installed any more.
        return None
    try:
        return reverse("web:dashboard", kwargs={"organization_id": row.organization_id}) + source_path
    except NoReverseMatch:
        return None


def register_attendee_notifications() -> None:
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type

    # Only one of {starts_at} and {start_date} has a value: the body shows the start either way.
    for code, label, description, title, body in (
        (
            INVITED,
            gettext_lazy("Convite para evento"),
            gettext_lazy("Quando você é convidado para um evento"),
            gettext_lazy("Convite para {title}"),
            gettext_lazy("Começa em {starts_at}{start_date}."),
        ),
        (
            UPDATED,
            gettext_lazy("Evento alterado"),
            gettext_lazy("Quando um evento em que você está muda"),
            gettext_lazy("O evento {title} mudou"),
            gettext_lazy("Agora começa em {starts_at}{start_date}."),
        ),
        (
            CANCELLED,
            gettext_lazy("Evento cancelado"),
            gettext_lazy("Quando um evento em que você está é cancelado"),
            gettext_lazy("O evento {title} foi cancelado"),
            gettext_lazy("Estava marcado para {starts_at}{start_date}."),
        ),
    ):
        register_notification_type(
            NotificationType(
                code,
                label,
                payload_fields=("title", "event", "starts_at", "start_date"),
                open_url=event_url,
                owner_app="skeleton_calendar",
                context="app",
                description=description,
                fields=(
                    NotificationField("title", gettext_lazy("Título do evento")),
                    NotificationField("starts_at", gettext_lazy("Início (evento com hora)"), kind="datetime"),
                    NotificationField("start_date", gettext_lazy("Início (evento de dia inteiro)"), kind="date"),
                ),
                title=title,
                body=body,
            )
        )
