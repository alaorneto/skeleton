"""External integrations of the Notes example (#1200): the five surfaces of the core, in one flow.

A fictitious provider (``api.notes-provider.example``) calls the inbound webhook ``provider``
(``/hooks/<org>/example_notes/provider/``) when someone asks to read a note. The verifier checks
the HMAC-SHA256 of the body with the secret ``provider_token`` the administrator wrote on the
app's configuration screen. The job then issues a single-use public link to the note
(scope ``confirm``), emails it to the reader and acknowledges the event to the provider over
HTTPS. The page of the link shows the note title and records the confirmation.

Nothing here logs the body, the address, the token or the link.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

from django.http import HttpResponse
from django.utils import timezone

from skeleton.service_api.app_secrets import AppSecretService
from skeleton.service_api.inbound_webhooks import (
    InboundEvent,
    InboundRejected,
    InboundRequest,
    InboundWebhookService,
    register_inbound_webhook,
)
from skeleton.service_api.mail import MailService
from skeleton.service_api.outbound import OutboundService
from skeleton.service_api.public_links import (
    PublicLinkDocument,
    PublicLinkPage,
    PublicLinkService,
    PublicLinkVisit,
    register_public_link,
)

PROVIDER = "https://api.notes-provider.example"
PROCESS_JOB = "example_notes.process_provider"
SIGNATURE_HEADER = "x-notes-signature"


class ProviderVerifier:
    """HMAC-SHA256 of the body with the organization's ``provider_token``; GET echoes ``challenge``."""

    def verify(self, request: InboundRequest) -> InboundEvent:
        secret = AppSecretService().get(actor=None, name="provider_token")
        if secret is None:
            raise InboundRejected("secret_not_set")
        expected = hmac.new(secret.reveal().encode(), request.body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, request.header(SIGNATURE_HEADER)):
            raise InboundRejected("invalid_signature")
        try:
            data = request.json()
            return InboundEvent(event_id=str(data["id"]), event_type=str(data.get("type", "")))
        except (ValueError, KeyError, TypeError):
            raise InboundRejected("malformed_body") from None

    def challenge(self, request: InboundRequest) -> str | None:
        value = request.query.get("challenge", "")
        return value if value.isalnum() and len(value) <= 64 else None


def process_provider(*, delivery_id: str) -> None:
    """Job (system context of the organization): link, email and acknowledgment, each idempotent."""
    from .models import Note

    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    if delivery.body_purged:
        return
    data = delivery.json()
    note = Note.objects.filter(pk=data.get("note_id")).first()
    if note is not None and data.get("email"):
        link = PublicLinkService().issue(
            actor=None,
            scope="confirm",
            table_key="example_notes.note",
            record_id=note.pk,
            expires_at=timezone.now() + timedelta(days=7),
        )
        MailService().send(
            actor=None,
            to=str(data["email"]),
            subject="Confirme a leitura da anotação",
            text=f"Abra o link para confirmar a leitura de {note.title}:\n{link.url or link.path}\n",
            idempotency_key=f"provider:{delivery.sysid}",
        )
    token = AppSecretService().get(actor=None, name="provider_token")
    if token is None:
        return
    OutboundService().request(
        actor=None,
        method="POST",
        url=f"{PROVIDER}/v1/acks",
        headers={"Authorization": f"Bearer {token.reveal()}", "Content-Type": "application/json"},
        body=json.dumps({"event": delivery.event_id}),
    )


def confirm(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """The page of the link: the note title (GET) and the confirmation (POST)."""
    from .models import Note

    note = Note.objects.filter(pk=visit.record_id).first()
    if note is None:
        return HttpResponse(status=404)
    return PublicLinkPage(
        "example_notes/public_confirm.html",
        {"title": note.title, "confirmed": visit.method == "POST"},
    )


def verify(visit: PublicLinkVisit) -> HttpResponse | PublicLinkDocument | PublicLinkPage:
    """A permanent link (#1404): the document attached to the note, for whoever types its code.

    Without the code, the page asks for it; a wrong code gets the same page with 401.
    """
    from .models import Note

    note = Note.objects.filter(pk=visit.record_id).first()
    if note is None:
        return HttpResponse(status=404)
    code = visit.query.get("code")
    if code is not None and code == note.code and visit.has_document:
        return PublicLinkDocument()
    return PublicLinkPage(
        "example_notes/public_verify.html", {"refused": code is not None}, status=401 if code is not None else 200
    )


def kiosk(visit: PublicLinkVisit) -> HttpResponse | PublicLinkPage:
    """A permanent link that takes a form (#1453): a device left on asks for the note's code.

    The right code gets the note title; a wrong one, the same page with 401, which the core counts
    against the link's ``failure_limit``.
    """
    from .models import Note

    note = Note.objects.filter(pk=visit.record_id).first()
    if note is None:
        return HttpResponse(status=404)
    if visit.method != "POST":
        return PublicLinkPage("example_notes/public_kiosk.html", {"title": None, "refused": False})
    if visit.form.get("code") == note.code:
        return PublicLinkPage("example_notes/public_kiosk.html", {"title": note.title, "refused": False})
    return PublicLinkPage(
        "example_notes/public_kiosk.html",
        {"title": None, "refused": True, "last": visit.failures_left <= 1},
        status=401,
    )


def register() -> None:
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            PROCESS_JOB,
            process_provider,
            {"delivery_id": "uuid"},
            run_as="system",
            max_attempts=5,
            backoff=60.0,
            owner_app="example_notes",
        )
    )
    register_inbound_webhook("example_notes.provider", ProviderVerifier(), PROCESS_JOB)
    register_public_link("example_notes.confirm", confirm)
    register_public_link("example_notes.verify", verify)
    register_public_link("example_notes.kiosk", kiosk)
