"""The verified phone of the account (#1422): proved with a one-time code on a portal invitation.

``phone`` (E.164) is personal data: it joins the audited columns as a personal field, so the
audit records it as ``[REDACTED]``. ``phone_verified_at`` says when the code proved it. The
infrastructure frozen by 0011 (upgraded to guard version 2 by 0014) is superseded and restored
when the migration is reversed.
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
    {"name": "user_id", "type": "OneToOneField", "sensitive": False},
    {"name": "display_name", "type": "CharField", "sensitive": False, "personal": True},
    {"name": "timezone", "type": "CharField", "sensitive": False},
    {"name": "language", "type": "CharField", "sensitive": False},
    {"name": "color_scheme", "type": "CharField", "sensitive": False},
]

_OLD_SPEC = {
    "scope": "global",
    "append_only": False,
    "sensitive_fields": [],
    "immutable_fields": ["user_id"],
    "columns": _COLUMNS,
    "personal_fields": ["display_name"],
    "guard_version": 2,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "columns": [
        *_COLUMNS,
        {"name": "phone", "type": "CharField", "sensitive": False, "personal": True},
        {"name": "phone_verified_at", "type": "DateTimeField", "sensitive": False},
    ],
    "personal_fields": ["display_name", "phone"],
}


class Migration(migrations.Migration):
    dependencies = [("sk_accounts", "0015_search_fragments")]

    operations = [
        migrations.AddField(
            model_name="userprofile",
            name="phone",
            field=models.CharField(blank=True, default="", editable=False, max_length=16),
        ),
        migrations.AddField(
            model_name="userprofile",
            name="phone_verified_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        InstallRecordInfrastructure("sk_accounts", "userprofile", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
