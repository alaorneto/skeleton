import django.db.models.manager
import django.utils.timezone
import uuid
from django.db import migrations, models

from skeleton.common.migration_operations import InstallRecordInfrastructure

BASE_COLUMNS = (
    ("sysid", "UUIDField"),
    ("created_at", "DateTimeField"),
    ("updated_at", "DateTimeField"),
    ("created_by", "UUIDField"),
    ("updated_by", "UUIDField"),
    ("deleted_by", "UUIDField"),
    ("deleted_at", "DateTimeField"),
    ("revision", "PositiveBigIntegerField"),
)
# The landing pages the platform administrator uploads (#1471): global, the storage keys redacted.
LANDING = {
    "scope": "global",
    "sensitive_fields": ["files"],
    "guard_version": 2,
    "columns": [
        {"name": name, "type": kind, "sensitive": name == "files"}
        for name, kind in (
            *BASE_COLUMNS,
            ("package_id", "CharField"),
            ("package_version", "CharField"),
            ("package_digest", "CharField"),
            ("name", "CharField"),
            ("manifest", "JSONField"),
            ("html", "TextField"),
            ("files", "JSONField"),
        )
    ],
}

class Migration(migrations.Migration):

    dependencies = [
        ("sk_appearance", "0006_upgrade_record_guards_v2"),
    ]

    operations = [
        migrations.CreateModel(
            name="LandingPackage",
            fields=[
                (
                    "sysid",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        default=django.utils.timezone.now, editable=False
                    ),
                ),
                ("created_by", models.UUIDField(blank=True, editable=False, null=True)),
                ("updated_by", models.UUIDField(blank=True, editable=False, null=True)),
                ("deleted_by", models.UUIDField(blank=True, editable=False, null=True)),
                (
                    "deleted_at",
                    models.DateTimeField(blank=True, editable=False, null=True),
                ),
                ("revision", models.PositiveBigIntegerField(default=1, editable=False)),
                ("package_id", models.CharField(max_length=128)),
                ("package_version", models.CharField(max_length=64)),
                ("package_digest", models.CharField(max_length=64)),
                ("name", models.CharField(max_length=80)),
                ("manifest", models.JSONField(default=dict)),
                ("html", models.TextField()),
                ("files", models.JSONField(blank=True, default=list)),
            ],
            options={
                "abstract": False,
                "base_manager_name": "all_objects",
                "default_manager_name": "objects",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("revision__gte", 1)),
                        name="sk_appearance_landingpackage_revision_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("deleted_by__isnull", True),
                            ("deleted_at__isnull", False),
                            _connector="OR",
                        ),
                        name="sk_appearance_landingpackage_deleted_actor",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("deleted_at__isnull", True)),
                        fields=("package_id",),
                        name="sk_appearance_landing_package_live",
                        violation_error_code="unique",
                    ),
                ],
            },
            managers=[
                ("objects", django.db.models.manager.Manager()),
                ("all_objects", django.db.models.manager.Manager()),
            ],
        ),
        InstallRecordInfrastructure("sk_appearance", "landingpackage", LANDING),
    ]
