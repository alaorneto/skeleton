from django.db import models
from django.utils.translation import gettext_lazy

from skeleton.common.models import OperationalRecord


class AppMail(OperationalRecord):
    """One email an app sends through ``MailService`` (#1205), until it is delivered or given up.

    Idempotent by ``(organization, app_label, idempotency_key)``. The address and the content live
    here only while the message waits: they are blanked when it is sent or fails for good, and the
    row (kept for the idempotency) is removed by the retention job. Operational state: no audit,
    and the job payload carries only identifiers, so the address never reaches a log, an event or
    the audit.
    """

    class State(models.TextChoices):
        PENDING = "pending", gettext_lazy("Na fila")
        SENT = "sent", gettext_lazy("Enviado")
        FAILED = "failed", gettext_lazy("Falhou")

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_integrations_app_mail_records"
    )
    app_label = models.CharField(max_length=100)
    idempotency_key = models.CharField(max_length=200)
    content_digest = models.CharField(max_length=64)
    recipient = models.CharField(max_length=254, blank=True, default="")
    subject = models.CharField(max_length=200, blank=True, default="")
    text = models.TextField(blank=True, default="")
    html = models.TextField(blank=True, default="")
    state = models.CharField(max_length=16, choices=State.choices, default=State.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    error_code = models.CharField(max_length=64, blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("app_label", "idempotency_key", "content_digest")

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "sysid"),
                name="sk_integrations_appmail_org_sysid",
                violation_error_code="unique",
            ),
            models.UniqueConstraint(
                fields=("organization", "app_label", "idempotency_key"),
                name="sk_integrations_appmail_key",
                violation_error_code="unique",
            ),
        ]
        indexes = [models.Index(fields=("created_at",), name="sk_int_appmail_created")]

    def __str__(self):
        return f"{self.app_label}:{self.sysid}"
