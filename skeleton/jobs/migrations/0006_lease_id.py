from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):
    dependencies = [("sk_jobs", "0005_upgrade_record_guards_v2")]

    operations = [
        migrations.AddField(model_name="job", name="lease_id", field=models.UUIDField(null=True, editable=False)),
        InstallRecordInfrastructure(
            "sk_jobs",
            "job",
            {
                "scope": "global",
                "sensitive_fields": [],
                "lifecycle": "operational",
                "immutable_fields": ["job_type", "job_organization_id", "actor_id", "payload", "idempotency_key"],
                "columns": [
                    {"name": "sysid", "type": "UUIDField", "sensitive": False},
                    {"name": "created_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "job_type", "type": "CharField", "sensitive": False},
                    {"name": "queue", "type": "CharField", "sensitive": False},
                    {"name": "job_organization_id", "type": "UUIDField", "sensitive": False},
                    {"name": "actor_id", "type": "UUIDField", "sensitive": False},
                    {"name": "payload", "type": "JSONField", "sensitive": False},
                    {"name": "state", "type": "CharField", "sensitive": False},
                    {"name": "attempts", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "max_attempts", "type": "PositiveIntegerField", "sensitive": False},
                    {"name": "run_after", "type": "DateTimeField", "sensitive": False},
                    {"name": "locked_by", "type": "CharField", "sensitive": False},
                    {"name": "locked_until", "type": "DateTimeField", "sensitive": False},
                    {"name": "last_error_class", "type": "CharField", "sensitive": False},
                    {"name": "last_error_code", "type": "CharField", "sensitive": False},
                    {"name": "idempotency_key", "type": "CharField", "sensitive": False},
                    {"name": "finished_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "lease_id", "type": "UUIDField", "sensitive": False},
                ],
                "tenant_column": "job_organization_id",
                "guard_version": 2,
            },
        ),
    ]
