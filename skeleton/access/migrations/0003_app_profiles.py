"""Roles and groups an app offers (#1059): ``managed_by_app`` and ``profile_id``.

Both columns join the audited columns of ``Role`` and ``AccessGroup`` and are immutable in the
guard: written once by the reconciliation of the app's access profile, never changed. NULL marks
the organization's own records. The infrastructure frozen before is restored on reversal.
"""

from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

_BASE = [
    {"name": "sysid", "type": "UUIDField", "sensitive": False},
    {"name": "created_at", "type": "DateTimeField", "sensitive": False},
    {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
    {"name": "created_by", "type": "UUIDField", "sensitive": False},
    {"name": "updated_by", "type": "UUIDField", "sensitive": False},
    {"name": "deleted_by", "type": "UUIDField", "sensitive": False},
    {"name": "deleted_at", "type": "DateTimeField", "sensitive": False},
    {"name": "revision", "type": "PositiveBigIntegerField", "sensitive": False},
    {"name": "organization_id", "type": "ForeignKey", "sensitive": False},
    {"name": "code", "type": "SlugField", "sensitive": False},
    {"name": "name", "type": "CharField", "sensitive": False},
    {"name": "description", "type": "TextField", "sensitive": False},
]
_ROLE = [*_BASE, {"name": "is_builtin", "type": "BooleanField", "sensitive": False}]
_PROFILE = [
    {"name": "managed_by_app", "type": "CharField", "sensitive": False},
    {"name": "profile_id", "type": "CharField", "sensitive": False},
]


def specification(columns, *, managed):
    return {
        "scope": "organization",
        "append_only": False,
        "sensitive_fields": [],
        "immutable_fields": ["managed_by_app", "profile_id"] if managed else [],
        "columns": [*columns, *_PROFILE] if managed else columns,
        "guard_version": 2,
    }


def profile_fields(model_name):
    return [
        migrations.AddField(
            model_name=model_name,
            name="managed_by_app",
            field=models.CharField(blank=True, editable=False, max_length=100, null=True),
        ),
        migrations.AddField(
            model_name=model_name,
            name="profile_id",
            field=models.CharField(blank=True, editable=False, max_length=64, null=True),
        ),
    ]


class Migration(migrations.Migration):
    dependencies = [
        ("sk_access", "0002_upgrade_record_guards_v2"),
        ("sk_audit", "0002_record_infrastructure"),
        ("sk_tenancy", "0021_upgrade_record_guards_v2"),
    ]

    operations = [
        *profile_fields("role"),
        *profile_fields("accessgroup"),
        migrations.AddConstraint(
            model_name="role",
            constraint=models.UniqueConstraint(
                condition=models.Q(("deleted_at__isnull", True)),
                fields=("organization", "profile_id"),
                name="sk_access_role_live_profile",
                violation_error_code="unique",
            ),
        ),
        migrations.AddConstraint(
            model_name="accessgroup",
            constraint=models.UniqueConstraint(
                condition=models.Q(("deleted_at__isnull", True)),
                fields=("organization", "profile_id"),
                name="sk_access_accessgroup_live_profile",
                violation_error_code="unique",
            ),
        ),
        InstallRecordInfrastructure(
            app_label="sk_access",
            model_name="role",
            specification=specification(_ROLE, managed=True),
            replaces=specification(_ROLE, managed=False),
        ),
        InstallRecordInfrastructure(
            app_label="sk_access",
            model_name="accessgroup",
            specification=specification(_BASE, managed=True),
            replaces=specification(_BASE, managed=False),
        ),
    ]
