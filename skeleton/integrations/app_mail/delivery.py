"""Delivery of the emails apps send through ``MailService`` (#1205).

``queue`` records the message once per idempotency key and enqueues ``integrations.app_mail``;
the job sends it outside any transaction (SMTP is external I/O) and retries with backoff: a
failure raises ``MailDeliveryFailed`` with a short code, never the address or the backend's text.
After ``MAX_ATTEMPTS`` the row is closed as ``failed``. Sent or failed, the address and the content
are blanked at once; the retention job removes the rows after ``SKELETON_APP_MAIL_RETENTION_DAYS``.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.utils import timezone

logger = logging.getLogger("skeleton.integrations.app_mail")
SEND_JOB = "integrations.app_mail"
RETENTION_JOB = "integrations.app_mail_retention"
MAX_ATTEMPTS = 6
DEFAULT_RETENTION_DAYS = 30


class MailDeliveryFailed(RuntimeError):
    """The backend refused or failed; the job retries. Carries only a code (the worker records it)."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def content_digest(recipient: str, subject: str, text: str, html: str) -> str:
    digest = hashlib.sha256()
    for part in (recipient.lower(), subject, text, html):
        digest.update(part.encode())
        digest.update(b"\0")
    return digest.hexdigest()


def queue(*, app_label: str, recipient: str, subject: str, text: str, html: str, idempotency_key: str):
    """``(row, created)``; an existing key with other content raises ``ValueError("idempotency_mismatch")``."""
    from skeleton.jobs.services import enqueue
    from skeleton.tenancy.context import current_context

    from .models import AppMail

    organization_id = current_context().organization_id
    digest = content_digest(recipient, subject, text, html)
    existing = AppMail.objects.filter(app_label=app_label, idempotency_key=idempotency_key).first()
    if existing is None:
        row = AppMail(
            organization_id=organization_id,
            app_label=app_label,
            idempotency_key=idempotency_key,
            content_digest=digest,
            recipient=recipient,
            subject=subject,
            text=text,
            html=html,
        )
        try:
            with transaction.atomic():
                row.save()
        except IntegrityError:
            existing = AppMail.objects.filter(app_label=app_label, idempotency_key=idempotency_key).first()
            if existing is None:
                raise
        else:
            enqueue(
                SEND_JOB,
                organization_id=organization_id,
                payload={"mail_id": str(row.pk), "organization_id": str(organization_id)},
                idempotency_key=f"app-mail:{row.pk}",
            )
            return row, True
    if existing.content_digest != digest:
        raise ValueError("idempotency_mismatch")
    return existing, False


def _close(row: Any, *, state: str, error_code: str = "") -> None:
    row.state = state
    row.error_code = error_code
    row.recipient = row.subject = row.text = row.html = ""
    if state == "sent":
        row.sent_at = timezone.now()
    row.save()


def send_app_mail(*, mail_id: str, organization_id: str) -> None:
    """Job handler (non-transactional): claim an attempt, send outside the transaction, record the outcome."""
    from skeleton.tenancy.context import system_context

    from .models import AppMail

    with system_context(reason=f"job:{SEND_JOB}", organization_id=organization_id):
        row = AppMail.objects.select_for_update().filter(pk=mail_id).first()
        if row is None or row.state != AppMail.State.PENDING:
            return
        row.attempts += 1
        row.save()
        message = EmailMultiAlternatives(
            subject=row.subject,
            body=row.text,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[row.recipient],
            headers={"Auto-Submitted": "auto-generated"},
        )
        if row.html:
            message.attach_alternative(row.html, "text/html")
        attempts = row.attempts
    error = ""
    try:
        if message.send(fail_silently=False) != 1:
            error = "not_accepted"
    except Exception as exc:  # noqa: BLE001 - any backend failure becomes a code; its text may carry the address
        error = type(exc).__name__[:64]
    with system_context(reason=f"job:{SEND_JOB}", organization_id=organization_id):
        row = AppMail.objects.select_for_update().filter(pk=mail_id).first()
        if row is None or row.state != AppMail.State.PENDING:
            return
        if not error:
            _close(row, state=AppMail.State.SENT)
            return
        if attempts >= MAX_ATTEMPTS:
            _close(row, state=AppMail.State.FAILED, error_code=error)
            logger.warning("app_mail.failed", extra={"app": row.app_label, "mail": str(row.pk), "code": error})
            return
        row.error_code = error
        row.save()
    raise MailDeliveryFailed(error)


def retention_days() -> int:
    return int(getattr(settings, "SKELETON_APP_MAIL_RETENTION_DAYS", DEFAULT_RETENTION_DAYS))


def purge_app_mail(*, now: Any = None) -> int:
    """Job handler: remove rows older than the retention (a pending one that old lost its job)."""
    from .models import AppMail

    cutoff = (now or timezone.now()) - timedelta(days=retention_days())
    count, _ = AppMail.objects.filter(created_at__lt=cutoff).delete()
    return count


def register_app_mail() -> None:
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            SEND_JOB,
            send_app_mail,
            {"mail_id": "uuid", "organization_id": "uuid"},
            run_as="system",
            max_attempts=MAX_ATTEMPTS,
            backoff=60.0,
            owner_app="sk_integrations",
            channel="email",
            transactional=False,
        )
    )
    register_job_type(
        JobType(RETENTION_JOB, purge_app_mail, {}, run_as="system", max_attempts=3, owner_app="sk_integrations")
    )
    register_periodic(RETENTION_JOB, RETENTION_JOB, every=timedelta(hours=6))
