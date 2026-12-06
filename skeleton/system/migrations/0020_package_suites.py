# Packages that cite installed suites (#1142): the column and the record infrastructure again.

from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

BEFORE = {
    "scope": "global",
    "sensitive_fields": [],
    "immutable_fields": ["code", "kind"],
    "guard_version": 2,
    "columns": [
        {"name": "sysid", "type": "UUIDField", "sensitive": False},
        {"name": "created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
        {"name": "created_by", "type": "UUIDField", "sensitive": False},
        {"name": "updated_by", "type": "UUIDField", "sensitive": False},
        {"name": "deleted_by", "type": "UUIDField", "sensitive": False},
        {"name": "deleted_at", "type": "DateTimeField", "sensitive": False},
        {"name": "revision", "type": "PositiveBigIntegerField", "sensitive": False},
        {"name": "code", "type": "SlugField", "sensitive": False},
        {"name": "kind", "type": "CharField", "sensitive": False},
        {"name": "label", "type": "CharField", "sensitive": False},
        {"name": "description", "type": "TextField", "sensitive": False},
        {"name": "apps", "type": "JSONField", "sensitive": False},
        {"name": "position", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "included_members", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "included_storage_bytes", "type": "PositiveBigIntegerField", "sensitive": False},
        {"name": "is_default", "type": "BooleanField", "sensitive": False},
        {"name": "signup_visible", "type": "BooleanField", "sensitive": False},
        {"name": "is_active", "type": "BooleanField", "sensitive": False},
    ],
}
AFTER = {
    "scope": "global",
    "sensitive_fields": [],
    "immutable_fields": ["code", "kind"],
    "guard_version": 2,
    "columns": [
        {"name": "sysid", "type": "UUIDField", "sensitive": False},
        {"name": "created_at", "type": "DateTimeField", "sensitive": False},
        {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
        {"name": "created_by", "type": "UUIDField", "sensitive": False},
        {"name": "updated_by", "type": "UUIDField", "sensitive": False},
        {"name": "deleted_by", "type": "UUIDField", "sensitive": False},
        {"name": "deleted_at", "type": "DateTimeField", "sensitive": False},
        {"name": "revision", "type": "PositiveBigIntegerField", "sensitive": False},
        {"name": "code", "type": "SlugField", "sensitive": False},
        {"name": "kind", "type": "CharField", "sensitive": False},
        {"name": "label", "type": "CharField", "sensitive": False},
        {"name": "description", "type": "TextField", "sensitive": False},
        {"name": "apps", "type": "JSONField", "sensitive": False},
        {"name": "suites", "type": "JSONField", "sensitive": False},
        {"name": "position", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "included_members", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "included_storage_bytes", "type": "PositiveBigIntegerField", "sensitive": False},
        {"name": "is_default", "type": "BooleanField", "sensitive": False},
        {"name": "signup_visible", "type": "BooleanField", "sensitive": False},
        {"name": "is_active", "type": "BooleanField", "sensitive": False},
    ],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_system", "0019_suite_configuration"),
    ]

    operations = [
        migrations.AddField(
            model_name="appbundle",
            name="suites",
            field=models.JSONField(blank=True, default=list),
        ),
        InstallRecordInfrastructure("sk_system", "appbundle", AFTER, replaces=BEFORE),
    ]
