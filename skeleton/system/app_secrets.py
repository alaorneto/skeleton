"""Secrets kept for an app (runtime.secret_fields): of each organization (#1202) or of the instance (#1208).

A secret with ``"scope": "organization"`` (the default) is written by the administrator of the
organization (``apps.manage``) on the app's configuration screen; one with ``"scope": "instance"``
is written by the platform operator on the app's platform page, once for every organization. The
form never sends a value back, an empty field keeps the stored one and only the fact that a secret
is set is shown. The value is encrypted with ``APP_SECRET_ENCRYPTION_KEYS`` and the audit records
only that the row changed (the column is sensitive: ``[REDACTED]``). Only the owning app reads a
secret, in system context, through ``skeleton.service_api.app_secrets.AppSecretService``.
"""

from __future__ import annotations

import hashlib

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate

from .app_registry import get_app
from .models import AppSecret, InstanceAppSecret

MAX_SECRET_LENGTH = 4096
ORGANIZATION = "organization"
INSTANCE = "instance"


def declared_names(app_label: str, scope: str = ORGANIZATION) -> tuple[str, ...]:
    """The names of the app's secrets of ``scope``, in manifest order."""
    return tuple(field.name for field in get_app(app_label).secret_fields if field.scope == scope)


def declared_scope(app_label: str, name: str) -> str | None:
    """The scope of the app's secret ``name``, or None when the app does not declare it."""
    return next((field.scope for field in get_app(app_label).secret_fields if field.name == name), None)


def _clean(declared: set[str], values: dict[str, str]) -> list[tuple[str, str]]:
    """The non-empty values to write; refuses an undeclared name or an unprintable or long value."""
    if set(values) - declared:
        raise ValidationError(gettext("Segredo não declarado pela app."))
    cleaned = []
    for name, value in sorted(values.items()):
        if not value:
            continue  # Empty keeps the stored secret: the form never shows it.
        if not isinstance(value, str) or len(value) > MAX_SECRET_LENGTH or any(ord(c) < 32 for c in value):
            raise ValidationError({name: gettext("Valor inválido.")})
        cleaned.append((name, value))
    return cleaned


def secret_states(app_label: str) -> dict[str, bool]:
    """Whether each declared secret is set in the current organization, never the values."""
    stored = set(AppSecret.objects.filter(app_label=app_label).values_list("name", flat=True))
    return {name: name in stored for name in declared_names(app_label)}


def secrets_version(app_label: str) -> str:
    """A version of the app's secrets here, for the page that writes them: rows and revisions, never a value."""
    rows = AppSecret.objects.filter(app_label=app_label).order_by("name").values_list("pk", "revision")
    return hashlib.sha256("\n".join(f"{pk}:{revision}" for pk, revision in rows).encode()).hexdigest()


def write_secrets(
    app_label: str, *, user, values: dict[str, str], expected_version: str | None = None
) -> tuple[str, ...]:
    """Write the non-empty ``values`` of declared secrets in the current organization; the names changed.

    Requires ``apps.manage``. A name that is not declared, a value with control characters or longer
    than 4096 characters is refused; the plaintext never appears in an error. With
    ``expected_version`` (``secrets_version``) a change since the page was read raises
    ``ConcurrentUpdate`` and nothing is written.
    """
    from skeleton.access.capabilities import APPS_MANAGE, require_capability

    require_capability(user, APPS_MANAGE)
    if expected_version is not None:
        list(AppSecret.objects.select_for_update().filter(app_label=app_label).order_by("pk").values_list("pk"))
        if expected_version != secrets_version(app_label):
            raise ConcurrentUpdate("The secrets of the app changed.")
    changed = []
    # Only the organization's secrets: one of the instance is the platform's (#1208).
    for name, value in _clean(set(declared_names(app_label)), values):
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


def instance_secret_states(app_label: str) -> dict[str, bool]:
    """Whether each secret of the instance the app declares is set, never the values (#1208)."""
    stored = set(InstanceAppSecret.objects.filter(app_label=app_label).values_list("name", flat=True))
    return {name: name in stored for name in declared_names(app_label, INSTANCE)}


def write_instance_secrets(app_label: str, *, user, values: dict[str, str]) -> tuple[str, ...]:
    """Write the non-empty ``values`` of the app's secrets of the instance; the names changed (#1208).

    Only the platform operator, outside any organization (``require_platform_context``): an
    organization's administrator never writes a secret every organization shares. Same refusals as
    ``write_secrets``; the plaintext never appears in an error, a log or the audit.
    """
    from skeleton.accounts.platform import require_platform_context

    require_platform_context(user)
    changed = []
    for name, value in _clean(set(declared_names(app_label, INSTANCE)), values):
        record = InstanceAppSecret.objects.select_for_update().filter(app_label=app_label, name=name).first()
        if record is None:
            record = InstanceAppSecret(app_label=app_label, name=name)
        record.value = value
        record.save()
        changed.append(name)
    return tuple(changed)


def read_instance_secret(app_label: str, name: str):
    """The stored ``SealedSecret`` of the app's secret of the instance ``name``, or None (#1208)."""
    record = InstanceAppSecret.objects.filter(app_label=app_label, name=name).first()
    return record.value if record is not None and record.value else None
