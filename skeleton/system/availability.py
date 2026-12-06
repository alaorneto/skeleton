"""Platform availability of installed apps: the gate above each organization's activation.

Installed ≠ available ≠ active. The platform decides availability (all
organizations or only selected ones); each organization still decides
activation in ``AppInstallation``. Both default closed: without an
availability row the app is unavailable, and without an ``AppInstallation``
it is disabled (#22). An unavailable app is closed in an
organization even if that organization enabled it. These services write only
global rows: RLS and one tenant per request forbid rewriting N organizations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.accounts.platform import require_platform_context
from skeleton.common.exceptions import ConcurrentUpdate, MissingTenantContext
from skeleton.tenancy.context import current_context

from .app_registry import dependent_app_labels, get_app, require_not_library, required_app_labels


def _organization(organization_id: UUID | None) -> UUID:
    organization_id = organization_id or current_context().organization_id
    if organization_id is None:
        raise MissingTenantContext("Availability is decided per organization.")
    return organization_id


def availability_map(app_labels: Iterable[str], *, organization_id: UUID | None = None) -> dict[str, bool]:
    """Effective availability of several apps for one organization: platform gate and entitlement.

    An app the organization has to pay for and has no right to (``skeleton.common.entitlements``,
    #395) is closed like an app the platform withdrew: the organization's activation and
    configuration stay, and the app reopens as soon as the right comes back.
    """
    return offer_and_availability(app_labels, organization_id=organization_id)[1]


def offer_and_availability(
    app_labels: Iterable[str], *, organization_id: UUID | None = None
) -> tuple[dict[str, bool], dict[str, bool]]:
    """What the platform offers and what is effectively available (offered and entitled, #395).

    The one place where "offered and paid for" is decided: an app offered but not available is
    the one the organization has to contract.
    """
    from skeleton.common.entitlements import entitled_apps

    labels = list(dict.fromkeys(app_labels))
    organization_id = _organization(organization_id)
    offered = platform_availability_map(labels, organization_id=organization_id)
    entitled = entitled_apps(organization_id, [label for label in labels if offered[label]])
    return offered, {label: offered[label] and entitled.get(label, True) for label in labels}


def platform_availability_map(app_labels: Iterable[str], *, organization_id: UUID | None = None) -> dict[str, bool]:
    """Availability decided by the platform alone, in two queries (no entitlement)."""
    from .models import AppAvailability, AppOrganizationGrant

    labels = list(dict.fromkeys(app_labels))
    organization_id = _organization(organization_id)
    rows = {row.app_label: row for row in AppAvailability.objects.filter(app_label__in=labels)}
    selected = [row.pk for row in rows.values() if row.mode == AppAvailability.Mode.SELECTED]
    granted = set(
        AppOrganizationGrant.objects.filter(
            availability_id__in=selected, granted_organization_id=organization_id
        ).values_list("availability_id", flat=True)
    )
    # Closed by default (#22): without a row the app is unavailable to every organization.
    return {
        label: label in rows and (rows[label].mode == AppAvailability.Mode.ALL or rows[label].pk in granted)
        for label in labels
    }


def app_available(app_label: str, *, organization_id: UUID | None = None) -> bool:
    return availability_map([app_label], organization_id=organization_id)[app_label]


def _require_platform(user) -> None:
    require_platform_context(user)  # Administrator, MFA, request actor, global context (#285).


def _changed() -> None:
    from .applications import forget_application_states

    forget_application_states(everywhere=True)


def _locked_availability(app_label: str, *, create: bool):
    from .models import AppAvailability

    get_app(app_label)  # Only installed apps have an availability gate.
    require_not_library(app_label)  # A library follows its dependents (#792).
    row = AppAvailability.objects.select_for_update().filter(app_label=app_label).first()
    if row is None and create:
        try:
            with transaction.atomic():
                # Granting one organization never opens the app to all of them.
                row = AppAvailability(
                    app_label=app_label, mode=AppAvailability.Mode.SELECTED, upgrade_state=AppAvailability.UPGRADE_DONE
                )
                row.save()
        except IntegrityError:
            raise ConcurrentUpdate("Application availability changed.") from None
    return row


@transaction.atomic
def set_app_availability(app_label: str, *, user, mode: str, revision: int):
    """CAS on the availability row; ``revision=0`` is the virtual state before the first write."""
    from .models import AppAvailability
    from .suites import suite_refusal

    _require_platform(user)
    _changed()
    suite_refusal(app_label, field="mode")  # The suite decides its members' availability (#1150).
    if mode not in AppAvailability.Mode.values:
        raise ValidationError({"mode": gettext("Use all ou selected.")})
    if type(revision) is not int:
        raise ConcurrentUpdate("Application availability changed.")
    row = _locked_availability(app_label, create=False)
    if row is None:
        if revision != 0:
            raise ConcurrentUpdate("Application availability changed.")
        try:
            with transaction.atomic():
                row = AppAvailability(app_label=app_label, mode=mode, upgrade_state=AppAvailability.UPGRADE_DONE)
                row.save()
        except IntegrityError:
            raise ConcurrentUpdate("Application availability changed.") from None
        return row
    if row.revision != revision:
        raise ConcurrentUpdate("Application availability changed.")
    if row.mode != mode:
        row.mode = mode
        row.save(update_fields={"mode"})
    return row


def _active_organization(organization_id: UUID):
    from skeleton.tenancy.models import Organization

    organization = Organization.objects.filter(pk=organization_id, is_active=True).first()
    if organization is None:
        raise ValidationError({"organization": gettext("Organização indisponível.")})
    return organization


@transaction.atomic
def grant_app(app_label: str, *, user, organization_id: UUID):
    """Admit an organization; re-granting restores the same row (and its prior activation choice)."""
    from .suites import suite_refusal

    _require_platform(user)
    _changed()
    suite_refusal(app_label, field="organization")  # Granted with its suite (#1150).
    organization = _active_organization(organization_id)
    return _grant_locked(_locked_availability(app_label, create=True), organization)


def grant_by_infrastructure(app_label: str, organization):
    """Offer a ``selected`` app to one organization without a platform actor (the signup, #715).

    The same locked row and dependency check as ``grant_app``; an app offered to every
    organization needs no grant, and an app without availability is refused.
    """
    from .app_registry import suite_of
    from .models import AppAvailability
    from .suites import grant_suite_locked, suite_members

    _changed()
    row = _locked_availability(app_label, create=False)
    if row is None:
        raise ValidationError({"apps": gettext("Defina a disponibilidade da app %(app)s antes.") % {"app": app_label}})
    if row.mode != AppAvailability.Mode.SELECTED:
        return None
    suite = suite_of(app_label)
    if suite is not None:
        grant_suite_locked(suite_members(suite.suite_id), organization)  # With its whole suite (#1150).
    return _grant_locked(row, organization)


def _grant_locked(row, organization):
    """Grant (or restore the grant of) the locked availability ``row`` once its dependencies are available."""
    from .models import AppOrganizationGrant

    missing = [
        label
        for label in required_app_labels(row.app_label)
        if not app_available(label, organization_id=organization.pk)
    ]
    if missing:
        message = gettext("Dependências indisponíveis para a organização: %(value1)s.") % {"value1": ", ".join(missing)}
        raise ValidationError({"app_label": ValidationError(message, code="dependency_unavailable")})
    grant = AppOrganizationGrant.all_objects.filter(availability=row, granted_organization=organization).first()
    if grant is None:
        grant = AppOrganizationGrant(availability=row, granted_organization=organization)
        grant.save()
    elif grant.deleted_at is not None:
        grant.restore()
    return grant


@transaction.atomic
def revoke_app(app_label: str, *, user, organization_id: UUID, expected_revision: int | None = None):
    """Close the gate only; the organization's ``AppInstallation`` and configuration are preserved.

    ``expected_revision`` is the grant revision a form displayed: a stale form, or a grant
    already revoked, raises ``ConcurrentUpdate`` instead of acting on what nobody saw.
    """
    from .models import AppAvailability, AppOrganizationGrant
    from .suites import suite_refusal

    _require_platform(user)
    _changed()
    suite_refusal(app_label, field="organization")  # Revoked with its suite (#1150).
    row = _locked_availability(app_label, create=False)
    grant = (
        AppOrganizationGrant.objects.filter(availability=row, granted_organization_id=organization_id).first()
        if row
        else None
    )
    if expected_revision is not None and (
        grant is None or type(expected_revision) is not int or grant.revision != expected_revision
    ):
        raise ConcurrentUpdate("Application grant changed.")
    if grant is None:
        return None
    blocking = [
        label
        for label in dependent_app_labels(app_label)
        if AppOrganizationGrant.objects.filter(
            availability__app_label=label,
            availability__mode=AppAvailability.Mode.SELECTED,
            granted_organization_id=organization_id,
        ).exists()
    ]
    if blocking:
        message = gettext("Revogue antes as apps dependentes: %(value1)s.") % {"value1": ", ".join(blocking)}
        raise ValidationError({"app_label": ValidationError(message, code="dependent_granted")})
    grant.delete()
    return grant


@transaction.atomic
def set_app_limits(app_label: str, *, user, limits: dict, revision: int):
    """What the app adds to each organization limit where it is effective (#696), with CAS.

    Only the platform administrator decides it, on the availability row that already exists:
    the offer comes first. An unchanged value writes nothing; a change is valid in the next
    request of every organization (states forgotten everywhere).
    """
    from .limits import validate_app_limits

    _require_platform(user)
    values = validate_app_limits(limits)
    if type(revision) is not int:
        raise ConcurrentUpdate("Application availability changed.")
    row = _locked_availability(app_label, create=False)
    if row is None:
        raise ValidationError({"limits": gettext("Defina a disponibilidade da app antes.")})
    if row.revision != revision:
        raise ConcurrentUpdate("Application availability changed.")
    if row.limits != values:
        _changed()
        row.limits = values
        row.save(update_fields={"limits"})
    return row


# --------------------------------------------------------------------------- platform read models (#23)


@dataclass(frozen=True)
class GrantSummary:
    organization_id: UUID
    name: str
    slug: str
    is_active: bool
    revision: int
    # Apps granted to this organization that require this one: revoking is refused until they go.
    blocked_by: tuple[str, ...]


@dataclass(frozen=True)
class AvailabilitySummary:
    """What /platform/ shows of one app's gate: global rows only, never tenant activation."""

    app_label: str
    mode: str | None  # None: no row yet, unavailable to every organization (#22).
    revision: int  # 0 is the virtual revision before the first write.
    grants: tuple[GrantSummary, ...]
    requires: tuple[str, ...]  # Must be available to an organization before it is granted this app.
    required_by: tuple[str, ...]  # Granted dependents block revoking this app.
    limits: dict[str, int] = field(default_factory=dict)  # What it adds to organization limits (#696).

    @property
    def granted_ids(self) -> frozenset[UUID]:
        return frozenset(grant.organization_id for grant in self.grants)


def availability_summary(app_label: str, *, user) -> AvailabilitySummary:
    """Mode, grants and dependency constraints of one installed app, in a fixed number of queries."""
    from .models import AppAvailability, AppOrganizationGrant

    _require_platform(user)
    get_app(app_label)
    require_not_library(app_label)
    row = AppAvailability.objects.filter(app_label=app_label).first()
    dependents = dependent_app_labels(app_label)
    grants: tuple[GrantSummary, ...] = ()
    if row is not None:
        blocking: dict[UUID, list[str]] = {}
        for organization_id, label in AppOrganizationGrant.objects.filter(
            availability__app_label__in=dependents,
            availability__mode=AppAvailability.Mode.SELECTED,
        ).values_list("granted_organization_id", "availability__app_label"):
            blocking.setdefault(organization_id, []).append(label)
        grants = tuple(
            GrantSummary(
                organization_id=grant.granted_organization_id,
                name=grant.granted_organization.name,
                slug=grant.granted_organization.slug,
                is_active=grant.granted_organization.is_active,
                revision=grant.revision,
                blocked_by=tuple(sorted(blocking.get(grant.granted_organization_id, ()))),
            )
            for grant in AppOrganizationGrant.objects.filter(availability=row)
            .select_related("granted_organization")
            .order_by("granted_organization__name", "granted_organization__slug")
        )
    return AvailabilitySummary(
        app_label=app_label,
        mode=row.mode if row else None,
        revision=row.revision if row else 0,
        grants=grants,
        requires=tuple(required_app_labels(app_label)),
        required_by=tuple(dependents),
        limits=dict(row.limits) if row is not None and isinstance(row.limits, dict) else {},
    )


def availability_modes(app_labels: Iterable[str]) -> dict[str, str | None]:
    """The mode of each app (None without a row) in one query, for the installed apps list."""
    from .models import AppAvailability

    labels = list(dict.fromkeys(app_labels))
    rows = dict(AppAvailability.objects.filter(app_label__in=labels).values_list("app_label", "mode"))
    return {label: rows.get(label) for label in labels}
