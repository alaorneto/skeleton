"""What the support tickets register in the core (#1285).

- the platform queue, its numbering sequence and the two ticket flows;
- the support channel of the platform (``register_support_channel``) and its platform screen;
- the notification type of the requester and the agents, and the two domain events;
- the slot ``skeleton_support.ticket_panels`` (below a ticket) for other apps;
- "Abrir chamado" and "Meus chamados" in the help center's slot ``skeleton_helpcenter.help_actions``,
  by the slot's name only: inert while the help center is not effective, gone with this app.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy

LABEL = "skeleton_support"
TABLE = f"{LABEL}.ticket"
TICKET_UPDATED = f"{LABEL}.ticket_updated"
TICKET_OPENED_EVENT = f"{LABEL}.ticket_opened"
TICKET_CHANGED_EVENT = f"{LABEL}.ticket_changed"
TICKET_PANELS = f"{LABEL}.ticket_panels"
HELP_ACTIONS = "skeleton_helpcenter.help_actions"
SCREEN_ID = "queue"
EVENT_FIELDS = ("code", "queue", "status", "awaiting")


def _may_open_any(*, actor: Any, **subject: Any) -> bool:
    """Show "Abrir chamado" only to whoever may open a ticket in some queue here."""
    from .service_api import SupportService

    return bool(SupportService().queues(actor=actor))


def _contributions() -> tuple[Any, ...]:
    from skeleton.system.slots import SlotContribution

    return (
        SlotContribution(
            slot=HELP_ACTIONS,
            name=f"{LABEL}.open_ticket",
            owner_app=LABEL,
            label=gettext_lazy("Abrir chamado"),
            order=10,
            url_name=f"{LABEL}:new",
            visible=_may_open_any,
        ),
        SlotContribution(
            slot=HELP_ACTIONS,
            name=f"{LABEL}.my_tickets",
            owner_app=LABEL,
            label=gettext_lazy("Meus chamados"),
            order=20,
            url_name=f"{LABEL}:home",
            table_key=TABLE,
            action="read",
        ),
    )


def register() -> None:
    from skeleton.events.registry import EventType, register_event_type
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type
    from skeleton.service_api.platform_support import SupportChannel, register_support_channel
    from skeleton.system.administration import register_admin_handler
    from skeleton.system.slots import Slot, contribute, declare_slot

    from . import flows, platform_views
    from .queues import register_platform_queue

    register_platform_queue()
    flows.register()
    register_notification_type(
        NotificationType(
            TICKET_UPDATED,
            gettext_lazy("Chamado atualizado"),
            payload_fields=("code", "status"),
            target_table_key=TABLE,
            owner_app=LABEL,
            context="app",
            default_channels=("in_app", "email"),
            description=gettext_lazy("Quando um chamado seu, ou da sua fila de atendimento, muda"),
            fields=(
                NotificationField("code", gettext_lazy("Código do chamado")),
                NotificationField("status", gettext_lazy("Situação")),
            ),
            title=gettext_lazy("Chamado {code}: {status}"),
            body=gettext_lazy("Abra o chamado para ver a conversa."),
        )
    )
    for code, label in (
        (TICKET_OPENED_EVENT, gettext_lazy("Chamado aberto")),
        (TICKET_CHANGED_EVENT, gettext_lazy("Chamado alterado")),
    ):
        register_event_type(
            EventType(code, TABLE, payload_fields=EVENT_FIELDS, webhook=True, owner_app=LABEL, label=label)
        )
    register_support_channel(SupportChannel(owner_app=LABEL, screen_id=SCREEN_ID, new_url_name=f"{LABEL}:new"))
    register_admin_handler(LABEL, SCREEN_ID, platform_views.queue)
    declare_slot(
        Slot(
            name=TICKET_PANELS,
            owner_app=LABEL,
            kind="panel",
            subject=("ticket_id",),
            label=gettext_lazy("Painéis do chamado"),
            description=gettext_lazy("Quadros abaixo da conversa de um chamado, como o pedido ou o contrato dele."),
            limit=4,
        )
    )
    for contribution in _contributions():
        contribute(contribution)
