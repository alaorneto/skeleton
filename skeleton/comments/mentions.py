"""Mentions in comments (#188): ``@[name](sysid)`` tokens that notify the person mentioned.

- The token carries the person's ``sysid``; the name is only the label the author's picker
  wrote. The server never resolves names into the text and never trusts the label.
- On save, every mentioned ``sysid`` must be an active member of the organization who reads
  the record; otherwise the comment is refused (400) and nothing is written.
- Each mentioned person gets one ``comments.mention`` notification per comment
  (``dedupe_key`` by comment and person): editing the comment notifies only people
  mentioned for the first time. Mentioning oneself notifies nobody.
- The fan-out re-checks, through ``NotificationType.authorize``, that the comment is still
  live and that the person still reads the record: revoked access stops the delivery.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext, gettext_lazy

TYPE = "comments.mention"
MAX_MENTIONS = 20
TOKEN = re.compile(
    r"@\[([^\]\n<>]{1,100})\]\(([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\)", re.IGNORECASE
)


def mentioned_ids(body: str) -> list[UUID]:
    """The distinct sysids mentioned in a body, in order of first appearance."""
    seen: dict[UUID, None] = {}
    for match in TOKEN.finditer(body):
        seen.setdefault(UUID(match.group(2)), None)
    return list(seen)


def token(label: str, user_id: Any) -> str:
    clean = re.sub(r"[\]\[\n<>()]", "", str(label)).strip()[:100] or "pessoa"
    return f"@[{clean}]({UUID(str(user_id))})"


def reads(spec: Any, record_id: Any, user: Any) -> bool:
    from skeleton.access.policies import authorized_queryset

    try:
        return authorized_queryset(spec.model, user=user, action="read").filter(pk=record_id).exists()
    except PermissionDenied:
        return False


def _members(ids: Any = None) -> Any:
    """Active people (never service accounts, #907) with an active membership here."""
    from skeleton.accounts.models import User
    from skeleton.tenancy.models import Membership

    memberships = Membership.objects.filter(is_active=True)
    if ids is not None:
        memberships = memberships.filter(user_id__in=ids)
    return User.objects.filter(
        pk__in=memberships.values("user_id"), is_active=True, deleted_at__isnull=True, account_type="human"
    )


def _readers(record: Any, ids: list[UUID]) -> set[UUID]:
    """Who of ``ids`` reads ``record``: one batch decision, never one query per person (#907)."""
    from skeleton.access.policies import users_who_can_read

    return users_who_can_read(record, ids) if ids else set()


def validate(spec: Any, record: Any, body: str) -> list[UUID]:
    """The people the body mentions; refuses a mention of anyone who is not a reader member."""
    ids = mentioned_ids(body)
    if len(ids) > MAX_MENTIONS:
        raise ValidationError({"body": gettext("Mencione até %(count)d pessoas.") % {"count": MAX_MENTIONS}})
    if not ids:
        return []
    readers = _readers(record, list(_members(ids).values_list("pk", flat=True)))
    if set(ids) - readers:
        # One message for every failure: whether the person exists is not revealed.
        raise ValidationError({"body": gettext("Só é possível mencionar membros que leem este registro.")})
    return ids


def notify(spec: Any, record: Any, comment: Any, people: list[UUID]) -> None:
    from skeleton.notifications.services import Recipients
    from skeleton.notifications.services import notify as record_notification

    for person in people:
        record_notification(
            TYPE,
            recipients=Recipients(users=(person,)),
            payload={"comment": str(comment.pk), "table": spec.model._meta.label_lower, "record": str(record.pk)},
            dedupe_key=f"mention:{comment.pk}:{person}",
        )


def _target(notification: Any) -> tuple[Any, Any] | None:
    """The spec and the live comment of a mention notification, or None."""
    from skeleton.access.derivation import is_authorizable
    from skeleton.system.registry import get_spec

    from .models import Comment

    payload = notification.payload
    try:
        spec = get_spec(payload.get("table", ""))
        comment = Comment.objects.filter(pk=payload.get("comment"), target_sysid=payload.get("record")).first()
    except (KeyError, ValidationError, ValueError):
        return None
    if comment is None or spec.comments is None or not is_authorizable(spec.model):
        return None
    return spec, comment


def authorize(user: Any, notification: Any) -> bool:
    """Fan-out re-authorization: the comment is live and the person still reads the record."""
    target = _target(notification)
    return target is not None and reads(target[0], target[1].target_sysid, user)


def open_url(user: Any, row: Any) -> str | None:
    """Where the notification leads: the comment on the record page, only while the person reads it."""
    from django.urls import NoReverseMatch, reverse

    from skeleton.access.derivation import is_derived

    target = _target(row)
    if target is None or not reads(target[0], target[1].target_sysid, user):
        return None
    if is_derived(target[0].model):
        return None  # A derived table has no generic page (#563); the app shows its comments.
    try:
        page = reverse(
            "web:record",
            kwargs={
                "organization_id": row.organization_id,
                "table_key": target[0].model._meta.label_lower,
                "sysid": target[1].target_sysid,
            },
        )
        return f"{page}#comment-{target[1].pk}"  # The anchor of the comment panel (#806).
    except NoReverseMatch:
        return None


#: Members examined for the picker, decided in one batch (``users_who_can_read``, #907).
SCAN_LIMIT = 500


def _name(user: Any, profile: Any) -> str:
    """Display name without the email: members without ``members.view`` never see addresses."""
    name = (getattr(profile, "display_name", "") or "").strip() or f"{user.first_name} {user.last_name}".strip()
    return name or gettext("Membro")


def mentionable(spec: Any, record: Any, *, limit: int = 50, prefix: str = "") -> list[dict[str, Any]]:
    """Active people who read the record, with the token the picker inserts.

    A fixed number of queries whatever the size of the organization (#907): the candidates,
    their profiles and one ``users_who_can_read`` batch. Service accounts are never offered.
    ``prefix`` narrows by the name and, with members.view, email.
    """
    from django.core.exceptions import ValidationError

    from skeleton.access.capabilities import MEMBERS_VIEW, has_capability
    from skeleton.accounts.models import User, UserProfile
    from skeleton.system.search import search_people_rows
    from skeleton.tenancy.context import current_context

    candidates = _members().order_by("sysid")
    prefix = (prefix or "").strip()[:100]
    if prefix:
        try:
            actor = User.objects.filter(pk=current_context().actor).first()
            candidates = search_people_rows(
                candidates, prefix, minimum=1, email=actor is not None and has_capability(actor, MEMBERS_VIEW)
            )
        except ValidationError:
            return []
    users = list(candidates[:SCAN_LIMIT])
    readers = _readers(record, [user.pk for user in users])
    users = [user for user in users if user.pk in readers]
    profiles = {profile.user_id: profile for profile in UserProfile.objects.filter(user__in=users)}
    people = []
    for user in users:
        name = _name(user, profiles.get(user.pk))
        people.append({"sysid": user.pk, "name": name, "token": token(name, user.pk)})
        if len(people) >= limit:
            break
    return people


def register_mention_type() -> None:
    from skeleton.notifications.registry import NotificationType, register_notification_type

    register_notification_type(
        NotificationType(
            TYPE,
            gettext_lazy("Menção em comentário"),
            payload_fields=("comment", "table", "record"),
            owner_app="sk_comments",
            open_url=open_url,
            authorize=authorize,
            context="organization",
            description=gettext_lazy("Quando alguém menciona você num comentário"),
            title=gettext_lazy("Você foi mencionado em um comentário"),
        )
    )
