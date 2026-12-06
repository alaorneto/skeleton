"""A suite governs its members (#1150): availability, grants and activation as one unit.

The rows stay those of each member (``AppAvailability``, ``AppOrganizationGrant`` and
``AppInstallation``), so every gate the core already checks per app keeps working unchanged.
Only these services write them for a member, in one transaction under the same locks; the
per-app services refuse a member with ``code="suite_member"``. Each row change is audited by
the database in the same request, so the audit shows the suite action as the changes of its
members under one ``request_id``.

The CAS token of a suite is the sum of its members' row revisions (0 for a row that does not
exist yet): every write raises at least one of them, so the token a form displayed no longer
matches after any later write.

Optional members follow the suite's availability and grants; in an organization each one is
switched on and off on its own, but only while the suite is active.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.context import current_context

from .app_registry import (
    dependent_app_labels,
    get_app,
    get_suite,
    required_app_labels,
    suite_member_labels,
    suite_of,
    validate_configuration,
    validate_dependencies,
)

SUITE_MEMBER = "suite_member"


def suite_refusal(app_label: str, *, field: str = "app_label") -> None:
    """Refuse a write to one member alone: its suite decides (``code="suite_member"``)."""
    suite = suite_of(app_label)
    if suite is None:
        return
    message = gettext("%(app)s faz parte da suíte %(suite)s: altere a suíte, não a app.") % {
        "app": get_app(app_label).label,
        "suite": suite.name,
    }
    raise ValidationError({field: ValidationError(message, code=SUITE_MEMBER)})


def ordered(labels):
    """``labels`` with each one after the members it requires (dependency-first, stable)."""
    wanted, result = set(labels), []
    for label in labels:
        for item in (*required_app_labels(label), label):
            if item in wanted and item not in result:
                result.append(item)
    return result


@dataclass(frozen=True)
class SuiteMembers:
    suite: object
    required: tuple[str, ...]  # app labels, dependency-first
    optional: tuple[str, ...]

    @property
    def labels(self) -> tuple[str, ...]:
        return (*self.required, *self.optional)


def suite_members(suite_id: str, *, complete: bool = True) -> SuiteMembers:
    """The registered members of an installed suite; KeyError for an unknown suite.

    With ``complete`` a suite missing a required member (check ``E061``) is refused: writing
    part of it would leave the state the suite exists to prevent.
    """
    suite = get_suite(suite_id)
    labels = suite_member_labels(suite)
    if complete and any(app_id not in labels for app_id in suite.required):
        raise ValidationError(
            {
                "suite_id": ValidationError(
                    gettext("A suíte %(suite)s está incompleta nesta instalação.") % {"suite": suite.name},
                    code="suite_incomplete",
                )
            }
        )
    required = ordered([labels[app_id] for app_id in suite.required if app_id in labels])
    optional = ordered([labels[app_id] for app_id in suite.optional if app_id in labels])
    return SuiteMembers(suite=suite, required=tuple(required), optional=tuple(optional))


def is_required_member(app_label: str) -> bool:
    suite = suite_of(app_label)
    return suite is not None and (get_app(app_label).app_id or app_label) in suite.required


# --------------------------------------------------------------------------- platform availability


@dataclass(frozen=True)
class SuiteGrant:
    organization_id: UUID
    name: str
    slug: str
    is_active: bool
    revision: int  # The sum of the member grants' revisions: the CAS token of the revocation.
    # Apps outside the suite, granted to this organization, that require a member.
    blocked_by: tuple[str, ...]


@dataclass(frozen=True)
class SuiteAvailabilitySummary:
    suite_id: str
    name: str
    mode: str | None  # None: no row yet, or members not consolidated (closed until written).
    revision: int
    grants: tuple[SuiteGrant, ...]
    members: tuple[str, ...]
    requires: tuple[str, ...]  # Apps outside the suite that must be available before a grant.
    required_by: tuple[str, ...]  # Apps outside the suite that require a member.

    @property
    def granted_ids(self) -> frozenset[UUID]:
        return frozenset(grant.organization_id for grant in self.grants)


def _outside(members: SuiteMembers) -> tuple[list[str], list[str]]:
    inside = set(members.labels)
    requires = [label for member in members.labels for label in required_app_labels(member) if label not in inside]
    required_by = [label for member in members.labels for label in dependent_app_labels(member) if label not in inside]
    return list(dict.fromkeys(requires)), list(dict.fromkeys(required_by))


def suite_availability_summary(suite_id: str, *, user) -> SuiteAvailabilitySummary:
    """Mode, grants and outside dependencies of one suite, from its members' rows."""
    from .availability import _require_platform
    from .models import AppAvailability, AppOrganizationGrant

    _require_platform(user)
    members = suite_members(suite_id, complete=False)
    labels = members.labels
    rows = {row.app_label: row for row in AppAvailability.objects.filter(app_label__in=labels)}
    modes = {row.mode for row in rows.values()}
    mode = modes.pop() if len(modes) == 1 and len(rows) == len(labels) else None
    requires, required_by = _outside(members)
    grants: dict[UUID, dict] = {}
    for grant in (
        AppOrganizationGrant.objects.filter(availability__app_label__in=labels)
        .select_related("granted_organization")
        .order_by("granted_organization__name", "granted_organization__slug")
    ):
        organization = grant.granted_organization
        item = grants.setdefault(
            organization.pk,
            {
                "organization_id": organization.pk,
                "name": organization.name,
                "slug": organization.slug,
                "is_active": organization.is_active,
                "revision": 0,
            },
        )
        item["revision"] += grant.revision
    blocking: dict[UUID, list[str]] = {}
    for organization_id, label in AppOrganizationGrant.objects.filter(
        availability__app_label__in=required_by, availability__mode=AppAvailability.Mode.SELECTED
    ).values_list("granted_organization_id", "availability__app_label"):
        blocking.setdefault(organization_id, []).append(label)
    return SuiteAvailabilitySummary(
        suite_id=members.suite.suite_id,
        name=members.suite.name,
        mode=mode,
        revision=sum(row.revision for row in rows.values()),
        grants=tuple(
            SuiteGrant(**item, blocked_by=tuple(sorted(blocking.get(organization_id, ()))))
            for organization_id, item in grants.items()
        ),
        members=labels,
        requires=tuple(requires),
        required_by=tuple(required_by),
    )


