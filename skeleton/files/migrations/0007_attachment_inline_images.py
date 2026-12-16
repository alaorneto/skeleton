"""Images of formatted text as attachments (#1372): purpose, size and the deadline of a provisional one.

``purpose``, ``width`` and ``height`` are frozen with the identity of the attachment; the deadline
of a provisional image is cleared once, when the record that cites it is saved (#1373).
"""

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
    {"name": "bytes_deleted_at", "type": "DateTimeField", "sensitive": False},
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
    "immutable_fields": [*_OLD_SPEC["immutable_fields"], "purpose", "width", "height"],
    "columns": [
        *_COLUMNS,
        {"name": "purpose", "type": "CharField", "sensitive": False},
        {"name": "width", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "height", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "provisional_until", "type": "DateTimeField", "sensitive": False},
    ],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_files", "0006_attachment_bytes_deleted_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="attachment",
            name="purpose",
            field=models.CharField(
                choices=[("attachment", "Anexo"), ("inline_image", "Imagem do texto")],
                default="attachment",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="attachment",
            name="width",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="attachment",
            name="height",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="attachment",
            name="provisional_until",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="attachment",
            index=models.Index(
                condition=models.Q(("provisional_until__isnull", False)),
                fields=["organization", "provisional_until"],
                name="sk_files_attach_provisional",
            ),
        ),
        migrations.AddConstraint(
            model_name="attachment",
            constraint=models.CheckConstraint(
                condition=models.Q(("purpose__in", ("attachment", "inline_image"))),
                name="sk_files_attachment_purpose",
            ),
        ),
        migrations.AddConstraint(
            model_name="attachment",
            constraint=models.CheckConstraint(
                condition=models.Q(("provisional_until__isnull", True), ("purpose", "inline_image"), _connector="OR"),
                name="sk_files_attachment_provisional_image",
            ),
        ),
        InstallRecordInfrastructure("sk_files", "attachment", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
