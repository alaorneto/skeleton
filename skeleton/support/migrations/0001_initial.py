import uuid

import django.db.models.deletion
import django.db.models.manager
import django.utils.timezone
from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("sk_tenancy", "0022_invitation_name"),
    ]

    operations = [
        migrations.CreateModel(
            name="SupportTicketIndex",
            fields=[
                ("sysid", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("app_label", models.CharField(max_length=100)),
                ("ticket_id", models.UUIDField()),
                ("code", models.CharField(max_length=40)),
                ("title", models.CharField(max_length=200)),
                ("status", models.CharField(max_length=40)),
                ("priority", models.CharField(blank=True, default="", max_length=40)),
                ("category", models.CharField(blank=True, default="", max_length=80)),
                (
                    "awaiting",
                    models.CharField(
                        choices=[("platform", "Plataforma"), ("organization", "Organização"), ("nobody", "Ninguém")],
                        max_length=16,
                    ),
                ),
                ("opened_at", models.DateTimeField()),
                ("last_activity_at", models.DateTimeField()),
                ("closed_at", models.DateTimeField(blank=True, null=True)),
                (
                    "subject_organization",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, related_name="+", to="sk_tenancy.organization"
                    ),
                ),
            ],
            options={
                "abstract": False,
                "base_manager_name": "all_objects",
                "default_manager_name": "objects",
                "indexes": [models.Index(fields=["awaiting", "-last_activity_at"], name="sk_support_index_queue")],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("app_label", "ticket_id"),
                        name="sk_support_ticketindex_unique",
                        violation_error_code="unique",
                    )
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("all_objects", django.db.models.manager.Manager()),
            ],
        ),
        InstallRecordInfrastructure(
            "sk_support",
            "supportticketindex",
            {
                "columns": [
                    {"name": "sysid", "sensitive": False, "type": "UUIDField"},
                    {"name": "created_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "updated_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "subject_organization_id", "sensitive": False, "type": "UUIDField"},
                    {"name": "app_label", "sensitive": False, "type": "CharField"},
                    {"name": "ticket_id", "sensitive": False, "type": "UUIDField"},
                    {"name": "code", "sensitive": False, "type": "CharField"},
                    {"name": "title", "sensitive": False, "type": "CharField"},
                    {"name": "status", "sensitive": False, "type": "CharField"},
                    {"name": "priority", "sensitive": False, "type": "CharField"},
                    {"name": "category", "sensitive": False, "type": "CharField"},
                    {"name": "awaiting", "sensitive": False, "type": "CharField"},
                    {"name": "opened_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "last_activity_at", "sensitive": False, "type": "DateTimeField"},
                    {"name": "closed_at", "sensitive": False, "type": "DateTimeField"},
                ],
                "immutable_fields": ["subject_organization_id", "app_label", "ticket_id", "opened_at"],
                "guard_version": 2,
                "lifecycle": "operational",
                "scope": "global",
                "sensitive_fields": [],
            },
        ),
    ]
