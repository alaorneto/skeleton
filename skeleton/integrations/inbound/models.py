from django.db import models

from skeleton.common.crypto import EncryptedTextField
from skeleton.common.models import OperationalRecord

# The bodies use the keyring of the app secrets: both are what a provider sends or shares with one app.
APP_SECRET_KEYS = "APP_SECRET_ENCRYPTION_KEYS"  # noqa: S105 - the name of a keyring setting


class InboundDelivery(OperationalRecord):
    """One verified call of a provider to an inbound webhook of an app (#1203).

    Recorded once per ``(organization, app, code, provider event id)``: a provider that repeats
    the call gets 200 and no new job. ``body`` is the request body in base64, encrypted with
    ``APP_SECRET_ENCRYPTION_KEYS`` and blanked after ``SKELETON_INBOUND_WEBHOOK_BODY_HOURS``; the
    row itself, which keeps the idempotency, is removed by the retention job after
    ``SKELETON_INBOUND_WEBHOOK_RETENTION_DAYS``. Operational state: no audit, no revision.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_integrations_inbound_records"
    )
    app_label = models.CharField(max_length=100)
    code = models.CharField(max_length=40)
    provider_event_id = models.CharField(max_length=200)
    event_type = models.CharField(max_length=100, blank=True, default="")
    content_type = models.CharField(max_length=100, blank=True, default="")
    body = EncryptedTextField(keyring=APP_SECRET_KEYS, blank=True, default="")
    body_digest = models.CharField(max_length=64)
    body_purged_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = (
        "app_label",
        "code",
        "provider_event_id",
        "event_type",
        "content_type",
        "body_digest",
    )

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "sysid"),
                name="sk_integrations_inbound_org_sysid",
                violation_error_code="unique",
            ),
            models.UniqueConstraint(
                fields=("organization", "app_label", "code", "provider_event_id"),
                name="sk_integrations_inbound_event",
                violation_error_code="unique",
            ),
        ]
        indexes = [models.Index(fields=("created_at",), name="sk_int_inbound_created")]

    def __str__(self):
        return f"{self.app_label}.{self.code}"
