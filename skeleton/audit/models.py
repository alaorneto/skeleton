from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy

from skeleton.common.models import SystemRecord


class AuditEvent(SystemRecord):
    class Operation(models.TextChoices):
        CREATE = "create", gettext_lazy("Criar")
        UPDATE = "update", gettext_lazy("Atualizar")
        SOFT_DELETE = "soft_delete", gettext_lazy("Excluir logicamente")
        RESTORE = "restore", gettext_lazy("Restaurar")
        HARD_DELETE = "hard_delete", gettext_lazy("Excluir fisicamente")

    organization_id = models.UUIDField(null=True, blank=True)
    table_name = models.CharField(max_length=255)
    model_label = models.CharField(max_length=255)
    record_sysid = models.UUIDField()
    record_revision = models.PositiveBigIntegerField()
    operation = models.CharField(max_length=16, choices=Operation.choices)
    actor_sysid = models.UUIDField(null=True, blank=True)
    request_id = models.UUIDField(null=True, blank=True)
    source = models.CharField(max_length=255)
    db_principal = models.CharField(max_length=255)
    changes = models.JSONField(default=dict)
    append_only = True

    class Meta(SystemRecord.Meta):
        ordering = ("-created_at", "sysid")
        indexes = [
            # Each index has a reader (#270). Organization log and platform log
            # (organization_id IS NULL), newest first.
            models.Index(fields=("organization_id", "created_at"), name="sk_audit_org_created"),
            # History of one record and the record filter of the log, newest first.
            models.Index(fields=("record_sysid", "created_at"), name="sk_audit_record_created"),
            # Investigation filters (#184): who did it and everything one request did.
            models.Index(fields=("organization_id", "actor_sysid", "created_at"), name="sk_audit_org_actor"),
            models.Index(fields=("request_id",), name="sk_audit_request"),
        ]
        constraints = SystemRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(deleted_at__isnull=True, deleted_by__isnull=True, revision=1),
                name="sk_audit_event_append_only_metadata",
            ),
            models.CheckConstraint(condition=Q(record_revision__gte=1), name="sk_audit_record_revision_positive"),
            models.CheckConstraint(
                condition=Q(operation__in=("create", "update", "soft_delete", "restore", "hard_delete")),
                name="sk_audit_event_operation",
            ),
        ]

    def clean(self) -> None:
        # organization_id is historical UUID metadata, not a tenant FK.
        models.Model.clean(self)
        if self.deleted_at is not None or self.deleted_by is not None or self.revision != 1:
            raise ValidationError("Audit events are append-only.")
