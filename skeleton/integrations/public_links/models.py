from django.db import models

from skeleton.common.models import OrganizationRecord


class PublicLink(OrganizationRecord):
    """A single-use (or few-use) link an app sends to someone without an account (#1204).

    ``/l/<organization>/<token>/`` opens one record of the app for one purpose (``scope``): confirm
    an appointment, sign a form. Only the SHA-256 of the token is stored; the text is returned once
    by ``PublicLinkService.issue``. Issuance, each use and the revocation are audited as changes of
    this row. Written only by ``skeleton.integrations.public_links.services``.
    """

    app_label = models.CharField(max_length=100)
    scope = models.CharField(max_length=40)
    table_key = models.CharField(max_length=128)
    record_id = models.UUIDField()
    token_digest = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    max_uses = models.PositiveSmallIntegerField(default=1)
    uses = models.PositiveSmallIntegerField(default=0)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("app_label", "scope", "table_key", "record_id", "token_digest", "expires_at", "max_uses")

    class Meta(OrganizationRecord.Meta):
        indexes = [
            models.Index(fields=("organization", "app_label", "table_key", "record_id"), name="sk_int_plink_record")
        ]

    def __str__(self):
        return f"{self.app_label}.{self.scope}"
