"""Packages of the product and of each organization: one base package and add-ons (#714, #1032).

A package (``AppBundle``) is a **base package** or an **add-on**: a named set of installed apps
with an allowance of members and storage. An organization has at most one base package
(``OrganizationBundle``) and any number of distinct add-ons (``OrganizationAddon``). What the
organization uses follows the packages **in force**:

- apps: the union of the apps of the base package and of every add-on; a change activates the
  apps that enter and deactivates only the ones no package in force still brings. A package may
  cite installed suites (#1142): each brings its required members and the optional ones the
  package lists, resolved against the suite installed now, so a new version of the suite that
  adds or withdraws a member changes what the organizations get (``spread_suite_composition``);
- members: the base package's ``included_members`` plus each add-on's (the limit source
  ``packages``); a base package without members does not limit;
- storage: the base package's ``included_storage_bytes`` plus each add-on's (``quota_for``,
  after the platform's ``StorageQuota`` and billing); a base package without it leaves the
  instance default.

When a change takes effect is the package policy's decision (``skeleton.common.packages``,
registered by billing): without one, everything is now. A scheduled change (a cheaper base, an
add-on leaving at the end of the paid period) is applied by ``apply_due`` (job
``system.packages_due``), one transaction per organization, without asking the policy again.

Every change runs in the target organization's context: without ``actor``, in the system
context the caller opened (the signup, the job, billing); with ``actor`` (the platform
administrator), each function opens ``system_context(reason="platform:apps")`` for the
organization and assigns apps through ``assign_app``/``unassign_app``. Only the platform
administrator writes packages (``save_bundle``) and assigns them.

A new organization receives the default base package (``apply_default_package``, registered as
an ``organization_created`` hook): with billing on, its policy then starts the subscription with
the free months (#1034). The signup chooses another package inside ``skip_default_package()``.

Not ``skeleton.system.packages``: that name is the stable facade of the ``.skapp`` packaging.
``skeleton.system.bundles`` re-exports the names used before #1032.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.common import packages as hooks
from skeleton.common.exceptions import ConcurrentUpdate, MissingTenantContext
from skeleton.common.packages import PackageChange
from skeleton.tenancy.context import current_context, system_context

from .app_registry import all_apps, is_library, required_app_labels

BUNDLE_REASON = "platform:apps"
DUE_REASON = "packages:due"
SUITE_REASON = "packages:suite-composition"
BASE = "base"
ADDON = "addon"
MB = 1_048_576  # 1 MB = 1 MiB, like the GiB of the storage quota.
FIELDS = (
    "code",
    "kind",
    "label",
    "description",
    "apps",
    "suites",
    "position",
    "included_members",
    "included_storage_bytes",
    "is_default",
    "signup_visible",
    "is_active",
)
MAX_INCLUDED_MEMBERS = 2_147_483_647
MAX_INCLUDED_STORAGE_BYTES = 9_223_372_036_854_775_807
logger = logging.getLogger("skeleton.system.packages")


def _require_platform(actor: Any) -> None:
    from skeleton.accounts.platform import require_platform_context

    require_platform_context(actor)


# --------------------------------------------------------------------------- catalog


def _allowance(value: Any, name: str, maximum: int) -> int | None:
    if value is None or value == "":
        return None
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValidationError({name: gettext("Use um inteiro maior ou igual a zero, ou deixe vazio.")})
    return value


def _clean(data: Mapping[str, Any], existing: Any) -> dict[str, Any]:
    unknown = set(data) - set(FIELDS)
    if unknown:
        raise ValidationError({name: gettext("Campo não permitido.") for name in sorted(unknown)})
    values = {name: data.get(name, getattr(existing, name, None)) for name in FIELDS}
    code = values["code"] or ""
    if existing is not None and code != existing.code:
        raise ValidationError({"code": gettext("Não pode ser alterado.")})
    if not isinstance(code, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", code):
        raise ValidationError({"code": gettext("Use letras minúsculas, dígitos e hífen.")})
    # A package created without a kind is a base package (the model default, as before #1032).
    kind = values["kind"] or BASE
    if existing is not None and kind != existing.kind:
        raise ValidationError({"kind": gettext("Não pode ser alterado.")})
    if kind not in (BASE, ADDON):
        raise ValidationError({"kind": gettext("Escolha pacote base ou add-on.")})
    label = values["label"].strip() if isinstance(values["label"], str) else ""
    if not label or len(label) > 200:
        raise ValidationError({"label": gettext("Informe o nome (até 200 caracteres).")})
    description = values["description"] or ""
    if not isinstance(description, str) or len(description) > 2000:
        raise ValidationError({"description": gettext("Use até 2000 caracteres.")})
    apps = values["apps"] or []
    installed = {manifest.app_label for manifest in all_apps()}
    if not isinstance(apps, list | tuple) or not all(isinstance(label, str) for label in apps):
        raise ValidationError({"apps": gettext("Informe a lista de apps.")})
    if len(set(apps)) != len(apps):
        raise ValidationError({"apps": gettext("Uma app aparece mais de uma vez.")})
    missing = sorted(set(apps) - installed)
    if missing:
        raise ValidationError({"apps": gettext("Apps não instaladas: %(apps)s.") % {"apps": ", ".join(missing)}})
    libraries = sorted(label for label in apps if is_library(label))
    if libraries:
        # A library comes with the apps that use it (#792): a package lists apps only.
        message = gettext("Bibliotecas entram com as apps que dependem delas: %(apps)s.")
        raise ValidationError({"apps": ValidationError(message % {"apps": ", ".join(libraries)}, code="library")})
    suites = _clean_suites(values["suites"] or [], existing)
    members = {label for label in apps if _suite_of_member(label)} - set(getattr(existing, "apps", None) or ())
    if members:
        # A member comes only with its suite (#1150): the package cites the suite (#1142).
        message = gettext("Apps de suíte entram pela suíte: %(apps)s.")
        raise ValidationError(
            {"apps": ValidationError(message % {"apps": ", ".join(sorted(members))}, code="suite_member")}
        )
    position = values["position"] or 0
    if type(position) is not int or position < 0:
        raise ValidationError({"position": gettext("Use um inteiro positivo.")})
    members = _allowance(values["included_members"], "included_members", MAX_INCLUDED_MEMBERS)
    storage = _allowance(values["included_storage_bytes"], "included_storage_bytes", MAX_INCLUDED_STORAGE_BYTES)
    is_default = bool(values["is_default"])
    if kind == ADDON and is_default:
        raise ValidationError({"is_default": gettext("Um add-on não pode ser o pacote padrão.")})
    if kind == ADDON and not apps and not suites and not members and not storage:
        raise ValidationError({"apps": gettext("O add-on precisa trazer apps, usuários ou MB.")})
    return {
        "code": code,
        "kind": kind,
        "label": label,
        "description": description.strip(),
        "apps": sorted(apps),
        "suites": suites,
        "position": position,
        "included_members": members,
        "included_storage_bytes": storage,
        "is_default": is_default,
        "signup_visible": bool(values["signup_visible"]),
        "is_active": values["is_active"] is not False,
    }


def _suite_of_member(label: str) -> Any:
    from .app_registry import suite_of

    return suite_of(label)


def _clean_suites(value: Any, existing: Any) -> list[dict[str, Any]]:
    """``[{"suite_id", "optional"}]`` sorted, each an installed suite with optional members of its own.

    An entry stored before its suite was uninstalled is kept unchanged (it brings no app and the
    platform sees a notice); a new or changed entry must name an installed suite.
    """
    from .app_registry import get_suite

    if not isinstance(value, list | tuple):
        raise ValidationError({"suites": gettext("Informe a lista de suítes.")})
    stored = {item["suite_id"]: item for item in (getattr(existing, "suites", None) or []) if isinstance(item, dict)}
    result: dict[str, dict[str, Any]] = {}
    for item in value:
        if (
            not isinstance(item, dict)
            or set(item) - {"suite_id", "optional"}
            or not isinstance(item.get("suite_id"), str)
        ):
            raise ValidationError({"suites": gettext("Cada suíte é {suite_id, optional}.")})
        suite_id = item["suite_id"]
        optional = item.get("optional") or []
        if not isinstance(optional, list | tuple) or not all(isinstance(app_id, str) for app_id in optional):
            raise ValidationError({"suites": gettext("Informe os opcionais pelo app_id.")})
        if suite_id in result:
            raise ValidationError({"suites": gettext("Uma suíte aparece mais de uma vez.")})
        if len(set(optional)) != len(optional):
            raise ValidationError({"suites": gettext("Um opcional aparece mais de uma vez.")})
        entry = {"suite_id": suite_id, "optional": sorted(optional)}
        try:
            suite = get_suite(suite_id)
        except KeyError:
            if stored.get(suite_id) == entry:
                result[suite_id] = entry  # Uninstalled after it was cited: kept as it was.
                continue
            message = gettext("Suíte não instalada: %(suite)s.") % {"suite": suite_id}
            raise ValidationError({"suites": ValidationError(message, code="suite_not_installed")}) from None
        foreign = sorted(set(optional) - set(suite.optional))
        if foreign:
            message = gettext("Não são opcionais da suíte %(suite)s: %(apps)s.")
            raise ValidationError({"suites": message % {"suite": suite_id, "apps": ", ".join(foreign)}})
        result[suite_id] = entry
    return [result[key] for key in sorted(result)]


def uninstalled_suites(bundle: Any) -> list[str]:
    """The suites the package cites that are not installed now (they bring no app)."""
    from .app_registry import get_suite

    missing = []
    for item in bundle.suites or []:
        try:
            get_suite(item["suite_id"])
        except KeyError:
            missing.append(item["suite_id"])
    return missing


@transaction.atomic
def save_bundle(*, actor: Any, data: Mapping[str, Any], sysid: Any = None, expected_revision: int = 0) -> Any:
    """Create (``sysid=None``) or change a package with CAS; at most one default, always a base package."""
    from .models import AppBundle

    _require_platform(actor)
    existing = None
    if sysid is not None:
        existing = AppBundle.objects.select_for_update().filter(pk=sysid).first()
        if existing is None or type(expected_revision) is not int or existing.revision != expected_revision:
            raise ConcurrentUpdate("Bundle changed.")
    values = _clean(data, existing)
    try:
        with transaction.atomic():
            if existing is None:
                row = AppBundle(**values)
                row.save()
                return row
            before = set(bundle_apps(existing))
            changed = {name for name, value in values.items() if getattr(existing, name) != value}
            for name in changed:
                setattr(existing, name, values[name])
            if changed:
                existing.save(update_fields=changed)
    except IntegrityError:
        raise ValidationError({"code": gettext("Já existe um pacote com este código ou outro padrão.")}) from None
    after = set(bundle_apps(existing))
    if before != after:
        _spread_apps(existing, after - before, before - after)
    return existing


def _spread_apps(bundle: Any, entering: set[str], leaving: set[str]) -> None:
    """The content of a package changes for every organization that has it in force (#1031).

    Each organization with ``bundle`` as its base package or as a live add-on gets the apps that
    entered and loses the ones that left and that no other package in force brings, in its own
    context and under its package lock. A refusal is logged per app, never raised: the package
    is saved for everyone. A scheduled base package is not in force yet and is left alone.
    """
    from skeleton.tenancy.models import Organization

    from .models import OrganizationAddon, OrganizationBundle

    if bundle.kind == BASE:
        ids = OrganizationBundle.objects.filter(bundle=bundle).values_list("bundled_organization_id", flat=True)
    else:
        ids = OrganizationAddon.objects.filter(bundle=bundle).values_list("addon_organization_id", flat=True)
    for organization in Organization.objects.filter(pk__in=list(ids), is_active=True).order_by("pk"):
        with system_context(reason=BUNDLE_REASON, organization_id=organization.pk):
            _lock(organization)
            in_force = package_apps(organization_packages(organization.pk))
            _enter_apps(organization, entering & in_force)
            _leave_apps(leaving - in_force)


# --------------------------------------------------------------------------- what an organization has


@dataclass(frozen=True)
class Packages:
    """The packages of one organization: the base package, the add-ons and what is scheduled.

    ``addon_ends`` maps the id of an add-on leaving at the end of the period to that instant.
    """

    base: Any = None
    addons: tuple[Any, ...] = ()
    scheduled_base: Any = None
    scheduled_for: datetime | None = None
    addon_ends: Mapping[UUID, datetime] = field(default_factory=dict)


def organization_packages(organization_id: Any, *, at: datetime | None = None) -> Packages:
    """The live base package and add-ons of an organization (global rows, filtered by organization).

    With ``at``, the packages in force at that instant: an add-on that starts later or ended
    by then is left out, and a base change scheduled by then counts as applied. Removed rows
    are history and never count.
    """
    from django.db.models import Q

    from .models import OrganizationAddon, OrganizationBundle

    row = (
        OrganizationBundle.objects.select_related("bundle", "scheduled_bundle")
        .filter(bundled_organization_id=organization_id)
        .first()
    )
    rows = OrganizationAddon.objects.select_related("bundle").filter(addon_organization_id=organization_id)
    if at is not None:
        rows = rows.filter(starts_at__lte=at).filter(Q(ends_at__isnull=True) | Q(ends_at__gt=at))
    rows = rows.order_by("bundle__position", "bundle__label", "bundle__code")
    base = row.bundle if row is not None else None
    if at is not None and row is not None and row.scheduled_for is not None and row.scheduled_for <= at:
        base = row.scheduled_bundle
    addons = tuple(rows)
    return Packages(
        base=base,
        addons=tuple(item.bundle for item in addons),
        scheduled_base=row.scheduled_bundle if row is not None else None,
        scheduled_for=row.scheduled_for if row is not None else None,
        addon_ends={item.bundle_id: item.ends_at for item in addons if item.ends_at is not None},
    )


def bundle_of(organization_id: Any) -> Any:
    """The organization's base package, or ``None``."""
    from .models import OrganizationBundle

    row = OrganizationBundle.objects.select_related("bundle").filter(bundled_organization_id=organization_id).first()
    return row.bundle if row is not None else None


def bundle_apps(bundle: Any) -> list[str]:
    """The apps of a package, sorted: its ``apps`` and the members its suites bring (#1142).

    A cited suite brings its required members and the optional ones the package lists, as the
    suite installed now has them; an uninstalled suite brings nothing. A library label stored
    before #792 is ignored (it follows its dependents).
    """
    from .app_registry import get_suite, suite_member_labels

    labels = {label for label in bundle.apps if not is_library(label)}
    for item in getattr(bundle, "suites", None) or []:
        try:
            suite = get_suite(item["suite_id"])
        except KeyError:
            continue
        chosen = set(item.get("optional") or ())
        for app_id, label in suite_member_labels(suite).items():
            if app_id in suite.required or app_id in chosen:
                labels.add(label)
    return sorted(labels)


def package_apps(packages: Packages) -> set[str]:
    """The union of the apps of the base package and of the add-ons (never a library)."""
    bundles = ([packages.base] if packages.base is not None else []) + list(packages.addons)
    return {label for bundle in bundles for label in bundle_apps(bundle)}


def _included(packages: Packages, name: str) -> int | None:
    base = packages.base
    if base is None or getattr(base, name) is None:
        return None
    return int(getattr(base, name)) + sum(int(getattr(addon, name) or 0) for addon in packages.addons)


def included_members(packages: Packages) -> int | None:
    """Members of the base package plus each add-on's; ``None`` (no limit) when the base sets none."""
    return _included(packages, "included_members")


def included_storage_bytes(packages: Packages) -> int | None:
    """Storage of the base package plus each add-on's; ``None`` (instance default) when the base sets none."""
    return _included(packages, "included_storage_bytes")


def _ordered(labels: set[str]) -> list[str]:
    """Labels with their dependencies first; libraries follow the apps and are left out (#792)."""
    result: list[str] = []
    for label in sorted(labels):
        for item in [*required_app_labels(label), label]:
            if item not in result:
                result.append(item)
    return result


# --------------------------------------------------------------------------- changes


@contextmanager
def _organization_scope(organization: Any, actor: Any) -> Iterator[None]:
    """The target organization's context: opened for the platform, required from everyone else."""
    if actor is not None:
        _require_platform(actor)
        with system_context(reason=BUNDLE_REASON, organization_id=organization.pk):
            yield
        return
    if current_context().organization_id != organization.pk:
        raise MissingTenantContext("A package change runs in the target organization's context.")
    yield


def _lock(organization: Any) -> None:
    """Serialize the package changes of one organization on its row (the same order as the quota)."""
    from skeleton.tenancy.models import Organization

    Organization.all_objects.select_for_update(no_key=True).filter(pk=organization.pk).values_list(
        "pk", flat=True
    ).first()


def _require_kind(bundle: Any, kind: str, *, live: bool = True) -> None:
    if bundle is None or bundle.kind != kind:
        message = gettext("Escolha um pacote base.") if kind == BASE else gettext("Escolha um add-on.")
        raise ValidationError({"bundle": ValidationError(message, code="wrong_kind")})
    if live and (not bundle.is_active or bundle.deleted_at is not None):
        raise ValidationError({"bundle": gettext("Escolha um pacote ativo.")})


def _notify(organization: Any, change: PackageChange) -> None:
    policy = hooks.package_policy()
    if policy is not None:
        policy.after_change(organization.pk, change)


def _codes(error: ValidationError) -> list[str]:
    items = (
        [item for values in error.error_dict.values() for item in values]
        if hasattr(error, "error_dict")
        else error.error_list
    )
    return sorted({str(item.code or "invalid") for item in items})


def _enter_apps(organization: Any, labels: set[str]) -> None:
    """Activate ``labels`` in the organization of the context (no actor); a refusal is logged, never raised."""
    from .applications import _activate_by_infrastructure, activate_for_entitlement
    from .availability import grant_by_infrastructure

    gated = hooks.gates_apps()
    for label in _ordered(labels):
        try:
            with transaction.atomic():
                if gated:
                    # Billing decides access: the entitlement opens the app (#396).
                    activate_for_entitlement(label)
                else:
                    grant_by_infrastructure(label, organization)
                    _activate_by_infrastructure(label)
        except ValidationError as error:
            logger.info("packages.app_not_activated", extra={"app_label": label, "codes": _codes(error)})


def _leave_apps(labels: set[str]) -> None:
    """Deactivate ``labels`` in the organization of the context (no actor), dependents first.

    With a policy that gates apps (billing on), nothing: the entitlement closes the app and
    keeps its activation, so contracting it again opens it as it was.
    """
    from .applications import _deactivate_by_infrastructure

    if hooks.gates_apps():
        return
    for label in reversed(_ordered(labels)):
        if label not in labels:
            continue
        try:
            with transaction.atomic():
                _deactivate_by_infrastructure(label)
        except ValidationError as error:
            logger.info("packages.app_not_deactivated", extra={"app_label": label, "codes": _codes(error)})


def _move_by_platform(actor: Any, organization: Any, entering: set[str], leaving: set[str]) -> None:
    """The platform assigns the apps that enter and withdraws the ones that leave (#699)."""
    from skeleton.common.exceptions import ApplicationNotEntitled

    from .applications import application_states, assign_app, unassign_app

    with system_context(reason="platform:organization-inspect", organization_id=organization.pk):
        effective = {label for label, state in application_states().items() if state["effective"]}
    try:
        for label in sorted(entering - effective):
            assign_app(label, user=actor, organization_id=organization.pk)
        for label in reversed(_ordered(leaving)):
            if label in leaving:
                unassign_app(label, user=actor, organization_id=organization.pk)
    except ApplicationNotEntitled as refused:
        message = gettext("App paga: use a cobrança da organização.")
        raise ApplicationNotEntitled({"bundle": ValidationError(message, code="app_not_entitled")}) from refused


def record_bundle(organization: Any, bundle: Any) -> Any:
    """Record the organization's base package (restoring a removed row) without touching its apps.

    A recorded change clears a scheduled one.
    """
    from .models import OrganizationBundle

    row = OrganizationBundle.all_objects.filter(bundled_organization=organization).first()
    if row is None:
        row = OrganizationBundle(bundled_organization=organization, bundle=bundle)
        row.save()
        return row
    if row.deleted_at is not None:
        row.restore()
    changed = set()
    if row.bundle_id != bundle.pk:
        row.bundle = bundle
        changed.add("bundle")
    if row.scheduled_bundle_id is not None or row.scheduled_for is not None:
        row.scheduled_bundle = None
        row.scheduled_for = None
        changed |= {"scheduled_bundle", "scheduled_for"}
    if changed:
        row.save(update_fields=changed)
    return row


@transaction.atomic
def change_base(
    organization: Any, bundle: Any, *, actor: Any = None, lock_apps: bool = False, now: datetime | None = None
) -> Any:
    """Give the organization the base package ``bundle``, now or at the instant the policy says.

    Now: the apps that enter are activated and the ones no package in force still brings are
    deactivated; ``OrganizationBundle`` is recorded and a scheduled change is cleared. Later: the
    change is scheduled on ``OrganizationBundle`` (``apply_due`` applies it). Choosing the
    current base package again cancels a scheduled change. With ``actor`` (the platform),
    ``lock_apps`` also locks the apps of the packages on (#701). Returns the ``OrganizationBundle``.
    """
    from .models import OrganizationBundle

    _require_kind(bundle, BASE)
    now = now or timezone.now()
    with _organization_scope(organization, actor):
        _lock(organization)
        row = OrganizationBundle.objects.filter(bundled_organization=organization).first()
        previous_id = row.bundle_id if row is not None else None
        if row is not None and previous_id == bundle.pk:
            if row.scheduled_bundle_id is not None:
                scheduled_id = row.scheduled_bundle_id
                row = record_bundle(organization, bundle)
                _notify(organization, PackageChange(hooks.BASE_UNSCHEDULED, scheduled_id, previous_id, now))
                return row
            # The same package again: bring back the apps of the packages in force (a repair).
            entering, leaving = package_apps(organization_packages(organization.pk)), set()
        else:
            policy = hooks.package_policy()
            when = (
                policy.change_effective_at(organization.pk, old_bundle_id=previous_id, new_bundle_id=bundle.pk, now=now)
                if policy is not None
                else None
            )
            if row is not None and when is not None and when > now:
                row.scheduled_bundle = bundle
                row.scheduled_for = when
                row.save(update_fields={"scheduled_bundle", "scheduled_for"})
                _notify(organization, PackageChange(hooks.BASE_SCHEDULED, bundle.pk, previous_id, when))
                return row
            before = package_apps(organization_packages(organization.pk))
            row = record_bundle(organization, bundle)
            after = package_apps(organization_packages(organization.pk))
            # Billing starts its items before the apps enter: an entitled app needs them (#396).
            _notify(organization, PackageChange(hooks.BASE, bundle.pk, previous_id, now))
            entering, leaving = after - before, before - after
        if actor is None:
            _enter_apps(organization, entering)
            _leave_apps(leaving)
    if actor is not None:
        _move_by_platform(actor, organization, entering, leaving)
        if lock_apps:
            _lock_apps(actor, organization, package_apps(organization_packages(organization.pk)), leaving)
    return row


@transaction.atomic
def add_addon(organization: Any, bundle: Any, *, actor: Any = None, now: datetime | None = None) -> Any:
    """Contract the add-on ``bundle`` now: its new apps enter. Undoes a scheduled removal of it.

    Refused with ``already_contracted`` when the organization has it. Returns the ``OrganizationAddon``.
    """
    from .models import OrganizationAddon

    _require_kind(bundle, ADDON)
    now = now or timezone.now()
    with _organization_scope(organization, actor):
        _lock(organization)
        row = OrganizationAddon.objects.filter(addon_organization=organization, bundle=bundle).first()
        if row is not None:
            if row.ends_at is None:
                message = gettext("A organização já tem este add-on.")
                raise ValidationError({"bundle": ValidationError(message, code="already_contracted")})
            row.ends_at = None
            row.save(update_fields={"ends_at"})
            _notify(organization, PackageChange(hooks.ADDON_REMOVAL_UNSCHEDULED, bundle.pk, None, now))
            return row
        before = package_apps(organization_packages(organization.pk))
        row = OrganizationAddon(addon_organization=organization, bundle=bundle, starts_at=now)
        row.save()
        after = package_apps(organization_packages(organization.pk))
        _notify(organization, PackageChange(hooks.ADDON_ADDED, bundle.pk, None, now))
        entering = after - before
        if actor is None:
            _enter_apps(organization, entering)
    if actor is not None:
        _move_by_platform(actor, organization, entering, set())
    return row


def _end_addon(row: Any, now: datetime) -> None:
    """The add-on leaves: ``ends_at`` (never before it started) and a soft delete."""
    ends_at = row.ends_at if row.ends_at is not None and row.ends_at <= now else max(now, row.starts_at)
    if row.ends_at != ends_at:
        row.ends_at = ends_at
        row.save(update_fields={"ends_at"})
    row.delete()


@transaction.atomic
def remove_addon(organization: Any, bundle: Any, *, actor: Any = None, now: datetime | None = None) -> Any:
    """Remove the add-on ``bundle`` now or at the instant the policy says (a removal already scheduled stays).

    Now: the apps no other package in force brings leave. Refused with ``not_contracted`` when
    the organization does not have it. Returns the ``OrganizationAddon``.
    """
    from .models import OrganizationAddon

    _require_kind(bundle, ADDON, live=False)
    now = now or timezone.now()
    with _organization_scope(organization, actor):
        _lock(organization)
        row = OrganizationAddon.objects.filter(addon_organization=organization, bundle=bundle).first()
        if row is None:
            message = gettext("A organização não tem este add-on.")
            raise ValidationError({"bundle": ValidationError(message, code="not_contracted")})
        if row.ends_at is not None and row.ends_at > now:
            return row  # Already scheduled.
        policy = hooks.package_policy()
        when = (
            policy.removal_effective_at(organization.pk, bundle_id=bundle.pk, now=now)
            if policy is not None and row.ends_at is None  # A removal already due is not asked again.
            else None
        )
        if when is not None and when > now:
            row.ends_at = max(when, row.starts_at)
            row.save(update_fields={"ends_at"})
            _notify(organization, PackageChange(hooks.ADDON_REMOVAL_SCHEDULED, bundle.pk, None, row.ends_at))
            return row
        before = package_apps(organization_packages(organization.pk))
        _end_addon(row, now)
        after = package_apps(organization_packages(organization.pk))
        _notify(organization, PackageChange(hooks.ADDON_REMOVED, bundle.pk, None, row.ends_at))
        leaving = before - after
        if actor is None:
            _leave_apps(leaving)
    if actor is not None:
        _move_by_platform(actor, organization, set(), leaving)
    return row


def _apply_due_organization(organization_id: Any, now: datetime) -> int:
    """Apply what is due in the organization of the context; the policy is not asked again."""
    from skeleton.tenancy.models import Organization

    from .models import OrganizationAddon, OrganizationBundle

    organization = Organization.all_objects.get(pk=organization_id)
    _lock(organization)
    before = package_apps(organization_packages(organization_id))
    changes = []
    row = (
        OrganizationBundle.objects.select_for_update()
        .filter(bundled_organization_id=organization_id, scheduled_for__lte=now)
        .first()
    )
    if row is not None:
        previous_id, target_id, at = row.bundle_id, row.scheduled_bundle_id, row.scheduled_for
        row.bundle_id = target_id
        row.scheduled_bundle = None
        row.scheduled_for = None
        row.save(update_fields={"bundle", "scheduled_bundle", "scheduled_for"})
        changes.append(PackageChange(hooks.BASE, target_id, previous_id, at, applied_schedule=True))
    addons = OrganizationAddon.objects.select_for_update().filter(addon_organization_id=organization_id)
    for addon in addons.filter(ends_at__lte=now).order_by("ends_at", "sysid"):
        _end_addon(addon, now)
        changes.append(PackageChange(hooks.ADDON_REMOVED, addon.bundle_id, None, addon.ends_at, applied_schedule=True))
    after = package_apps(organization_packages(organization_id))
    for change in changes:
        _notify(organization, change)
    _enter_apps(organization, after - before)
    _leave_apps(before - after)
    return len(changes)


def apply_due(*, now: datetime | None = None) -> int:
    """Apply the base changes and add-on removals due by ``now``; returns how many were applied.

    Called outside any context (the job ``system.packages_due``): the organizations are
    materialized first, then each one is applied in its own system context and transaction, so
    one failure never undoes or stops the others.
    """
    from .models import OrganizationAddon, OrganizationBundle

    now = now or timezone.now()
    with system_context(reason=DUE_REASON):
        organizations = set(
            OrganizationBundle.objects.filter(scheduled_for__lte=now).values_list("bundled_organization_id", flat=True)
        ) | set(OrganizationAddon.objects.filter(ends_at__lte=now).values_list("addon_organization_id", flat=True))
    applied = 0
    for organization_id in sorted(organizations, key=str):
        try:
            with system_context(reason=DUE_REASON, organization_id=organization_id):
                applied += _apply_due_organization(organization_id, now)
        except Exception:  # noqa: BLE001 - one organization never stops the others; retried next hour
            logger.warning("packages.due_failed", extra={"event": "packages.due_failed"}, exc_info=True)
    return applied


def spread_suite_composition(suite_id: str, entering: set[str], leaving: set[str]) -> int:
    """A new version of a suite added or withdrew members (#1142): spread it to the organizations.

    Every active organization with a package in force that cites ``suite_id`` gets the members
    that entered and its packages bring (required ones, or optional ones the package lists) and
    loses the ones that left and that no package in force still brings, by the paths of any
    package change. Called by the job ``system.suite_composition`` outside any context: the
    organizations are materialized first, then each one runs in its own system context and
    transaction, and one failure never stops the others. Returns how many were visited.
    """
    from skeleton.tenancy.models import Organization

    from .app_registry import all_apps
    from .models import AppBundle, OrganizationAddon, OrganizationBundle

    with system_context(reason=SUITE_REASON):
        bundles = [
            bundle.pk
            for bundle in AppBundle.objects.all()
            if any(isinstance(item, dict) and item.get("suite_id") == suite_id for item in bundle.suites or [])
        ]
        if not bundles:
            return 0
        organizations = set(
            OrganizationBundle.objects.filter(bundle_id__in=bundles).values_list("bundled_organization_id", flat=True)
        ) | set(OrganizationAddon.objects.filter(bundle_id__in=bundles).values_list("addon_organization_id", flat=True))
        active = set(Organization.all_objects.filter(pk__in=organizations, is_active=True).values_list("pk", flat=True))
    registered = {manifest.app_label for manifest in all_apps()}
    visited = 0
    for organization_id in sorted(active, key=str):
        try:
            with system_context(reason=SUITE_REASON, organization_id=organization_id):
                organization = Organization.all_objects.get(pk=organization_id)
                _lock(organization)
                in_force = package_apps(organization_packages(organization_id))
                _enter_apps(organization, entering & in_force)
                # A member whose code left is closed by the retained-app path of the sync.
                _leave_apps((leaving - in_force) & registered)
            visited += 1
        except Exception:  # noqa: BLE001 - one organization never stops the others; the job retries
            logger.warning("packages.suite_composition_failed", extra={"event": "packages.suite_failed"}, exc_info=True)
    return visited


# --------------------------------------------------------------------------- the platform


_skip_default: ContextVar[bool] = ContextVar("skeleton_skip_default_package", default=False)


@contextmanager
def skip_default_package() -> Iterator[None]:
    """Create organizations in the block without the default package (the signup chooses one)."""
    token = _skip_default.set(True)
    try:
        yield
    finally:
        _skip_default.reset(token)


def default_bundle() -> Any:
    """The live, active default base package, or ``None``."""
    from .models import AppBundle

    return AppBundle.objects.filter(kind=BASE, is_default=True, is_active=True).first()


def apply_default_package(organization: Any) -> Any:
    """Give a new organization the default base package (``organization_created`` hook).

    Nothing inside ``skip_default_package()``, when the organization already has a base package
    or when there is no active default. Runs in the organization's system context, as
    infrastructure (no actor): with billing on, the package policy starts the subscription.
    """
    from .models import OrganizationBundle

    if _skip_default.get():
        return None
    bundle = default_bundle()
    if bundle is None or OrganizationBundle.objects.filter(bundled_organization=organization).exists():
        return None
    return change_base(organization, bundle)


def apply_bundle(organization: Any, bundle: Any, *, actor: Any = None, lock_apps: bool = False) -> Any:
    """The base package of an organization (#714); kept for callers before #1032, see ``change_base``."""
    return change_base(organization, bundle, actor=actor, lock_apps=lock_apps)


def _lock_apps(actor: Any, organization: Any, keep: set[str], leaving: set[str]) -> None:
    from skeleton.tenancy.models import OrganizationSettingLock
    from skeleton.tenancy.setting_locks import lock_setting, unlock_setting

    locks = {row.key: row for row in OrganizationSettingLock.objects.filter(locked_organization=organization)}
    reason = gettext("Pacote de apps do nível contratado.")
    for label in sorted(keep):
        key = f"apps.{label}.enabled"
        current = locks.get(key)
        lock_setting(
            actor=actor,
            organization=organization,
            key=key,
            value=True,
            reason=reason,
            expected_revision=current.revision if current is not None else 0,
        )
    for label in sorted(leaving):
        current = locks.get(f"apps.{label}.enabled")
        if current is not None:
            unlock_setting(actor=actor, organization=organization, key=current.key, expected_revision=current.revision)


def _active_organization(organization_id: Any) -> Any:
    from skeleton.tenancy.models import Organization

    organization = Organization.objects.filter(pk=organization_id, is_active=True).first()
    if organization is None:
        raise ValidationError({"organization": gettext("Organização indisponível.")})
    return organization


@transaction.atomic
def assign_bundle(*, actor: Any, organization_id: Any, bundle: Any, lock_apps: bool = False) -> Any:
    """The platform gives an organization a base package (or changes it), in one transaction."""
    _require_platform(actor)
    _require_kind(bundle, BASE)
    return change_base(_active_organization(organization_id), bundle, actor=actor, lock_apps=lock_apps)


@transaction.atomic
def assign_addon(*, actor: Any, organization_id: Any, bundle: Any) -> Any:
    """The platform contracts an add-on for an organization."""
    _require_platform(actor)
    return add_addon(_active_organization(organization_id), bundle, actor=actor)


@transaction.atomic
def unassign_addon(*, actor: Any, organization_id: Any, bundle: Any) -> Any:
    """The platform removes an add-on of an organization (now or at the end of the period)."""
    _require_platform(actor)
    return remove_addon(_active_organization(organization_id), bundle, actor=actor)


@dataclass(frozen=True)
class BundlePreview:
    entering: tuple[str, ...]
    leaving: tuple[str, ...]
    members_before: int | None
    members_after: int | None
    members_used: int
    # Storage quota in bytes before and after (None: unlimited).
    storage_before: int | None = None
    storage_after: int | None = None

    @property
    def over_limit(self) -> bool:
        return self.members_after is not None and self.members_used > self.members_after


def bundle_change_preview(*, actor: Any, organization_id: Any, bundle: Any) -> BundlePreview:
    """What ``bundle`` changes: apps in and out, members and storage before and after (no write).

    A base package replaces the current one; an add-on is added to the ones the organization has.
    The apps that leave are only the ones no add-on in force still brings.
    """
    from skeleton.access.administration import read_only_inspection
    from skeleton.accounts.platform import require_context_actor, require_platform_admin
    from skeleton.common.limits import LimitContribution, combine_contributions
    from skeleton.files.quota import quota_for

    from .applications import application_states
    from .limits import MEMBERS, PACKAGES_SOURCE, limit_status, live_override
    from .models import AppAvailability

    require_platform_admin(actor)
    require_context_actor(actor)
    current = organization_packages(organization_id)
    target = (
        replace(current, addons=(*current.addons, bundle)) if bundle.kind == ADDON else replace(current, base=bundle)
    )
    with (
        system_context(reason="platform:organization-inspect", organization_id=organization_id),
        read_only_inspection("default"),
    ):
        effective = {
            label for label, state in application_states().items() if state["effective"] and not state["library"]
        }
        status = limit_status(MEMBERS)
        storage_before, overridden = quota_for(organization_id)
        storage_after = storage_before if overridden else quota_for(organization_id, packages=target)[0]
    apps = package_apps(target)
    leaving = package_apps(current) - apps
    after_apps = (effective - leaving) | apps
    # The other sources stay as they are (the platform's bonus, billing's members above the
    # allowance, #1037); the packages and the apps are recalculated for the target.
    others = [
        item for item in status.contributions if not item.source.startswith("app:") and item.source != PACKAGES_SOURCE
    ]
    members = included_members(target)
    rows = dict(AppAvailability.objects.filter(app_label__in=after_apps).values_list("app_label", "limits"))
    adds = {label: int((rows.get(label) or {}).get(MEMBERS, 0) or 0) for label in sorted(after_apps)}
    override = live_override(organization_id, MEMBERS)
    after = (
        override.value
        if override is not None and override.mode == "fixed"
        else combine_contributions(
            status.base,
            [
                *others,
                *([LimitContribution(PACKAGES_SOURCE, members)] if members is not None else []),
                *(LimitContribution(f"app:{label}", amount) for label, amount in adds.items() if amount),
            ],
        )
    )
    return BundlePreview(
        entering=tuple(sorted(apps - effective)),
        leaving=tuple(sorted(leaving & effective)),
        members_before=status.limit,
        members_after=after,
        members_used=status.used,
        storage_before=storage_before,
        storage_after=storage_after,
    )