def _locked_rows(labels, *, using="default"):
    from .models import AppAvailability

    return {
        row.app_label: row
        for row in AppAvailability.objects.using(using)
        .select_for_update()
        .filter(app_label__in=labels)
        .order_by("app_label")
    }


@transaction.atomic
def set_suite_availability(suite_id: str, *, user, mode: str, revision: int):
    """The suite's mode on every member at once, with CAS on the sum of their revisions."""
    from .availability import _changed, _require_platform
    from .models import AppAvailability

    _require_platform(user)
    _changed()
    if mode not in AppAvailability.Mode.values:
        raise ValidationError({"mode": gettext("Use all ou selected.")})
    if type(revision) is not int:
        raise ConcurrentUpdate("Suite availability changed.")
    members = suite_members(suite_id)
    rows = _locked_rows(members.labels)
    if sum(row.revision for row in rows.values()) != revision:
        raise ConcurrentUpdate("Suite availability changed.")
    for label in members.labels:
        row = rows.get(label)
        if row is None:
            try:
                with transaction.atomic():
                    AppAvailability(app_label=label, mode=mode, upgrade_state=AppAvailability.UPGRADE_DONE).save()
            except IntegrityError:
                raise ConcurrentUpdate("Suite availability changed.") from None
        elif row.mode != mode:
            row.mode = mode
            row.save(update_fields={"mode"})
    return members


def grant_suite_locked(members: SuiteMembers, organization) -> None:
    """Grant every member to ``organization`` (dependency-first); dependencies are checked per member."""
    from .availability import _grant_locked, _locked_availability

    for label in members.labels:
        _grant_locked(_locked_availability(label, create=True), organization)


@transaction.atomic
def grant_suite(suite_id: str, *, user, organization_id: UUID) -> None:
    """Admit an organization to the whole suite; it still decides activation itself."""
    from .availability import _active_organization, _changed, _require_platform

    _require_platform(user)
    _changed()
    organization = _active_organization(organization_id)
    grant_suite_locked(suite_members(suite_id), organization)


def revoke_suite_locked(members: SuiteMembers, organization_id: UUID, *, expected_revision: int | None = None):
    from .models import AppAvailability, AppOrganizationGrant

    rows = _locked_rows(members.labels)
    grants = list(
        AppOrganizationGrant.objects.filter(availability__in=rows.values(), granted_organization_id=organization_id)
    )
    if expected_revision is not None and (
        not grants or type(expected_revision) is not int or sum(grant.revision for grant in grants) != expected_revision
    ):
        raise ConcurrentUpdate("Suite grant changed.")
    if not grants:
        return []
    _, required_by = _outside(members)
    blocking = [
        label
        for label in required_by
        if AppOrganizationGrant.objects.filter(
            availability__app_label=label,
            availability__mode=AppAvailability.Mode.SELECTED,
            granted_organization_id=organization_id,
        ).exists()
    ]
    if blocking:
        message = gettext("Revogue antes as apps dependentes: %(value1)s.") % {"value1": ", ".join(blocking)}
        raise ValidationError({"app_label": ValidationError(message, code="dependent_granted")})
    for grant in grants:
        grant.delete()
    return grants


