"""The organization's caps on the excess above the allowance (#1086).

``members_overage_cap`` and ``storage_overage_cap_bytes``: the most members and bytes above the
allowance the organization accepts to pay for; ``NULL`` is no cap. Audited columns of the
subscription, changed by the billing service with the subscription's revision.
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
    {"name": "account_id", "type": "UUIDField", "sensitive": False},
    {"name": "status", "type": "CharField", "sensitive": False},
    {"name": "currency", "type": "CharField", "sensitive": False},
    {"name": "interval", "type": "CharField", "sensitive": False},
    {"name": "interval_count", "type": "PositiveSmallIntegerField", "sensitive": False},
    {"name": "current_period_start", "type": "DateTimeField", "sensitive": False},
    {"name": "current_period_end", "type": "DateTimeField", "sensitive": False},
    {"name": "trial_end", "type": "DateTimeField", "sensitive": False},
    {"name": "cancel_at_period_end", "type": "BooleanField", "sensitive": False},
    {"name": "canceled_at", "type": "DateTimeField", "sensitive": False},
    {"name": "collection", "type": "CharField", "sensitive": False},
    {"name": "billing_anchor_day", "type": "PositiveSmallIntegerField", "sensitive": False},
    {"name": "billing_anchor_reason", "type": "CharField", "sensitive": False},
    {"name": "scheduled_price_id", "type": "UUIDField", "sensitive": False},
]

_OLD_SPEC = {
    "scope": "organization",
    "sensitive_fields": [],
    "immutable_fields": ["account_id", "currency", "interval", "interval_count"],
    "guard_version": 2,
    "columns": _COLUMNS,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "columns": [
        *_COLUMNS,
        {"name": "members_overage_cap", "type": "PositiveIntegerField", "sensitive": False},
        {"name": "storage_overage_cap_bytes", "type": "PositiveBigIntegerField", "sensitive": False},
    ],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_audit", "0002_record_infrastructure"),
        ("sk_billing", "0018_contracted_allowance"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="members_overage_cap",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="subscription",
            name="storage_overage_cap_bytes",
            field=models.PositiveBigIntegerField(blank=True, null=True),
        ),
        InstallRecordInfrastructure("sk_billing", "subscription", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
