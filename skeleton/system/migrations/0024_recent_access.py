# Generated for #1384 (RecentAccess operational table).

import uuid

import django.db.models.deletion
import django.db.models.manager
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure


class Migration(migrations.Migration):

    dependencies = [
        ("sk_system", "0023_help_scope"),
        ("sk_tenancy", "0022_invitation_name"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("sk_audit", "0002_record_infrastructure"),
    ]

    operations = [
        migrations.CreateModel(
            name="RecentAccess",
            fields=[
                ("sysid", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("updated_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("concept", models.CharField(max_length=128)),
                ("ref", models.UUIDField()),
                ("accessed_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("cleared_at", models.DateTimeField(blank=True, null=True)),
                (
                    "organization",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="sk_system_recent_accesses",
                        to="sk_tenancy.organization",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "abstract": False,
                "base_manager_name": "all_objects",
                "default_manager_name": "objects",
                "indexes": [
                    models.Index(fields=["organization", "user", "-accessed_at"], name="sk_system_recent_user_time")
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("organization", "user", "concept", "ref"), name="sk_system_recent_access_once"
                    )
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("all_objects", django.db.models.manager.Manager()),
            ],
        ),
        InstallRecordInfrastructure(
            "sk_system",
            "recentaccess",
            {
                "scope": "organization",
                "sensitive_fields": [],
                "lifecycle": "operational",
                "immutable_fields": ["user_id", "concept", "ref"],
                "guard_version": 2,
                "columns": [
                    {"name": "sysid", "type": "UUIDField", "sensitive": False},
                    {"name": "created_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "organization_id", "type": "UUIDField", "sensitive": False},
                    {"name": "user_id", "type": "UUIDField", "sensitive": False},
                    {"name": "concept", "type": "CharField", "sensitive": False},
                    {"name": "ref", "type": "UUIDField", "sensitive": False},
                    {"name": "accessed_at", "type": "DateTimeField", "sensitive": False},
                    {"name": "cleared_at", "type": "DateTimeField", "sensitive": False},
                ],
            },
        ),
    ]