@transaction.atomic
def revoke_suite(suite_id: str, *, user, organization_id: UUID, expected_revision: int | None = None):
    """Close the suite's gate for one organization; activation and configuration are kept."""
    from .availability import _changed, _require_platform

    _require_platform(user)
    _changed()
    return revoke_suite_locked(
        suite_members(suite_id, complete=False), organization_id, expected_revision=expected_revision
    )


def consolidate_availability(labels, *, fresh=(), using="default") -> None:
    """Make the members of one suite share the most restrictive availability (#1150).

    Run by the inventory synchronization (no actor). ``fresh`` are members whose availability
    row was born closed in this synchronization: they follow the others. The suite is open to
    all organizations only if every other member is; otherwise it is ``selected`` and admits only
    the organizations every ``selected`` member admitted. Nothing is written when the members
    already agree.
    """
    from skeleton.tenancy.models import Organization

    from .models import AppAvailability, AppOrganizationGrant

    labels = list(labels)
    rows = _locked_rows(labels, using=using)
    settled = [label for label in labels if label not in set(fresh)]
    if not settled:
        return
    if all(label in rows and rows[label].mode == AppAvailability.Mode.ALL for label in settled):
        mode, allowed = AppAvailability.Mode.ALL, None
    else:
        mode = AppAvailability.Mode.SELECTED
        allowed = None
        for label in settled:
            row = rows.get(label)
            if row is not None and row.mode == AppAvailability.Mode.ALL:
                continue  # Admits everyone: no restriction of its own.
            granted = (
                set(
                    AppOrganizationGrant.objects.using(using)
                    .filter(availability=row)
                    .values_list("granted_organization_id", flat=True)
                )
                if row is not None
                else set()
            )
            allowed = granted if allowed is None else allowed & granted
    for label in labels:
        row = rows.get(label)
        if row is None:
            row = AppAvailability(app_label=label, mode=mode, upgrade_state=AppAvailability.UPGRADE_DONE)
            row.save(using=using)
        elif row.mode != mode:
            row.mode = mode
            row.save(using=using, update_fields={"mode"})
        if allowed is None:
            continue
        existing = {
            grant.granted_organization_id: grant
            for grant in AppOrganizationGrant.all_objects.using(using).filter(availability=row)
        }
        for organization_id, grant in existing.items():
            if grant.deleted_at is None and organization_id not in allowed:
                grant.delete(using=using)
        for organization_id in sorted(allowed, key=str):
            grant = existing.get(organization_id)
            if grant is None:
                organization = Organization.objects.using(using).filter(pk=organization_id).first()
                if organization is not None:
                    AppOrganizationGrant(availability=row, granted_organization=organization).save(using=using)
            elif grant.deleted_at is not None:
                grant.restore(using=using)


# --------------------------------------------------------------------------- organization activation


def suite_states(states=None):
    """The installed suites as the current organization sees them, from ``application_states()``.

    ``enabled`` (the suite is on) when every required member is enabled; ``available`` when
    every required member is; ``revision`` is the CAS token of ``configure_suite``.
    """
    from .app_registry import all_suites
    from .applications import application_states

    states = application_states() if states is None else states
    result = []
    for suite in all_suites():
        members = suite_members(suite.suite_id, complete=False)
        required = [states[label] for label in members.required if label in states]
        complete = len(members.required) == len(suite.required)
        rows = [
            {
                **states[label],
                "optional": label in members.optional,
            }
            for label in members.labels
            if label in states
        ]
        result.append(
            {
                "suite_id": suite.suite_id,
                "name": suite.name,
                "description": suite.description,
                "version": suite.version,
                "complete": complete,
                "available": complete and all(state["available"] for state in required),
                "contract_required": any(state["contract_required"] for state in required),
                "enabled": complete and all(state["enabled"] for state in required),
                "effective": complete and all(state["effective"] for state in required),
                "revision": sum(states[label]["revision"] for label in members.labels if label in states),
                "members": rows,
            }
        )
    return result


def suite_state(suite_id):
    get_suite(suite_id)  # KeyError for a suite that is not installed.
    return next(state for state in suite_states() if state["suite_id"] == suite_id)


