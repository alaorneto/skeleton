"""Offline re-encryption of every Fernet keyring to its first key (#904).

Each keyring is an ordered settings list (``skeleton.common.crypto``): the first key encrypts,
every key decrypts. Rotating means prepending a new key, running this re-encryption, and only
then removing the old keys. ``rotate_keyring`` finds the columns of a keyring through
``encrypted_fields`` (every ``EncryptedTextField`` declared with it) and the keyrings whose data
is not a column (MFA, inside allauth's JSON) through :data:`SPECIAL_KEYRINGS`.

Global tables are rotated in one transaction per table, in a system context without an
organization. Tables of an organization are rotated organization by organization, each in its
own transaction and ``system_context(organization_id=...)``, so RLS keeps every pass inside one
tenant. In every transaction all rows are decrypted before the first write: a missing old key
fails that transaction and changes nothing in it. Empty and null values are skipped; a stored
encryption of the empty text becomes the empty text. Only counts and row IDs are reported,
never a value or a key.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cryptography.fernet import InvalidToken
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction

REASON = "rotate-keys"


class RotationError(Exception):
    """The rotation cannot run or a value cannot be decrypted; nothing of that transaction changed."""


@dataclass
class TableResult:
    label: str
    field: str
    ids: list[str] = field(default_factory=list)


def _rotate_mfa(*, using: str, dry_run: bool) -> list[TableResult]:
    from skeleton.accounts.mfa import rotate_authenticators

    try:
        ids = rotate_authenticators(using=using, dry_run=dry_run)
    except InvalidToken as exc:
        raise RotationError("Unable to decrypt an MFA authenticator; retain all old keys.") from exc
    except ValueError as exc:
        raise RotationError(str(exc)) from exc
    return [TableResult("mfa.Authenticator", "data", ids)]


# Keyrings whose secrets are not EncryptedTextField columns: setting -> rotation function.
SPECIAL_KEYRINGS: dict[str, Callable[..., list[TableResult]]] = {"MFA_ENCRYPTION_KEYS": _rotate_mfa}


def known_keyrings() -> list[str]:
    """Every keyring with stored data: the columns' keyrings and the special ones, sorted."""
    from django.apps import apps

    from skeleton.common.crypto import EncryptedTextField

    found = {
        model_field.keyring
        for model in apps.get_models()
        for model_field in model._meta.concrete_fields
        if isinstance(model_field, EncryptedTextField)
    }
    return sorted(found | set(SPECIAL_KEYRINGS))


def _rotate_rows(model: Any, model_field: Any, *, using: str, dry_run: bool) -> list[str]:
    manager = model._base_manager.using(using)
    rows = list(
        manager.select_for_update()
        .filter(**{f"{model_field.attname}__isnull": False})
        .exclude(**{model_field.attname: ""})
        .order_by("pk")
        .values_list("pk", model_field.attname)
    )
    updates = []
    for pk, value in rows:
        # values_list goes through from_db_value: a sealed secret (the core's, or the public one of an
        # app's AppSecretField, #1341), or "" and None, excluded above.
        if value is None or isinstance(value, str):
            continue
        try:
            updates.append((pk, model_field.rotate(value)))
        except InvalidToken as exc:
            raise RotationError(f"Unable to decrypt {model._meta.label} {pk}; retain all old keys.") from exc
    if not dry_run:
        for pk, value in updates:
            manager.filter(pk=pk).update(**{model_field.attname: value})
    return [str(pk) for pk, _ in updates]


def rotate_keyring(keyring: str, *, using: str = "default", dry_run: bool = False) -> list[TableResult]:
    """Re-encrypt every secret of ``keyring`` with its first key; see the module docstring."""
    from skeleton.common import crypto
    from skeleton.common.context import is_tenant_model
    from skeleton.tenancy.context import system_context

    if keyring not in known_keyrings():
        raise RotationError(f"Unknown keyring: {keyring}.")
    try:
        crypto.multifernet(keyring, purpose="secret")  # Fail before reading any row.
    except ImproperlyConfigured as exc:
        raise RotationError(str(exc)) from exc
    if keyring in SPECIAL_KEYRINGS:
        with system_context(reason=REASON, using=using), transaction.atomic(using=using):
            return SPECIAL_KEYRINGS[keyring](using=using, dry_run=dry_run)
    results = []
    for model, model_field in crypto.encrypted_fields(keyring):
        result = TableResult(model._meta.label, model_field.name)
        if is_tenant_model(model):
            from skeleton.tenancy.models import Organization

            with system_context(reason=REASON, using=using):
                organizations = list(Organization.all_objects.using(using).order_by("pk").values_list("pk", flat=True))
            for organization_id in organizations:
                with (
                    system_context(reason=REASON, organization_id=organization_id, using=using),
                    transaction.atomic(using=using),
                ):
                    result.ids += _rotate_rows(model, model_field, using=using, dry_run=dry_run)
        else:
            with system_context(reason=REASON, using=using), transaction.atomic(using=using):
                result.ids += _rotate_rows(model, model_field, using=using, dry_run=dry_run)
        results.append(result)
    return results
