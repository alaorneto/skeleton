"""The invited person's name on a member invitation (#1076).

``name`` is optional and fills the name of an account created from the invitation. It is
personal data: it joins the audited columns as a personal field, so the audit records it as
``[REDACTED]``, and it is immutable like the rest of the invitation. The infrastructure frozen by
``sk_audit`` 0002 (upgraded to guard version 2 by 0021) is superseded and restored when the
migration is reversed.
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
    {"name": "organization_id", "type": "ForeignKey", "sensitive": False},
    {"name": "email", "type": "EmailField", "sensitive": False},
    {"name": "role_id", "type": "ForeignKey", "sensitive": False},
    {"name": "token_digest", "type": "CharField", "sensitive": True},
    {"name": "expires_at", "type": "DateTimeField", "sensitive": False},
    {"name": "accepted_at", "type": "DateTimeField", "sensitive": False},
    {"name": "accepted_by", "type": "UUIDField", "sensitive": False},
]

_OLD_SPEC = {
    "scope": "organization",
    "append_only": False,
    "sensitive_fields": ["token_digest"],
    "immutable_fields": ["email", "role_id", "token_digest", "expires_at"],
    "guard_version": 2,
    "columns": _COLUMNS,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "personal_fields": ["name"],
    "immutable_fields": ["email", "role_id", "token_digest", "expires_at", "name"],
    "columns": [*_COLUMNS, {"name": "name", "type": "CharField", "sensitive": False, "personal": True}],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_tenancy", "0021_upgrade_record_guards_v2"),
    ]

    operations = [
        migrations.AddField(
            model_name="invitation",
            name="name",
            field=models.CharField(blank=True, default="", max_length=150),
        ),
        InstallRecordInfrastructure("sk_tenancy", "invitation", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
