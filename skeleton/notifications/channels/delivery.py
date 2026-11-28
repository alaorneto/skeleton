"""Shared delivery bookkeeping: creation, recipient checks, retries and links."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from skeleton.jobs.delivery import RetrySchedule

EMAIL_JOB = "notifications.email"
PUSH_JOB = "notifications.push"
# Delay before attempt n+1; after the last one the delivery is dead.
RETRY_SCHEDULE = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2))
MAX_ATTEMPTS = RetrySchedule(RETRY_SCHEDULE).max_attempts
OPEN_STATES = ("pending", "retrying")


def job_for(channel: str) -> str:
    return PUSH_JOB if channel == "push" else EMAIL_JOB


def enqueue_attempt(delivery: Any, *, run_after: Any = None) -> None:
    from skeleton.jobs.delivery import enqueue_delivery_attempt

    enqueue_delivery_attempt(
        job_for(delivery.channel),
        delivery,
        idempotency_key=f"notification-delivery:{delivery.pk}:{delivery.attempts}",
        run_after=run_after,
    )


def create_delivery(
    *,
    organization_id: Any,
    user_id: Any,
    channel: str,
    dedupe_key: str,
    notification_id: Any = None,
    items=(),
    known_absent: bool = False,
) -> Any | None:
    """Create the delivery and its first job; an existing ``dedupe_key`` returns ``None``.

    ``known_absent`` skips the lookup when the caller already checked the keys of a whole batch
    (#296); the savepoint insert still settles a race.
    """
    from ..models import NotificationDelivery

    if not known_absent and NotificationDelivery.objects.filter(dedupe_key=dedupe_key).exists():
        return None
    delivery = NotificationDelivery(
        organization_id=organization_id,
        notification_id=notification_id,
        user_id=user_id,
        channel=channel,
        dedupe_key=dedupe_key,
        items=[str(item) for item in items],
    )
    try:
        with transaction.atomic():
            delivery.save()
    except IntegrityError:
        return None  # A concurrent run created it first.
    enqueue_attempt(delivery)
    return delivery


def finish(delivery: Any, state: str, **values: Any) -> None:
    delivery.state = state
    delivery.next_attempt_at = None
    for name, value in values.items():
        setattr(delivery, name, value)
    delivery.save(update_fields={"state", "next_attempt_at", *values})


def failed_attempt(delivery: Any, error_code: str, *, retry: bool = True) -> None:
    """Record a failed send; schedule the next attempt or mark the delivery dead."""
    delivery.attempts += 1
    if retry and delivery.attempts < MAX_ATTEMPTS:
        delivery.state = "retrying"
        delivery.error_code = error_code[:64]
        delay = RetrySchedule(RETRY_SCHEDULE).delay_after(delivery.attempts)  # Read at call time.
        assert delay is not None  # noqa: S101 - attempts < MAX_ATTEMPTS
        delivery.next_attempt_at = timezone.now() + delay
        delivery.save(update_fields={"state", "attempts", "error_code", "next_attempt_at"})
        enqueue_attempt(delivery, run_after=delivery.next_attempt_at)
        return
    finish(delivery, "dead", attempts=delivery.attempts, error_code=error_code[:64])


def active_recipient(delivery: Any) -> Any | None:
    """The person, if still an active human member of the delivery's organization."""
    from skeleton.accounts.models import User
    from skeleton.tenancy.models import Membership

    user = User.objects.filter(pk=delivery.user_id, is_active=True, account_type="human").first()
    if user is None:
        return None
    notification = getattr(delivery, "notification", None)
    if notification is not None and _external_type(notification.type_code):
        from skeleton.tenancy.models import ExternalAccess

        # An external recipient (#535): the access must still be active when the email goes out.
        active = ExternalAccess.objects.filter(
            user_id=user.pk, organization_id=delivery.organization_id, is_active=True
        )
        return user if active.exists() else None
    if not Membership.objects.filter(
        user_id=user.pk, organization_id=delivery.organization_id, is_active=True
    ).exists():
        return None
    return user


def target_readable(notification: Any, user: Any) -> bool:
    """Re-authorize the target at send time: lost access skips the delivery."""
    if not notification.target_sysid:
        return True
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import require_record_action
    from skeleton.system.registry import get_spec

    try:
        model = get_spec(notification.target_table_key).model
    except KeyError:
        return False
    target = model.objects.filter(pk=notification.target_sysid).first()
    if target is None:
        return False
    try:
        require_record_action(target, user=user, action="read")
    except PermissionDenied:
        return False
    return True


def can_deliver(item: Any, user: Any, kind: Any) -> bool:
    """Re-check delivery enablement, target readability and ``kind.authorize`` before sending."""
    from django.core.exceptions import PermissionDenied

    from ..fanout import delivery_enabled

    if kind is None or not delivery_enabled(kind.code):
        return False
    if not target_readable(item, user):
        return False
    if kind.authorize is not None:
        subject = getattr(item, "notification", None) or item
        try:
            if not kind.authorize(user, subject):
                return False
        except PermissionDenied:
            return False
    return True


def absolute(path: str, *, organization_id: Any = None) -> str:
    """Links in emails and pushes; ``SKELETON_PUBLIC_URL`` makes them absolute.

    With ``organization_id`` and an enabled organization address, the link goes to that address
    in its clean form (#487); the site index is read once per organization and unit of work.
    """
    if organization_id is not None:
        from skeleton.tenancy.site import organization_url

        url = organization_url(organization_id, path)
        if url is not None:
            return url
    base = (getattr(settings, "SKELETON_PUBLIC_URL", "") or "").rstrip("/")
    return f"{base}{path}"


def preferences_url() -> str:
    """The preferences page, on the address of the organization whose job sends the email."""
    from skeleton.tenancy.context import current_context

    return absolute(reverse("notifications:preferences"), organization_id=current_context().organization_id)


def _external_type(type_code: str) -> bool:
    from ..registry import get_notification_type

    try:
        return get_notification_type(type_code).audience == "external"
    except KeyError:
        return False


def item_url(notification: Any) -> str:
    """The ``{link}`` of a notification (#806): the same address for every recipient.

    The route finds the person's own row (or delivery) of this notification and re-authorizes
    them before leading to the item; an external person goes to the portal.
    """
    if _external_type(notification.type_code):
        return absolute(
            reverse("web:portal-organization", kwargs={"organization_id": notification.organization_id}),
            organization_id=notification.organization_id,
        )
    return absolute(
        reverse(
            "notifications:item",
            kwargs={"organization_id": notification.organization_id, "notification_id": notification.pk},
        ),
        organization_id=notification.organization_id,
    )


def open_url(notification: Any, user_id: Any) -> str:
    from ..models import NotificationRecipient

    if _external_type(notification.type_code):
        # The portal of the organization (#535): an external person has no member inbox.
        return absolute(
            reverse("web:portal-organization", kwargs={"organization_id": notification.organization_id}),
            organization_id=notification.organization_id,
        )

    row = NotificationRecipient.objects.filter(notification_id=notification.pk, user_id=user_id).first()
    if row is None:
        return absolute(
            reverse("notifications:organization", kwargs={"organization_id": notification.organization_id}),
            organization_id=notification.organization_id,
        )
    return absolute(
        reverse("notifications:open", kwargs={"organization_id": notification.organization_id, "sysid": row.pk}),
        organization_id=notification.organization_id,
    )
