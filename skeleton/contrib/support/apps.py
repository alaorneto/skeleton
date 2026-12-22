from django.apps import AppConfig
from django.utils.translation import gettext_lazy


class SupportConfig(AppConfig):
    name = "skeleton.contrib.support"
    label = "skeleton_support"
    verbose_name = gettext_lazy("Chamados")
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from pathlib import Path

        from skeleton.system.app_registry import AppManifest, register_app

        register_app(AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self))
        register_tables()
        from . import checks  # noqa: F401 - registers the system checks
        from .registration import register

        register()


def register_tables() -> None:
    from skeleton.system.record_operations import RecordOperations, register_record_operations
    from skeleton.system.registry import TableSpec, register
    from skeleton.web.vocabulary import register_marker, register_status

    from .models import Ticket, TicketMessage

    register(
        TableSpec(
            model=Ticket,
            description=gettext_lazy(
                "Chamados de suporte: à plataforma ou às filas de atendimento das apps da organização."
            ),
            label=gettext_lazy("Chamados"),
            scope="organization",
            read_fields=(
                "code",
                "queue",
                "subject",
                "category",
                "priority",
                "status",
                "awaiting",
                "last_activity_at",
                "resolved_at",
                "closed_at",
                "owner",
                "visibility",
            ),
            # Opening, answering and the lifecycle go only through the app's services (the flow,
            # the code and the platform's index change together).
            write_fields=(),
            sensitive_fields=("body",),
            expose_api=True,
        )
    )
    # A generic create, edit, delete or restore would skip the flow: every one is refused.
    register_record_operations("skeleton_support.ticket", RecordOperations())
    register(
        TableSpec(
            model=TicketMessage,
            description=gettext_lazy("Mensagens da conversa de um chamado; a leitura segue a do chamado."),
            label=gettext_lazy("Mensagens de chamados"),
            scope="organization",
            read_fields=("ticket", "side", "kind", "author"),
            write_fields=(),
            sensitive_fields=("body",),
            expose_api=False,
            access_parent="ticket",
        )
    )
    labels = dict(Ticket.Status.choices)
    register_status(
        "skeleton_support.ticket",
        {
            "open": (labels["open"], "warning"),
            "in_progress": (labels["in_progress"], "brand"),
            "waiting_requester": (labels["waiting_requester"], "warning"),
            # The same situations for who opened the ticket (#1491): whose turn it is.
            "waiting_you": (gettext_lazy("Aguardando você"), "warning"),
            "waiting_support": (gettext_lazy("Aguardando suporte"), "brand"),
            "resolved": (labels["resolved"], "success"),
            "closed": (labels["closed"], "neutral"),
            "cancelled": (labels["cancelled"], "neutral"),
        },
    )
    priorities = dict(Ticket.Priority.choices)
    register_marker(
        "skeleton_support.priority",
        {
            "low": (priorities["low"], "neutral"),
            "normal": (priorities["normal"], "neutral"),
            "high": (priorities["high"], "warning"),
            "urgent": (priorities["urgent"], "danger"),
        },
    )
