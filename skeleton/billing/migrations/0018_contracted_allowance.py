"""Members and GB contracted above the packages' allowance (#1085).

``allowance_metric`` marks the item of a contracted quantity (``members`` or ``storage``, at the
base package's extra price; immutable) and ``scheduled_quantity`` a smaller quantity that takes
effect at the end of the period already paid. At most one live item per metric and subscription.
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
    {"name": "subscription_id", "type": "UUIDField", "sensitive": False},
    {"name": "price_id", "type": "UUIDField", "sensitive": False},
    {"name": "app_label", "type": "CharField", "sensitive": False},
    {"name": "quantity", "type": "PositiveIntegerField", "sensitive": False},
    {"name": "status", "type": "CharField", "sensitive": False},
    {"name": "starts_at", "type": "DateTimeField", "sensitive": False},
    {"name": "ends_at", "type": "DateTimeField", "sensitive": False},
    {"name": "trial_end", "type": "DateTimeField", "sensitive": False},
    {"name": "replaces_id", "type": "UUIDField", "sensitive": False},
]

_OLD_SPEC = {
    "scope": "organization",
    "sensitive_fields": [],
    "immutable_fields": ["subscription_id", "price_id", "app_label", "replaces_id"],
    "columns": _COLUMNS,
    "guard_version": 2,
}

_NEW_SPEC = {
    **_OLD_SPEC,
    "immutable_fields": ["subscription_id", "price_id", "app_label", "replaces_id", "allowance_metric"],
    "columns": [
        *_COLUMNS,
        {"name": "allowance_metric", "type": "CharField", "sensitive": False},
        {"name": "scheduled_quantity", "type": "PositiveIntegerField", "sensitive": False},
    ],
}


class Migration(migrations.Migration):
    dependencies = [
        ("sk_audit", "0002_record_infrastructure"),
        ("sk_billing", "0017_voucher_restricted_organization"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscriptionitem",
            name="allowance_metric",
            field=models.CharField(
                blank=True,
                choices=[("members", "Usuários"), ("storage", "Espaço (GB)")],
                default="",
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name="subscriptionitem",
            name="scheduled_quantity",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="subscriptionitem",
            constraint=models.CheckConstraint(
                condition=models.Q(("allowance_metric__in", ("", "members", "storage"))),
                name="sk_billing_item_allowance_metric",
            ),
        ),
        migrations.AddConstraint(
            model_name="subscriptionitem",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("deleted_at__isnull", True),
                    ("status__in", ("pending", "active")),
                    models.Q(("allowance_metric", ""), _negated=True),
                ),
                fields=("subscription", "allowance_metric"),
                name="sk_billing_item_allowance_live",
                violation_error_code="unique",
            ),
        ),
        InstallRecordInfrastructure("sk_billing", "subscriptionitem", _NEW_SPEC, replaces=_OLD_SPEC),
    ]
