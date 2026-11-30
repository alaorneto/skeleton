"""E054/W054: what the record guards would refuse in a migration, before a release (#1011)."""

from pathlib import Path

from django.apps import apps
from django.core.checks import Error, Warning, register


def record_tables() -> set[str]:
    """The tables whose guard refuses an update that keeps the revision and a delete."""
    from skeleton.common.models import OperationalRecord, OrganizationRecord, SecuredRecord, SystemRecord

    return {
        model._meta.db_table
        for model in apps.get_models()
        if issubclass(model, (SystemRecord, OrganizationRecord, SecuredRecord))
        and not issubclass(model, OperationalRecord)
    }


@register()
def migration_rule_checks(app_configs=None, **kwargs):
    """The migrations of every app with record models, against the rules of skeleton.system.migration_rules."""
    from skeleton.common.models import OrganizationRecord, SecuredRecord, SystemRecord
    from skeleton.system.migration_rules import scan_migrations

    tables = record_tables()
    messages = []
    for config in apps.get_app_configs():
        if not any(
            issubclass(model, (SystemRecord, OrganizationRecord, SecuredRecord)) for model in config.get_models()
        ):
            continue  # A third-party app never writes a record table.
        directory = Path(config.path) / "migrations"
        if not directory.is_dir():
            continue
        for violation in scan_migrations(directory, tables, relative_to=Path(config.path).parent):
            text = f"{violation.path}:{violation.line} ({violation.operation}): {violation.message}"
            kind = Error if violation.is_error else Warning
            messages.append(
                kind(text, hint="Veja as regras de migrations em docs/extending.md (#1011).", id=violation.code)
            )
    return messages
