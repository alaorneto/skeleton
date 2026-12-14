"""First-party apps that come on by themselves in every organization (#1327).

A first-party app declares ``runtime.activation: "default_on"`` (refused in any other app by the
manifest validation). It then behaves like an app the platform offered to every organization and
that each organization switched on, with the same rows, checks and events as by hand:

- **Availability.** When the platform never decided anything about the app (no
  ``AppAvailability`` row, deleted ones included), it is offered to every organization
  (``mode="all"``). A decision of the platform (``selected``, grants) is never rewritten.
- **Activation.** An organization that never switched the app (no ``AppInstallation`` row) gets
  it on, by ``_activate_by_infrastructure``: the lock, the availability and dependency checks and
  the ``app.enabled`` event of any activation. A row, even off, is a choice of the organization
  and is never touched again, so turning the app off sticks.
- **When.** A new organization in its creation transaction (``organization_created``); the
  existing ones by the hourly global job ``system.default_apps``, which offers the apps, lists
  the organizations they are offered to and checks each one in its own system context and
  transaction (one read where it already decided), so one failure never stops the others.

No actor and no HTTP: this is infrastructure, like the package changes of ``product_packages``.
"""

from __future__ import annotations

import logging

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from skeleton.tenancy.context import system_context

from .app_registry import default_on_labels

logger = logging.getLogger("skeleton.system.default_apps")
JOB = "system.default_apps"
REASON = "system:default_apps"


def offer_default_apps(labels: tuple[str, ...] | None = None) -> tuple[str, ...]:
    """Offer to every organization the default-on apps the platform never decided; returns them.

    Global context only (the job): ``AppAvailability`` is a global table.
    """
    from .models import AppAvailability

    labels = default_on_labels() if labels is None else labels
    if not labels:
        return ()
    offered = []
    with system_context(reason=REASON):
        known = set(AppAvailability.all_objects.filter(app_label__in=labels).values_list("app_label", flat=True))
        for label in labels:
            if label in known:
                continue
            try:
                with transaction.atomic():
                    AppAvailability(
                        app_label=label, mode=AppAvailability.Mode.ALL, upgrade_state=AppAvailability.UPGRADE_DONE
                    ).save()
            except IntegrityError:  # The platform wrote it meanwhile: its decision stands.
                continue
            offered.append(label)
    if offered:
        from .applications import forget_application_states

        forget_application_states(everywhere=True)
    return tuple(offered)


def activate_defaults_here(labels: tuple[str, ...] | None = None) -> tuple[str, ...]:
    """Turn on, in the organization of the context, the default-on apps it never switched.

    An app the organization has a row for (on or off) is its choice and is skipped; an app the
    platform does not offer here is skipped too. Returns the labels turned on.
    """
    from .applications import _activate_by_infrastructure
    from .availability import platform_availability_map
    from .models import AppInstallation

    labels = default_on_labels() if labels is None else labels
    if not labels:
        return ()
    switched = set(AppInstallation.all_objects.filter(app_label__in=labels).values_list("app_label", flat=True))
    pending = [label for label in labels if label not in switched]
    if not pending:
        return ()
    offered = platform_availability_map(pending)
    activated = []
    for label in pending:
        if not offered[label]:
            continue
        try:
            with transaction.atomic():
                _activate_by_infrastructure(label)
        except ValidationError as error:
            codes = sorted({str(item.code or "invalid") for item in _errors(error)})
            logger.info("default_apps.not_activated", extra={"app_label": label, "codes": codes})
            continue
        activated.append(label)
    return tuple(activated)


def _errors(error: ValidationError) -> list[ValidationError]:
    if hasattr(error, "error_dict"):
        return [item for values in error.error_dict.values() for item in values]
    return list(error.error_list)


def on_organization_created(organization) -> None:
    """``organization_created`` hook: a new organization starts with the default-on apps on.

    Runs in the creation transaction, in the organization's system context. Before the job first
    offered an app nobody decided yet, the app is not available and waits for the job.
    """
    activate_defaults_here()


def _offered_organizations(labels: tuple[str, ...]) -> list:
    """Active organizations the platform offers some default-on app, from the global tables only.

    Whether an organization already switched the app is a row of its own (RLS hides it here), so
    each one is checked in its own context by :func:`activate_defaults_here`: one indexed read
    where it already decided.
    """
    from skeleton.tenancy.models import Organization

    from .models import AppAvailability, AppOrganizationGrant

    with system_context(reason=REASON):
        active = set(Organization.all_objects.filter(is_active=True).values_list("pk", flat=True))
        offered: set = set()
        for row in AppAvailability.objects.filter(app_label__in=labels):
            if row.mode == AppAvailability.Mode.ALL:
                return sorted(active, key=str)
            offered |= active & set(
                AppOrganizationGrant.objects.filter(availability_id=row.pk).values_list(
                    "granted_organization_id", flat=True
                )
            )
    return sorted(offered, key=str)


def apply_default_apps() -> int:
    """The job ``system.default_apps``: offer the apps, then activate them where still pending.

    Called outside any context; returns how many organizations got an app turned on.
    """
    labels = default_on_labels()
    if not labels:
        return 0
    offer_default_apps(labels)
    changed = 0
    for organization_id in _offered_organizations(labels):
        try:
            with system_context(reason=REASON, organization_id=organization_id), transaction.atomic():
                if activate_defaults_here(labels):
                    changed += 1
        except Exception:  # noqa: BLE001 - one organization never stops the others; retried next hour
            logger.warning("default_apps.failed", extra={"event": "default_apps.failed"}, exc_info=True)
    return changed
