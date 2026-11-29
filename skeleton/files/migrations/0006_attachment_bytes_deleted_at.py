"""``Attachment.bytes_deleted_at`` (#903): a purged tombstone whose bytes are gone is not looked up again."""

from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

_COLUMNS = [
    {"name": "sysid", "type": "UUIDField", "sensitive": False},
    {"name": "created_at", "type": "DateTimeField", "sensitive": False},
    {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
    {"name": "created_by", "type": "UUIDField", "sensitive": False},
    {"name": "updated_by", "type": "UUIDField", "sensitive": False},
    {"name": "deleted_by", "type": "UUIDField", "sensitive": False},
    {"name": "deleted_at", "type": "DateTimeField", "sensitive": False},
    {"name": "revision", "type": "PositiveBigIntegerField", "sensitive": False},
    {"name": "organization_id", "type": "UUIDField", "sensitive": False},
    {"name": "target_table_id", "type": "UUIDField", "sensitive": False},
    {"name": "target_sysid", "type": "UUIDField", "sensitive": False},
    {"name": "filename", "type": "CharField", "sensitive": False},
    {"name": "content_type", "type": "CharField", "sensitive": False},
    {"name": "size", "type": "PositiveBigIntegerField", "sensitive": False},
    {"name": "sha256", "type": "CharField", "sensitive": False},
    {"name": "storage_key", "type": "CharField", "sensitive": True},
    {"name": "state", "type": "CharField", "sensitive": False},
    {"name": "scanned_at", "type": "DateTimeField", "sensitive": False},
    {"name": "scan_result_code", "type": "CharField", "sensitive": False},
]

_OLD_SPEC = {
    "scope": "organization",
    "sensitive_fields": ["storage_key"],
    "immutable_fields": ["target_table_id", "target_sysid", "filename", "content_type", "size", "sha256", "storage_key"],
    "guard_version": 2,
    "columns": _COLUMNS,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "columns": [*_COLUMNS, {"name": "bytes_deleted_at", "type": "DateTimeField", "sensitive": False}],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_files", "0005_upgrade_record_guards_v2"),
    ]

    operations = [
        migrations.AddField(
            model_name="attachment",
            name="bytes_deleted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        InstallRecordInfrastructure("sk_files", "attachment", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
