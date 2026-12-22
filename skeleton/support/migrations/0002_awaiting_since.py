from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):
    dependencies = [("sk_support", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="supportticketindex",
            name="awaiting_since",
            field=models.DateTimeField(blank=True, null=True),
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
                    {"name": "awaiting_since", "sensitive": False, "type": "DateTimeField"},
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
