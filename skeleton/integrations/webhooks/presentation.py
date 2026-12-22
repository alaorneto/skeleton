"""What people read on the webhook pages (#1489): events, answers and situations in words, never codes."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext

from .log import PING_EVENT

# Resending is offered only for what did not arrive; the service itself accepts any delivery.
RESENDABLE_STATES = frozenset({"failed", "unauthorized", "skipped"})
_NO_CALL = {
    "record_unreadable": lambda: gettext("Não enviada: a conta de serviço não pode ler o registro"),
    "endpoint_unavailable": lambda: gettext("Não enviada: o webhook estava desligado"),
    "abandoned": lambda: gettext("Interrompida antes de terminar"),
    "blocked_address": lambda: gettext("Endereço interno, recusado por segurança"),
    "invalid_url": lambda: gettext("Endereço inválido"),
    "unresolvable": lambda: gettext("Endereço não encontrado"),
}


def event_labels() -> dict[str, str]:
    """``{code: words}`` of every registered event, read from the code and never from the database."""
    from skeleton.events.registry import all_event_types

    labels = {event_type.code: str(event_type.label or event_type.code) for event_type in all_event_types()}
    labels[PING_EVENT] = gettext("Teste")
    return labels


def answer(delivery: Any) -> str:
    """The receiver's answer in words: "503, fora do ar", "Sem resposta" or "200, recebida"."""
    status = delivery.status_code
    if status is None:
        if delivery.error_code in _NO_CALL:
            return _NO_CALL[delivery.error_code]()
        return gettext("Sem resposta") if delivery.error_code or delivery.attempts else ""
    if 200 <= status < 300:
        words = gettext("recebida")
    elif status in (401, 403):
        words = gettext("acesso recusado")
    elif status in (404, 410):
        words = gettext("endereço não encontrado")
    elif status == 429:
        words = gettext("envios demais")
    elif status in (502, 503, 504):
        words = gettext("fora do ar")
    elif status >= 500:
        words = gettext("erro no sistema de destino")
    else:
        words = gettext("recusada")
    return f"{status}, {words}"


def delivery_rows(deliveries: Any) -> list[dict[str, Any]]:
    labels = event_labels()
    return [
        {
            "delivery": delivery,
            "event": labels.get(delivery.event_type, delivery.event_type),
            "answer": answer(delivery),
            "resendable": delivery.state in RESENDABLE_STATES,
        }
        for delivery in deliveries
    ]


def situation(endpoint: Any, failures: int | None) -> str:
    """The code of the ``webhooks`` badge: off, failing (its last attempts did not arrive) or active."""
    if not endpoint.is_enabled:
        return "off"
    return "failing" if failures else "active"


def endpoints_with_health() -> Any:
    """Every endpoint of the organization with its last delivery and failures, in one query."""
    from django.db.models import OuterRef, Subquery

    from .models import WebhookDelivery, WebhookEndpoint, WebhookEndpointHealth

    last = WebhookDelivery.objects.filter(endpoint=OuterRef("pk")).order_by("-created_at").values("created_at")[:1]
    failures = WebhookEndpointHealth.objects.filter(endpoint=OuterRef("pk")).values("consecutive_failures")[:1]
    return (
        WebhookEndpoint.objects.select_related("principal")
        .annotate(last_delivery_at=Subquery(last), failures=Subquery(failures))
        .order_by("name", "sysid")
    )
