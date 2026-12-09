"""Secrets an organization keeps for an app (runtime.secret_fields, #1202).

The administrator of the organization (``apps.manage``) writes them on the app's configuration
screen; the form never sends a value back, an empty field keeps the stored one and only the fact
that a secret is set is shown. The value is encrypted with ``APP_SECRET_ENCRYPTION_KEYS`` and the
audit records only that the row changed (the column is sensitive: ``[REDACTED]``). Only the owning
app reads a secret, in system context, through ``skeleton.service_api.app_secrets.AppSecretService``.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from .app_registry import get_app
from .models import AppSecret

MAX_SECRET_LENGTH = 4096


def declared_names(app_label: str) -> tuple[str, ...]:
    return tuple(field.name for field in get_app(app_label).secret_fields)


def secret_states(app_label: str) -> dict[str, bool]:
    """Whether each declared secret is set in the current organization, never the values."""
    stored = set(AppSecret.objects.filter(app_label=app_label).values_list("name", flat=True))
    return {name: name in stored for name in declared_names(app_label)}


def write_secrets(app_label: str, *, user, values: dict[str, str]) -> tuple[str, ...]:
    """Write the non-empty ``values`` of declared secrets in the current organization; the names changed.

    Requires ``apps.manage``. A name that is not declared, a value with control characters or longer
    than 4096 characters is refused; the plaintext never appears in an error.
    """
    from skeleton.access.capabilities import APPS_MANAGE, require_capability

    require_capability(user, APPS_MANAGE)
    declared = set(declared_names(app_label))
    if set(values) - declared:
        raise ValidationError(gettext("Segredo não declarado pela app."))
    changed = []
    for name, value in sorted(values.items()):
        if not value:
            continue  # Empty keeps the stored secret: the form never shows it.
        if not isinstance(value, str) or len(value) > MAX_SECRET_LENGTH or any(ord(c) < 32 for c in value):
            raise ValidationError({name: gettext("Valor inválido.")})
        record = AppSecret.objects.select_for_update().filter(app_label=app_label, name=name).first()
        if record is None:
            from skeleton.tenancy.context import current_context

            record = AppSecret(organization_id=current_context().organization_id, app_label=app_label, name=name)
        record.value = value
        record.save()
        changed.append(name)
    return tuple(changed)


def read_secret(app_label: str, name: str):
    """The stored ``SealedSecret`` of the app in the current organization, or None."""
    record = AppSecret.objects.filter(app_label=app_label, name=name).first()
    return record.value if record is not None and record.value else None