@transaction.atomic
def configure_suite(suite_id, *, user, enabled, revision):
    """Switch the whole suite on or off in the current organization, with CAS (#1150).

    On: every required member, dependency-first, with the checks of an activation (availability,
    entitlement, dependencies outside the suite already on, locked settings). Off: the optional
    members, then the required ones in reverse order (refused while an app outside the suite that
    depends on one is on). Configuration is kept. Returns the labels that changed.
    """
    from skeleton.access.capabilities import APPS_MANAGE, require_capability
    from skeleton.access.services import organization_lock
    from skeleton.events.core_events import application_changed
    from skeleton.tenancy.setting_locks import require_unlocked

    from .applications import forget_application_states, reconcile_profiles, require_activation_allowed
    from .models import AppInstallation

    require_capability(user, APPS_MANAGE)
    if type(enabled) is not bool:
        raise ValidationError({"enabled": gettext("Use true or false.")})
    validate_dependencies()
    members = suite_members(suite_id)
    with organization_lock(user, capability=APPS_MANAGE):
        records = {record.app_label: record for record in AppInstallation.objects.filter(app_label__in=members.labels)}
        if type(revision) is not int or sum(record.revision for record in records.values()) != revision:
            raise ConcurrentUpdate("Suite activation changed.")
        if enabled:
            targets = [label for label in members.required if not (records.get(label) and records[label].enabled)]
        else:
            order = [*reversed(members.optional), *reversed(members.required)]
            targets = [label for label in order if records.get(label) and records[label].enabled]
        require_unlocked(
            {f"apps.{label}.enabled": enabled for label in targets},
            field_of={f"apps.{label}.enabled": "enabled" for label in targets},
        )
        for label in targets:
            manifest = get_app(label)
            record = records.get(label)
            stored = record.configuration if record else {}
            try:
                values = validate_configuration(manifest, stored)
            except ValidationError:
                raise ValidationError(
                    {
                        "configuration": ValidationError(
                            "Stored configuration is incompatible with the installed version; a data migration is required.",
                            code="configuration_incompatible",
                        )
                    }
                ) from None
            require_activation_allowed(label, enabled=enabled)
            if record is None:
                record = AppInstallation(
                    organization_id=current_context().organization_id,
                    app_label=label,
                    enabled=enabled,
                    configuration=values,
                )
                record.save()
            else:
                record.enabled = enabled
                record.save(update_fields={"enabled"})
            records[label] = record
            forget_application_states()
            application_changed(record, was_enabled=not enabled)
        if targets:
            forget_application_states(everywhere=True)
            reconcile_profiles()
        return targets


# --- The suite's own configuration in the organization (#1141) ----------------------------------


def _resolved(suite, stored):
    """Every declared field with a value: the stored one when it still fits, else the default.

    Reading never fails on a configuration stored by an older version of the suite; writing
    validates the whole configuration again.
    """
    stored = stored if isinstance(stored, dict) else {}
    values = {}
    for field in suite.configuration_fields:
        value = stored.get(field.name, field.default)
        if type(value) is not field.value_type or (isinstance(value, str) and len(value) > field.max_length):
            value = field.default
        values[field.name] = value
    return values


def suite_settings(suite_id: str) -> dict:
    """``{suite_id, values, revision, locked}`` of the suite in the current organization.

    ``revision`` is the row's (0 before the first write); ``locked`` names the fields the
    platform locked (``suite.<suite_id>.<field>``). Raises ``KeyError`` for a suite not installed.
    """
    from skeleton.tenancy.setting_locks import locked_fields

    from .models import SuiteConfiguration

    suite = get_suite(suite_id)
    record = SuiteConfiguration.objects.filter(suite_id=suite_id).first()
    return {
        "suite_id": suite_id,
        "values": _resolved(suite, record.configuration if record else {}),
        "revision": record.revision if record else 0,
        "locked": locked_fields(f"suite.{suite_id}"),
    }


def _write_settings(suite, record, values):
    from .models import SuiteConfiguration

    if record is None:
        record = SuiteConfiguration(
            organization_id=current_context().organization_id, suite_id=suite.suite_id, configuration=values
        )
        record.save()
    elif record.configuration != values:
        record.configuration = values
        record.save(update_fields={"configuration"})
    return record


