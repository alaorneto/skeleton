"""Fan-out job: one row per person authorized at send time.

Recipients are a snapshot of that moment: someone removed from a group before
the fan-out receives nothing, and later group changes never rewrite history.
Each person must be able to read the target when the row is created.

Batches walk the audience by a ``user_id`` cursor (#902), never by ``OFFSET``: a membership
change between two batches neither skips nor repeats anyone who stays in the audience, and each
batch reads only its own slice. A person gets at most one row per notification (unique
constraint): a re-run of a batch finds the rows already there and creates nothing.
"""

from __future__ import annotations

from uuid import UUID

from django.db.models import F, Q
from django.utils import timezone

BATCH_SIZE = 500  # Small enough to fit well inside the job's deadline (#296).


def _external(notification) -> bool:
    from .registry import get_notification_type

    try:
        return get_notification_type(getattr(notification, "type_code", "")).audience == "external"
    except KeyError:
        return False


def _external_people(notification):
    """The named external people whose access is still active (#535): a ``user_id`` queryset."""
    from skeleton.tenancy.models import ExternalAccess

    return ExternalAccess.objects.filter(
        user_id__in=notification.recipients.get("users", []),
        is_active=True,
        user__is_active=True,
        user__deleted_at__isnull=True,
        user__account_type="human",
    )


def resolve_external_people(notification) -> list[UUID]:
    """The named external people whose access is still active (#535), minus the actor."""
    return _page(_external_people(notification), notification)


def _member_people(notification):
    """Active members named directly or through groups, roles or the whole organization."""
    from skeleton.access.models import GroupMember, GroupRole, MemberRole
    from skeleton.tenancy.models import Membership

    spec = notification.recipients
    # People only: a service account (#44) has no inbox.
    active = Membership.objects.filter(
        is_active=True, user__is_active=True, user__deleted_at__isnull=True, user__account_type="human"
    )
    if spec.get("organization"):
        memberships = active
    else:
        groups = spec.get("groups", [])
        roles = spec.get("roles", [])
        in_groups = GroupMember.objects.filter(group_id__in=groups, group__deleted_at__isnull=True).values(
            "membership_id"
        )
        direct_roles = MemberRole.objects.filter(role_id__in=roles, role__deleted_at__isnull=True).values(
            "membership_id"
        )
        role_groups = GroupRole.objects.filter(
            role_id__in=roles, role__deleted_at__isnull=True, group__deleted_at__isnull=True
        ).values("group_id")
        via_role_groups = GroupMember.objects.filter(group_id__in=role_groups).values("membership_id")
        memberships = active.filter(
            Q(user_id__in=spec.get("users", []))
            | Q(pk__in=in_groups)
            | Q(pk__in=direct_roles)
            | Q(pk__in=via_role_groups)
        )
    return memberships


def _page(rows, notification, *, after: UUID | None = None, limit: int | None = None) -> list[UUID]:
    if notification.actor_id is not None:
        rows = rows.exclude(user_id=notification.actor_id)
    if after is not None:
        rows = rows.filter(user_id__gt=after)
    # PostgreSQL orders uuid by its bytes, the same order as the lowercase text form.
    ids = rows.order_by("user_id").values_list("user_id", flat=True).distinct()
    return list(ids if limit is None else ids[:limit])


def resolve_page(notification, *, after: UUID | None = None, limit: int | None = None) -> list[UUID]:
    """The audience in ``user_id`` order, after the cursor ``after``, at most ``limit`` people (#902)."""
    rows = _external_people(notification) if _external(notification) else _member_people(notification)
    return _page(rows, notification, after=after, limit=limit)


def resolve_people(notification) -> list[UUID]:
    """The whole audience, minus the actor, in ``user_id`` order."""
    return resolve_page(notification)


def _target(notification):
    if not notification.target_sysid:
        return None
    from skeleton.system.registry import get_spec

    try:
        model = get_spec(notification.target_table_key).model
    except KeyError:
        return False
    return model.objects.filter(pk=notification.target_sysid).first() or False


def _authorized(people: list[UUID], target) -> list[UUID]:
    """Keep only people who can read the target now; no target means no authorization to check."""
    if target is None:
        return people
    if target is False:
        return []  # The target disappeared (deleted or retired): nobody is notified about it.
    from skeleton.access.policies import users_who_can_read

    # One decision for the whole batch, the same answer as require_record_action per person (#296).
    readable = users_who_can_read(target, people)
    return [user for user in people if user in readable]


def _type_authorized(notification, people: list[UUID]) -> list[UUID]:
    """The type's own re-authorization of each person (``NotificationType.authorize``), if any."""
    from skeleton.accounts.models import User

    from .registry import get_notification_type

    try:
        check = get_notification_type(notification.type_code).authorize
    except KeyError:
        return []
    if check is None:
        return people
    return [user.pk for user in User.objects.filter(pk__in=people).order_by("sysid") if check(user, notification)]


def _display(notification) -> dict:
    return {
        "type_code": notification.type_code,
        "target_table_key": notification.target_table_key,
        "target_sysid": notification.target_sysid,
        "snapshot": dict(notification.snapshot),
        "payload": dict(notification.payload),
    }


def delivery_enabled(type_code: str) -> bool:
    """Whether ``type_code`` may still be delivered: a mandatory type always; another unless turned off
    by the platform (#784) or, inside its tenant, by the organization (#785)."""
    from .instance_settings import enabled_in_instance
    from .organization_settings import organization_disabled
    from .registry import get_notification_type

    try:
        kind = get_notification_type(type_code)
    except KeyError:
        return False
    return enabled_in_instance(kind) and not organization_disabled(kind)


