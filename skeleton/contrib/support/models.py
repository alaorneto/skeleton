"""Tables of the support tickets: the ticket (the anchor) and its conversation (derived).

The ticket is a business record of the organization that opened it: it stays in the
organization's tables, with tenant isolation and audit like any other. The platform reads or
answers one only through ``skeleton.service_api.platform_support.in_organization`` (one
organization per transaction), and the core's global index keeps only what its queue lists.
"""

from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import OrganizationRecord, SecuredRecord

MAX_BODY = 20000


class Ticket(SecuredRecord):
    """One support ticket: who opened it (``owner``), what it is about and where its process stands.

    ``status`` and ``awaiting`` mirror the flow instance that drives the lifecycle, so the lists
    filter without reading the flow; only the app's services write them, always together with
    the flow step that changes them.
    """

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Aberto")
        IN_PROGRESS = "in_progress", gettext_lazy("Em atendimento")
        WAITING_REQUESTER = "waiting_requester", gettext_lazy("Aguardando a organização")
        RESOLVED = "resolved", gettext_lazy("Resolvido")
        CLOSED = "closed", gettext_lazy("Fechado")
        CANCELLED = "cancelled", gettext_lazy("Cancelado")

    class Priority(models.TextChoices):
        LOW = "low", gettext_lazy("Baixa")
        NORMAL = "normal", gettext_lazy("Normal")
        HIGH = "high", gettext_lazy("Alta")
        URGENT = "urgent", gettext_lazy("Urgente")

    class Awaiting(models.TextChoices):
        AGENT = "agent", gettext_lazy("Atendimento")
        REQUESTER = "requester", gettext_lazy("Quem abriu")
        NOBODY = "nobody", gettext_lazy("Ninguém")

    code = models.CharField(max_length=40, editable=False)
    queue = models.CharField(max_length=100)
    subject = models.CharField(max_length=200)
    body = models.TextField(validators=[MaxLengthValidator(MAX_BODY)])
    category = models.CharField(max_length=80, blank=True, default="")
    priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.OPEN)
    awaiting = models.CharField(max_length=16, choices=Awaiting.choices, default=Awaiting.AGENT)
    flow_instance = models.UUIDField(null=True, blank=True)
    last_activity_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    # The requester's key for a repeated opening (an unanswered request sent again): never shown.
    idempotency_key = models.CharField(max_length=200, blank=True, default="", editable=False)

    immutable_fields = ("code", "queue", "idempotency_key")

    class Meta(SecuredRecord.Meta):
        constraints = SecuredRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "code"),
                name="skeleton_support_ticket_code",
                violation_error_code="unique",
            ),
            models.UniqueConstraint(
                fields=("organization", "owner", "idempotency_key"),
                condition=~Q(idempotency_key=""),
                name="skeleton_support_ticket_idempotency",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("open", "in_progress", "waiting_requester", "resolved", "closed", "cancelled")),
                name="skeleton_support_ticket_status",
            ),
            models.CheckConstraint(
                condition=Q(awaiting__in=("agent", "requester", "nobody")),
                name="skeleton_support_ticket_awaiting",
            ),
        ]
        indexes = [
            models.Index(fields=("organization", "status", "-last_activity_at"), name="skeleton_support_ticket_list"),
        ]
        ordering = ("-last_activity_at", "sysid")

    def __str__(self) -> str:
        return f"{self.code} {self.subject}"


class TicketMessage(OrganizationRecord):
    """One message of a ticket's conversation, from the organization or from the platform.

    A derived table (``access_parent = ticket``): reading follows the ticket. Only this app's
    services write one, after deciding the side of the author (who opened, an agent of the queue,
    or the platform inside ``in_organization``); like a comment, answering needs to read the
    ticket, not to own it. Messages are never edited: every column is immutable.
    ``author`` is the ``sysid`` of who wrote it, a platform administrator included, who is not a
    member of the organization (hence a plain UUID and not a foreign key to a membership).
    """

    class Side(models.TextChoices):
        REQUESTER = "requester", gettext_lazy("Organização")
        PLATFORM = "platform", gettext_lazy("Plataforma")

    class Kind(models.TextChoices):
        MESSAGE = "message", gettext_lazy("Mensagem")
        RESOLUTION = "resolution", gettext_lazy("Solução")
        REOPENING = "reopening", gettext_lazy("Reabertura")
        CANCELLATION = "cancellation", gettext_lazy("Cancelamento")

    ticket = models.ForeignKey(Ticket, on_delete=models.PROTECT, related_name="messages")
    side = models.CharField(max_length=16, choices=Side.choices)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.MESSAGE)
    body = models.TextField(validators=[MaxLengthValidator(MAX_BODY)])
    author = models.UUIDField()

    immutable_fields = ("ticket", "side", "kind", "body", "author")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(side__in=("requester", "platform")), name="skeleton_support_message_side"
            ),
        ]
        ordering = ("created_at", "sysid")

    def __str__(self) -> str:
        return f"{self.ticket_id} {self.side}"