@transaction.atomic
def configure_suite_settings(suite_id: str, *, user, configuration, revision):
    """The app manager writes the suite's configuration in the current organization (#1141).

    ``configuration`` is merged over the stored values and validated as a whole by the suite's
    declared fields. Fields ``managed_by: "platform"`` keep their stored value (a different one
    is refused with ``setting_locked``), as do the fields the platform locked. CAS on the row's
    revision (0 before it exists). Raises ``KeyError`` for a suite not installed.
    """
    from skeleton.access.capabilities import APPS_MANAGE, require_capability
    from skeleton.access.services import organization_lock
    from skeleton.tenancy.setting_locks import locked_refusal, require_unlocked

    from .models import SuiteConfiguration

    require_capability(user, APPS_MANAGE)
    suite = get_suite(suite_id)
    if not isinstance(configuration, dict):
        raise ValidationError({"configuration": gettext("Use um objeto com os campos declarados.")})
    with organization_lock(user, capability=APPS_MANAGE):
        record = SuiteConfiguration.objects.select_for_update().filter(suite_id=suite_id).first()
        if type(revision) is not int or revision != (record.revision if record else 0):
            raise ConcurrentUpdate("Suite configuration changed.")
        stored = _resolved(suite, record.configuration if record else {})
        for field in suite.configuration_fields:
            if field.managed_by == "platform" and field.name in configuration:
                if configuration[field.name] != stored[field.name]:
                    raise locked_refusal("configuration")
        values = validate_configuration(suite, {**stored, **configuration})
        require_unlocked(
            {f"suite.{suite_id}.{name}": value for name, value in values.items()},
            field_of={f"suite.{suite_id}.{name}": "configuration" for name in values},
        )
        return _write_settings(suite, record, values)


def merge_suite_settings_by_infrastructure(suite_id: str, values: dict):
    """Merge ``values`` into the suite's configuration in the current organization, without an actor.

    The path of the platform's locks (``suite.<suite_id>.<field>``): validated as a whole by
    the suite's declared fields, under the organization lock.
    """
    from skeleton.access.services import organization_lock

    from .models import SuiteConfiguration

    suite = get_suite(suite_id)
    with organization_lock():
        record = SuiteConfiguration.objects.select_for_update().filter(suite_id=suite_id).first()
        stored = _resolved(suite, record.configuration if record else {})
        return _write_settings(suite, record, validate_configuration(suite, {**stored, **values}))


def suite_settings_provider():
    """Lockable settings of the installed suites: ``suite.<suite_id>.<field>`` (#1141)."""
    from skeleton.tenancy.setting_locks import LockableSetting

    from .app_registry import all_suites
    from .setting_locks import _field_normalize, _kind

    def read(suite_id, name):
        return lambda: suite_settings(suite_id)["values"].get(name)

    def apply(suite_id, name):
        return lambda value: merge_suite_settings_by_infrastructure(suite_id, {name: value})

    for suite in all_suites():
        group = gettext("Suíte %(name)s") % {"name": suite.name}
        for field in suite.configuration_fields:
            yield LockableSetting(
                f"suite.{suite.suite_id}.{field.name}",
                field.label or field.name,
                group,
                _kind(field),
                _field_normalize(suite, field),
                read(suite.suite_id, field.name),
                apply(suite.suite_id, field.name),
            )


def register_suite_setting_provider() -> None:
    from skeleton.tenancy.setting_locks import register_setting_provider

    register_setting_provider("suite", suite_settings_provider)


# --- Navigation grouped by suite (#1141): presentation only ---------------------------------------


def group_by_suite(entries, *, key="app_label"):
    """Split navigation entries into suite groups and standalone entries, without any query.

    Returns ``[{"suite": {suite_id, name, icon_svg} | None, "entries": [...]}]``: one group per
    installed suite that has entries, its members in the manifest's order (entries of one member
    keep their order), then one group with the standalone entries. Without suites: a single group
    with every entry, in its order. Links are never added: only the entries given are placed.
    """
    from .app_registry import all_suites

    standalone = []
    by_suite: dict[str, list] = {}
    for entry in entries:
        if entry.get("suite_id"):  # The suite's own page (settings area): first in its group.
            by_suite.setdefault(entry["suite_id"], []).append(entry)
            continue
        suite = suite_of(entry.get(key, ""))
        if suite is None:
            standalone.append(entry)
        else:
            by_suite.setdefault(suite.suite_id, []).append(entry)
    groups = []
    for suite in all_suites():
        found = by_suite.get(suite.suite_id)
        if not found:
            continue
        order = {label: index for index, label in enumerate(suite_member_labels(suite).values())}
        found.sort(key=lambda entry: -1 if entry.get("suite_id") else order.get(entry.get(key, ""), len(order)))
        groups.append(
            {
                "suite": {"suite_id": suite.suite_id, "name": suite.name, "icon_svg": suite.icon or ""},
                "entries": found,
            }
        )
    if standalone or not groups:
        groups.append({"suite": None, "entries": standalone})
    return groups
