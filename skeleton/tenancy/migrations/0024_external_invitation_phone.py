"""A portal invitation by phone (#1422): the number and its one-time code.

An external invitation names exactly one contact: the ``email`` of before (now blank for a phone
invitation) or a ``phone`` in E.164, personal data like the email (``[REDACTED]`` in the audit)
and immutable like the rest of the invitation. The one-time code of the acceptance lives only as
``code_digest`` (sensitive, redacted in the audit), with its expiry, the wrong attempts and the
account that asked for it. The infrastructure frozen by 0014 (upgraded to guard version 2 by
0021) is superseded and restored when the migration is reversed.
"""

from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

_COLUMNS = [
    {"name": "sysid", "sensitive": False, "type": "UUIDField"},
    {"name": "created_at", "sensitive": False, "type": "DateTimeField"},
    {"name": "updated_at", "sensitive": False, "type": "DateTimeField"},
    {"name": "created_by", "sensitive": False, "type": "UUIDField"},
    {"name": "updated_by", "sensitive": False, "type": "UUIDField"},
    {"name": "deleted_by", "sensitive": False, "type": "UUIDField"},
    {"name": "deleted_at", "sensitive": False, "type": "DateTimeField"},
    {"name": "revision", "sensitive": False, "type": "PositiveBigIntegerField"},
    {"name": "organization_id", "sensitive": False, "type": "UUIDField"},
    {"name": "email", "personal": True, "sensitive": False, "type": "CharField"},
    {"name": "app_label", "sensitive": False, "type": "CharField"},
    {"name": "subject_ref", "sensitive": False, "type": "UUIDField"},
    {"name": "token_digest", "sensitive": True, "type": "CharField"},
    {"name": "expires_at", "sensitive": False, "type": "DateTimeField"},
    {"name": "idempotency_key", "sensitive": False, "type": "CharField"},
    {"name": "accepted_at", "sensitive": False, "type": "DateTimeField"},
    {"name": "accepted_by", "sensitive": False, "type": "UUIDField"},
    {"name": "access_id", "sensitive": False, "type": "UUIDField"},
]

_OLD_SPEC = {
    "columns": _COLUMNS,
    "immutable_fields": ["email", "app_label", "subject_ref", "token_digest", "expires_at", "idempotency_key"],
    "personal_fields": ["email"],
    "scope": "organization",
    "sensitive_fields": ["token_digest"],
    "guard_version": 2,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "columns": [
        *_COLUMNS,
        {"name": "phone", "personal": True, "sensitive": False, "type": "CharField"},
        {"name": "code_digest", "sensitive": True, "type": "CharField"},
        {"name": "code_expires_at", "sensitive": False, "type": "DateTimeField"},
        {"name": "code_attempts", "sensitive": False, "type": "PositiveSmallIntegerField"},
        {"name": "code_requested_by", "sensitive": False, "type": "UUIDField"},
    ],
    "immutable_fields": [
        "email",
        "phone",
        "app_label",
        "subject_ref",
        "token_digest",
        "expires_at",
        "idempotency_key",
    ],
    "personal_fields": ["email", "phone"],
    "sensitive_fields": ["token_digest", "code_digest"],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_tenancy", "0023_search_fragments"),
    ]

    operations = [
        migrations.AlterField(
            model_name="externalinvitation",
            name="email",
            field=models.EmailField(blank=True, default="", max_length=254),
        ),
        migrations.AddField(
            model_name="externalinvitation",
            name="phone",
            field=models.CharField(blank=True, default="", max_length=16),
        ),
        migrations.AddField(
            model_name="externalinvitation",
            name="code_digest",
            field=models.CharField(blank=True, default="", editable=False, max_length=64),
        ),
        migrations.AddField(
            model_name="externalinvitation",
            name="code_expires_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name="externalinvitation",
            name="code_attempts",
            field=models.PositiveSmallIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name="externalinvitation",
            name="code_requested_by",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="externalinvitation",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("email", ""), models.Q(("phone", ""), _negated=True)),
                    models.Q(models.Q(("email", ""), _negated=True), ("phone", "")),
                    _connector="OR",
                ),
                name="sk_tenancy_external_invitation_contact",
            ),
        ),
        InstallRecordInfrastructure("sk_tenancy", "externalinvitation", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
