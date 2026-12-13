"""The platform notice of a support ticket (#1283): only identifiers and the ticket's code."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy

SUPPORT_TICKET = "platform.support_ticket"


def _open_url(user: Any, row: Any) -> str | None:
    from skeleton.accounts.platform import is_platform_admin

    from .channel import ticket_url

    organization, ticket = row.payload.get("organization"), row.payload.get("ticket")
    if not is_platform_admin(user) or not organization or not ticket:
        return None
    return ticket_url(organization, ticket)


def register_support_notifications() -> None:
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type

    register_notification_type(
        NotificationType(
            SUPPORT_TICKET,
            gettext_lazy("Chamados de suporte"),
            payload_fields=("code", "organization", "ticket"),
            fields=(NotificationField("code", gettext_lazy("Código do chamado")),),
            default_channels=("in_app", "email"),
            owner_app="sk_support",
            description=gettext_lazy("Quando uma organização abre um chamado ou responde à plataforma"),
            title=gettext_lazy("O chamado {code} aguarda a plataforma"),
            body=gettext_lazy("Abra o chamado para responder à organização."),
            open_url=_open_url,
            context="platform",
            audience="platform",
        )
    )
