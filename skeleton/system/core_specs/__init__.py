"""Core catalog declarations. Importing a domain does not resolve models."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..registry import SealPolicy, TableSpec

if TYPE_CHECKING:
    from django_stubs_ext import StrOrPromise


@dataclass(frozen=True)
class CoreTable:
    key: str
    label: "StrOrPromise"
    description: "StrOrPromise"
    scope: str
    sensitive_fields: tuple = ()
    personal_fields: tuple = ()
    read_fields: tuple = ()
    seal: SealPolicy | None = None

    def resolve(self, apps):
        return TableSpec(
            model=apps.get_model(self.key),
            label=self.label,
            description=self.description,
            scope=self.scope,
            sensitive_fields=self.sensitive_fields,
            personal_fields=self.personal_fields,
            read_fields=self.read_fields,
            seal=self.seal,
        )


def declarations():
    from . import (
        access,
        accounts,
        appearance,
        audit,
        billing,
        files,
        integrations,
        notifications,
        pipeline,
        records,
        system,
        tenancy,
    )

    return (
        *accounts.TABLES,
        *tenancy.TABLES,
        *access.TABLES,
        *system.TABLES,
        *pipeline.TABLES,
        *notifications.TABLES,
        *files.TABLES,
        *integrations.TABLES,
        *records.TABLES,
        *billing.TABLES,
        *appearance.TABLES,
        *audit.TABLES,
    )
