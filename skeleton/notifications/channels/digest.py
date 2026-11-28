"""Daily and weekly email digests of unread inbox rows (#55).

The periodic job ``notifications.digest`` runs every hour per organization, in its own
transaction. It picks the people whose digest hour (their time zone; weekly on Mondays) is
the current one and gathers their unread, unarchived rows of digest types not yet sent in a
digest. One ``NotificationDelivery`` per person and local hour (``dedupe_key``) makes a
second run of the same window a no-op; the rows are marked ``digest_sent_at`` so they never
join another digest. An empty digest is never created nor sent. A person in N organizations
receives N digests (accepted in this phase).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone
from django.utils.translation import gettext

from .delivery import absolute, create_delivery

DIGEST_JOB = "notifications.digest"
MAX_ITEMS = 50
WEEKLY_DAY = 0  # Monday


def _local(now: datetime, zone: str) -> datetime:
    try:
        return now.astimezone(ZoneInfo(zone))
    except (ZoneInfoNotFoundError, ValueError):
        return now.astimezone(ZoneInfo("UTC"))


def due(mode: str, digest_hour: int, local: datetime) -> bool:
    """Whether a digest preference fires at this local time."""
    if local.hour != digest_hour:
        return False
    if mode == "daily":
        return True
    return mode == "weekly" and local.weekday() == WEEKLY_DAY


def _digest_people(organization_id: Any) -> list[Any]:
    from skeleton.tenancy.models import Membership

    from ..models import UserNotificationPreference
    from ..preferences import DIGEST_MODES

    candidates = UserNotificationPreference.objects.filter(channel="email", mode__in=DIGEST_MODES).values("user_id")
    return list(
        Membership.objects.filter(
            organization_id=organization_id,
            is_active=True,
            user__is_active=True,
            user__account_type="human",
            user_id__in=candidates,
        )
        .order_by("user_id")
        .values_list("user_id", flat=True)
    )


def window_instant(window: str) -> datetime:
    """The UTC instant of a periodic window stamp (``20261116T080000Z``)."""
    return datetime.strptime(window, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def run_digest(*, window: str | None = None, now: datetime | None = None) -> int:
    """Job handler (periodic, system context of one organization); returns digests created.

    ``window`` is the start of the hour the job was scheduled for: a late job still sends the
    digest of its own hour (#276). Jobs queued before the window was passed run on the clock.
    """
    from skeleton.accounts.models import UserProfile
    from skeleton.tenancy.context import current_context

    from ..models import NotificationRecipient
    from ..preferences import resolve, rows_by_user
    from ..registry import all_notification_types

    if now is None:
        now = window_instant(window) if window else timezone.now()
    organization_id = current_context().organization_id
    people = _digest_people(organization_id)
    rows = rows_by_user(people)
    from skeleton.common.locale import instance_preferences, organization_preferences

    zones = dict(UserProfile.objects.filter(user_id__in=people).values_list("user_id", "timezone"))
    # A blank profile zone follows the organization, then the instance (#170).
    fallback = organization_preferences()[1] or instance_preferences().timezone
    from ..fanout import delivery_enabled
    from ..instance_settings import instance_state

    kinds = [kind for kind in all_notification_types() if delivery_enabled(kind.code)]
    instance = instance_state()
    created = 0
    for user_id in people:
        local = _local(now, zones.get(user_id) or fallback)
        types = []
        for kind in kinds:
            chosen = instance.get(kind.code)
            effective = resolve(kind, "email", rows.get(user_id, {}), chosen.default_channels if chosen else None)
            if due(effective.mode, effective.digest_hour, local):
                types.append(kind.code)
        if not types:
            continue
        pending = (
            NotificationRecipient.objects.filter(
                organization_id=organization_id,
                user_id=user_id,
                type_code__in=types,
                read_at__isnull=True,
                archived_at__isnull=True,
                digest_sent_at__isnull=True,
            )
            .order_by("-updated_at", "sysid")
            .values_list("pk", flat=True)[:MAX_ITEMS]
        )
        items = list(pending)
        if not items:
            continue  # An empty digest is never sent.
        delivery = create_delivery(
            organization_id=organization_id,
            user_id=user_id,
            channel="digest",
            dedupe_key=f"digest:{user_id}:{local:%Y%m%d%H}",
            items=items,
        )
        if delivery is None:
            continue
        NotificationRecipient.objects.filter(pk__in=items).update(digest_sent_at=now)
        created += 1
    return created


def digest_message(delivery: Any, user: Any) -> Any | None:
    """The digest email, or ``None`` when every item was read, archived or left the digest."""
    from django.urls import reverse

    from ..instance_settings import instance_state
    from ..models import NotificationRecipient
    from ..preferences import DIGEST_MODES, known_type, own_rows, resolve
    from ..registry import get_notification_type
    from .delivery import can_deliver
    from .email import build_message

    preferences = own_rows(user)
    instance = instance_state()
    entries = []
    for row in (
        NotificationRecipient.objects.select_related("notification")
        .filter(pk__in=delivery.items, user_id=user.pk, read_at__isnull=True, archived_at__isnull=True)
        .order_by("-updated_at", "sysid")
    ):
        kind = known_type(row.type_code)
        chosen = instance.get(row.type_code)
        channels = chosen.default_channels if chosen else None
        if kind is None or resolve(kind, "email", preferences, channels).mode not in DIGEST_MODES:
            continue
        if not can_deliver(row, user, kind):
            # Re-check enablement, target readability and kind.authorize at send time (#276, #877).
            continue
        entries.append(
            {
                "label": get_notification_type(row.type_code).label,
                "title": row.title or str(get_notification_type(row.type_code).label),
                "body": row.body
                if row.title
                else " · ".join(str(v) for v in row.snapshot.values() if v not in (None, "")),
                "snapshot": dict(row.snapshot),
                "count": row.count,
                "updated_at": row.updated_at,
                "open_url": absolute(
                    reverse("notifications:open", kwargs={"organization_id": row.organization_id, "sysid": row.pk}),
                    organization_id=row.organization_id,
                ),
            }
        )
    if not entries:
        return None
    inbox = absolute(
        reverse("notifications:organization", kwargs={"organization_id": delivery.organization_id}),
        organization_id=delivery.organization_id,
    )
    return build_message(
        user,
        type_code="digest",
        context={
            "entries": entries,
            "total": len(entries),
            "inbox_url": inbox,
            "label": gettext("Resumo de notificações"),
        },
    )
