"""Inbound webhooks of apps (#1203): a provider calls the app, the core verifies, records and enqueues.

The app declares each webhook in ``runtime.inbound_webhooks`` and registers it in ``ready()``::

    register_inbound_webhook("notes.provider", ProviderVerifier(), "notes.process_provider")

The provider calls ``POST /hooks/<organization>/<app_label>/<code>/`` (no session, no CSRF). The core
answers 404 for an undeclared webhook, an unknown organization or a disabled app, 413 above
256 KB (or ``max_body_bytes``) and 429 above the rate limit; it then opens ``system_context`` of the organization and calls
``verifier.verify(request)``. ``InboundRejected`` answers 401 and nothing is written. A verified call
is recorded once per provider event id (a repeat answers 200 and enqueues nothing) with its body
encrypted for a short time, and the app's job (``run_as="system"``, owned by the app) gets
``{"delivery_id": "<uuid>"}`` and reads the body with ``InboundWebhookService().delivery``.
A ``GET`` is a subscription challenge: ``verifier.challenge(request)`` returns the text to answer,
or ``None`` for 404.

The verifier may read the app's secrets (``AppSecretService().get``): it runs in system context.
It never logs the body, a header or a secret.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import ContextRequired, Forbidden, NotFound


class InboundRejected(Exception):  # noqa: N818 - the public name of a refusal, like WebhookRejected
    """Raised by a verifier: bad signature, stale timestamp or malformed body (answered 401, nothing written).

    ``code`` is a short stable reason for the log; it never carries the body or a secret.
    """

    def __init__(self, code: str = "invalid_signature") -> None:
        self.code = code[:64]
        super().__init__(self.code)


@dataclass(frozen=True)
class InboundRequest:
    """What the verifier sees of the provider's call: never a session nor a member."""

    organization_id: UUID
    method: str
    headers: dict[str, str]  # Lowercase names.
    query: dict[str, str]
    body: bytes
    received_at: datetime

    def header(self, name: str) -> str:
        return self.headers.get(name.lower(), "")

    def json(self) -> Any:
        return json.loads(self.body or b"null")


@dataclass(frozen=True)
class InboundEvent:
    """A verified call: the provider's own event id (idempotency) and an optional type."""

    event_id: str
    event_type: str = ""


def register_inbound_webhook(code: str, verifier: Any, handler_job: str, *, max_body_bytes: int = 256 * 1024) -> None:
    """Bind ``"<app_label>.<code>"`` (declared in ``runtime.inbound_webhooks``) to its verifier and job.

    ``verifier`` has ``verify(request: InboundRequest) -> InboundEvent`` (raising ``InboundRejected``)
    and, for providers that confirm the URL with a GET, ``challenge(request) -> str | None``.
    ``handler_job`` is a job of the same app, ``run_as="system"``, with payload ``{"delivery_id": "uuid"}``.
    ``max_body_bytes`` (since 0.41.0, #1495) is the largest call the webhook takes, up to 10 MiB, for a
    provider that sends a document; keep the default for a provider that only sends notices.
    Call it in the app's ``AppConfig.ready()``; ``skeleton.E067`` checks the pairing.
    """
    from skeleton.integrations.inbound.registry import register

    register(code, verifier, handler_job, max_body_bytes)


@dataclass(frozen=True, slots=True)
class InboundDeliveryData:
    """One accepted call, for the app's job; ``body_base64`` is empty after the body was purged."""

    sysid: UUID
    code: str
    event_id: str
    event_type: str
    content_type: str
    received_at: datetime
    body_base64: str
    body_purged: bool

    def content(self) -> bytes:
        return base64.b64decode(self.body_base64)

    def text(self) -> str:
        return self.content().decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content() or b"null")


class InboundWebhookService(ServiceAPI):
    """The deliveries the calling app's inbound webhooks accepted."""

    @service_method(read_only=True, since="0.22.0", allow_system=True)
    def delivery(self, *, actor: AbstractBaseUser | None, delivery_id: UUID) -> InboundDeliveryData:
        """One delivery of an inbound webhook of the calling app in the current organization.

        Autorização: só a app dona do webhook, em ``system_context`` da organização (o job
        registrado em ``register_inbound_webhook``); ``actor=None``.
        Erros: ContextRequired fora de ``system_context`` com organização; Forbidden
        ``caller_not_app`` fora de uma app; InvalidInput para identificador inválido; NotFound para
        entrega inexistente, de outra organização ou de outra app.
        Efeitos: nenhum; o corpo some depois do prazo curto de retenção (``body_purged``).
        """
        from skeleton.integrations.inbound.models import InboundDelivery
        from skeleton.tenancy.context import current_context

        from .applications import calling_app_label
        from .dto import as_uuid

        context = current_context()
        if not context.system or context.organization_id is None:
            raise ContextRequired(gettext("Entregas de webhook são lidas em system_context de uma organização."))
        caller = calling_app_label()
        if caller is None:
            raise Forbidden(gettext("Só uma app registrada lê as próprias entregas."), code="caller_not_app")
        sysid = as_uuid(delivery_id, field="delivery_id")
        row = InboundDelivery.objects.filter(pk=sysid, app_label=caller).first()
        if row is None:
            raise NotFound()
        stored = row.body.reveal() if row.body else ""
        return InboundDeliveryData(
            sysid=row.pk,
            code=row.code,
            event_id=row.provider_event_id,
            event_type=row.event_type,
            content_type=row.content_type,
            received_at=row.created_at,
            body_base64=stored,
            body_purged=row.body_purged_at is not None,
        )
