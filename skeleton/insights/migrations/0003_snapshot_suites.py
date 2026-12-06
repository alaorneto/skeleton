# The suites on in each organization (#1151): the column and the record infrastructure again.

from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

BEFORE = {
    "scope": "global",
    "sensitive_fields": [],
    "lifecycle": "operational",
    "immutable_fields": ["subject_organization_id"],
    "guard_version": 2,
    "columns": [
        {"name": "sysid", "type": "UUIDField", "sensitive": False},
        {"name": "created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
        {"name": "subject_organization_id", "type": "UUIDField", "sensitive": False},
        {"name": "name", "type": "CharField", "sensitive": False},
        {"name": "slug", "type": "CharField", "sensitive": False},
        {"name": "is_active", "type": "BooleanField", "sensitive": False},
        {"name": "organization_created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "members_active", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "members_limit", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "external_people", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "service_accounts", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "apps_effective", "type": "JSONField", "sensitive": False},
        {"name": "bundle_code", "type": "CharField", "sensitive": False},
        {"name": "storage_bytes_used", "type": "BigIntegerField", "sensitive": False},
        {"name": "storage_quota_bytes", "type": "BigIntegerField", "sensitive": False},
        {"name": "storage_location_code", "type": "CharField", "sensitive": False},
        {"name": "billing", "type": "JSONField", "sensitive": False},
        {"name": "daily", "type": "JSONField", "sensitive": False},
        {"name": "app_metrics", "type": "JSONField", "sensitive": False},
        {"name": "refreshed_at", "type": "DateTimeField", "sensitive": False},
        {"name": "data_version", "type": "PositiveIntegerField", "sensitive": False},
    ],
}

AFTER = {
    "scope": "global",
    "sensitive_fields": [],
    "lifecycle": "operational",
    "immutable_fields": ["subject_organization_id"],
    "guard_version": 2,
    "columns": [
        {"name": "sysid", "type": "UUIDField", "sensitive": False},
        {"name": "created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
        {"name": "subject_organization_id", "type": "UUIDField", "sensitive": False},
        {"name": "name", "type": "CharField", "sensitive": False},
        {"name": "slug", "type": "CharField", "sensitive": False},
        {"name": "is_active", "type": "BooleanField", "sensitive": False},
        {"name": "organization_created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "members_active", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "members_limit", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "external_people", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "service_accounts", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "apps_effective", "type": "JSONField", "sensitive": False},
        {"name": "suites_active", "type": "JSONField", "sensitive": False},
        {"name": "bundle_code", "type": "CharField", "sensitive": False},
        {"name": "storage_bytes_used", "type": "BigIntegerField", "sensitive": False},
        {"name": "storage_quota_bytes", "type": "BigIntegerField", "sensitive": False},
        {"name": "storage_location_code", "type": "CharField", "sensitive": False},
        {"name": "billing", "type": "JSONField", "sensitive": False},
        {"name": "daily", "type": "JSONField", "sensitive": False},
        {"name": "app_metrics", "type": "JSONField", "sensitive": False},
        {"name": "refreshed_at", "type": "DateTimeField", "sensitive": False},
        {"name": "data_version", "type": "PositiveIntegerField", "sensitive": False},
    ],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_insights", "0002_upgrade_record_guards_v2"),
    ]

    operations = [
        migrations.AddField(
            model_name="organizationsnapshot",
            name="suites_active",
            field=models.JSONField(blank=True, default=list),
        ),
        InstallRecordInfrastructure("sk_insights", "organizationsnapshot", AFTER, replaces=BEFORE),
    ]
