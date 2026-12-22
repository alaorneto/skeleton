from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):
    dependencies = [("sk_transfer", "0003_stage_job_id")]

    operations = [
        migrations.AddField(
            model_name="transferjob", name="created_count", field=models.PositiveIntegerField(default=0, db_default=0)
        ),
        migrations.AddField(
            model_name="transferjob", name="updated_count", field=models.PositiveIntegerField(default=0, db_default=0)
        ),
        InstallRecordInfrastructure(
            "sk_transfer",
            "transferjob",
            {
                "scope": "organization",
                "sensitive_fields": ["file_key", "report_key"],
                "lifecycle": "operational",
                "immutable_fields": ["requester_id", "kind", "table_key"],
                "columns": [
                    {"name": "sysid", "type": "UUIDField", "sensitive": False},
                    {"name": "created_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "organization_id", "type": "UUIDField", "sensitive": False},
                    {"name": "requester_id", "type": "UUIDField", "sensitive": False},
                    {"name": "kind", "type": "CharField", "sensitive": False},
                    {"name": "table_key", "type": "CharField", "sensitive": False},
                    {"name": "filters", "type": "JSONField", "sensitive": False},
                    {"name": "state", "type": "CharField", "sensitive": False},
                    {"name": "row_count", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "error_count", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "created_count", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "updated_count", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "error_code", "type": "CharField", "sensitive": False},
                    {"name": "file_key", "type": "CharField", "sensitive": True},
                    {"name": "report_key", "type": "CharField", "sensitive": True},
                    {"name": "filename", "type": "CharField", "sensitive": False},
                    {"name": "expires_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "stage_job_id", "type": "UUIDField", "sensitive": False},
                ],
                "guard_version": 2,
            },
        ),
    ]
