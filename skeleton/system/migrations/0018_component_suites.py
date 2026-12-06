# The installed suite in the core state (#1149): a ``suite`` row and the suite of each member.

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
TAIL_COLUMNS = (
    ("package_name", "CharField"),
    ("version", "CharField"),
    ("digest", "CharField"),
    ("publisher", "CharField"),
    ("generation", "PositiveBigIntegerField"),
    ("state", "CharField"),
    ("inventory_reference", "CharField"),
)


def columns(*middle):
    head = (("component_id", "CharField"), ("kind", "CharField"), ("app_label", "CharField"))
    return [
        {"name": name, "type": kind, "sensitive": False} for name, kind in (*BASE_COLUMNS, *head, *middle, *TAIL_COLUMNS)
    ]


IMMUTABLE = ["component_id", "kind", "app_label", "package_name"]
# 0004 froze the table and 0016 moved its guards to version 2.
COMPONENT_BEFORE = {
    "scope": "global",
    "immutable_fields": IMMUTABLE,
    "sensitive_fields": [],
    "guard_version": 2,
    "columns": columns(),
}
COMPONENT = {
    "scope": "global",
    "immutable_fields": IMMUTABLE,
    "sensitive_fields": [],
    "guard_version": 2,
    "columns": columns(("suite_id", "CharField")),
}


class Migration(migrations.Migration):

    dependencies = [
        ("sk_system", "0017_packages"),
    ]

    operations = [
        migrations.AddField(
            model_name="componentinstallation",
            name="suite_id",
            field=models.CharField(blank=True, default="", max_length=100),
        ),
        migrations.AlterField(
            model_name="componentinstallation",
            name="kind",
            field=models.CharField(
                choices=[("core", "Core"), ("app", "App"), ("bundled", "First-party"), ("suite", "Suíte")],
                max_length=8,
            ),
        ),
        migrations.AlterField(
            model_name="componentinstallation",
            name="state",
            field=models.CharField(
                choices=[
                    ("installed", "Instalado"),
                    ("project-local", "Local"),
                    ("bundled", "First-party"),
                    ("schema_retained", "Dados preservados"),
                    ("removed", "Removida"),
                ],
                max_length=24,
            ),
        ),
        InstallRecordInfrastructure("sk_system", "componentinstallation", COMPONENT, replaces=COMPONENT_BEFORE),
    ]
