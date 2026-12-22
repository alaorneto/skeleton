"""The platform's view of the support tickets organizations address to it (#1283).

``SupportTicketIndex`` is an operational global table: one row per ticket that an organization
addressed to the platform through the support channel app, with only what the platform's queue
lists (code, title, status, who must act, dates). The ticket itself, its messages and the people
stay in the organization's tables, under its isolation: the platform reads them only inside
``PlatformSupportService.in_organization`` (reason ``platform:support``), one organization per
transaction. Rows are written only by ``skeleton.support.services.publish``, in the transaction of
the ticket's own write; never exposed in the gateway, the OpenAPI or the CSV.
"""

from django.db import models
from django.utils.translation import gettext_lazy

from skeleton.common.models import OperationalRecord

AWAITING_PLATFORM = "platform"
AWAITING_ORGANIZATION = "organization"
AWAITING_NOBODY = "nobody"


class SupportTicketIndex(OperationalRecord):
    AWAITING_CHOICES = (
        (AWAITING_PLATFORM, gettext_lazy("Plataforma")),
        (AWAITING_ORGANIZATION, gettext_lazy("Organização")),
        (AWAITING_NOBODY, gettext_lazy("Ninguém")),
    )

    subject_organization = models.ForeignKey("sk_tenancy.Organization", on_delete=models.PROTECT, related_name="+")
    app_label = models.CharField(max_length=100)
    ticket_id = models.UUIDField()
    code = models.CharField(max_length=40)
    title = models.CharField(max_length=200)
    status = models.CharField(max_length=40)
    priority = models.CharField(max_length=40, blank=True, default="")
    category = models.CharField(max_length=80, blank=True, default="")
    awaiting = models.CharField(max_length=16, choices=AWAITING_CHOICES)
    # When ``awaiting`` took its current value (#1491): how long the other side has waited. Empty on
    # the lines written before the column; their last activity stands in for it.
    awaiting_since = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField()
    last_activity_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("subject_organization_id", "app_label", "ticket_id", "opened_at")

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("app_label", "ticket_id"),
                name="sk_support_ticketindex_unique",
                violation_error_code="unique",
            ),
        ]
        indexes = [
            models.Index(fields=("awaiting", "-last_activity_at"), name="sk_support_index_queue"),
        ]

    def __str__(self):
        return f"{self.code} ({self.status})"