def _log_skipped(notification, reason: str) -> None:
    import logging

    logging.getLogger("skeleton.notifications").info(
        "notification.skipped",
        extra={"event": "notification.skipped", "reason_code": reason, "type_code": notification.type_code},
    )


def _text(rendered) -> dict:
    if rendered is None:
        return {}
    return {"title": rendered.title, "body": rendered.body, "subject_people": list(rendered.subject_people)}


def rendered_texts(notification, people: list[UUID]) -> dict:
    """``{user_id: Rendered}`` for ``people``, in each one's language and time zone (#783)."""
    from skeleton.accounts.models import User

    from .channels.delivery import item_url
    from .registry import get_notification_type
    from .rendering import organization_name, render_for_people

    if not people:
        return {}
    try:
        kind = get_notification_type(notification.type_code)
    except KeyError:
        return {}
    users = User.objects.filter(pk__in=people).select_related("profile")
    return render_for_people(
        kind,
        payload=notification.payload,
        snapshot=notification.snapshot,
        users=users,
        organization_name=organization_name(),
        sent_at=notification.created_at,
        link=item_url(notification),
    )


def fan_out(*, notification_id: str, cursor: str = "", offset: int = 0) -> int:
    """Job handler (system context of the organization): one batch of at most BATCH_SIZE people.

    ``cursor`` is the last ``user_id`` of the previous batch (empty for the first). ``offset`` is
    the payload of jobs queued before #902: it restarts from the beginning, which is safe because
    existing rows and deliveries are never created again.
    """
    from skeleton.jobs.services import enqueue

    from .models import Notification, NotificationRecipient

    notification = Notification.objects.filter(pk=notification_id).first()
    if notification is None or notification.fanned_out_at is not None:
        return 0
    if not delivery_enabled(notification.type_code):
        # Turned off by the platform (or by the organization, #785) since notify(): nobody receives it.
        _log_skipped(notification, "disabled")
        notification.fanned_out_at = timezone.now()
        notification.save(update_fields={"fanned_out_at"})
        return 0
    page = resolve_page(notification, after=UUID(cursor) if cursor else None, limit=BATCH_SIZE + 1)
    people, more = page[:BATCH_SIZE], len(page) > BATCH_SIZE
    authorized = _authorized(people, _target(notification))
    authorized = _type_authorized(notification, authorized)
    if _external(notification):
        # External people (#535): no inbox row anywhere, only the email with the portal link.
        batch, channels = [], {"email": authorized}
    else:
        batch, channels = _channels(notification, authorized)
    texts = rendered_texts(notification, batch)
    grouped = {}
    if notification.group_key:
        grouped = dict(
            NotificationRecipient.objects.filter(
                user_id__in=batch, group_key=notification.group_key, read_at__isnull=True, archived_at__isnull=True
            )
            # A row this notification already joined (re-run of the batch) is not counted again.
            .exclude(notification=notification)
            .values_list("user_id", "pk")
        )
    # One UPDATE per distinct text (language and time zone), never one per person.
    by_text: dict = {}
    for user, row_id in grouped.items():
        by_text.setdefault(texts.get(user), []).append(row_id)
    for rendered, row_ids in by_text.items():
        NotificationRecipient.objects.filter(pk__in=row_ids).update(
            count=F("count") + 1, notification=notification, **_display(notification), **_text(rendered)
        )
    # Rows a previous run of this batch already created (#902): the unique constraint backs this up.
    existing = set(
        NotificationRecipient.objects.filter(notification=notification, user_id__in=batch).values_list(
            "user_id", flat=True
        )
    )
    NotificationRecipient.objects.bulk_create(
        [
            NotificationRecipient(
                organization_id=notification.organization_id,
                notification=notification,
                user_id=user,
                group_key=notification.group_key,
                **_display(notification),
                **_text(texts.get(user)),
            )
            for user in batch
            if user not in grouped and user not in existing
        ]
    )
    _schedule_channels(notification, channels)
    if more:
        following = str(people[-1])
        enqueue(
            "notifications.fanout",
            organization_id=notification.organization_id,
            payload={"notification_id": str(notification.pk), "cursor": following},
            idempotency_key=f"notification:{notification.pk}:{following}",
        )
    else:
        notification.fanned_out_at = timezone.now()
        notification.save(update_fields={"fanned_out_at"})
    return len(authorized)


def _channels(notification, people: list[UUID]) -> tuple[list[UUID], dict[str, list[UUID]]]:
    """Who gets an inbox row and who gets an immediate email or push, by their preferences (#53)."""
    from .preferences import rows_by_user, wants
    from .registry import get_notification_type

    try:
        kind = get_notification_type(notification.type_code)
    except KeyError:
        return people, {}
    from .instance_settings import state_of

    rows = rows_by_user(people)
    chosen = state_of(kind.code).default_channels
    inbox = [user for user in people if wants(user, kind, "in_app", rows, chosen) != "off"]
    from .channels.push import push_configured

    names = ("email", "push") if push_configured() else ("email",)
    channels = {
        channel: [user for user in people if wants(user, kind, channel, rows, chosen) == "immediate"]
        for channel in names
    }
    return inbox, channels


def _schedule_channels(notification, channels: dict[str, list[UUID]]) -> None:
    from .channels.delivery import create_delivery
    from .models import NotificationDelivery

    for channel, people in channels.items():
        # The existing deliveries of the batch in one query per channel, not one per person (#296).
        keys = {f"{channel}:{notification.pk}:{user}": user for user in people}
        existing = set(
            NotificationDelivery.objects.filter(dedupe_key__in=list(keys)).values_list("dedupe_key", flat=True)
        )
        for key, user in keys.items():
            if key in existing:
                continue
            create_delivery(
                organization_id=notification.organization_id,
                notification_id=notification.pk,
                user_id=user,
                channel=channel,
                dedupe_key=key,
                known_absent=True,
            )
