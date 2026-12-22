"""Tenant activation is a server-side authorization gate, not a schema installer."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils.translation import gettext

from skeleton.common.exceptions import ApplicationUnavailable, ConcurrentUpdate, MissingTenantContext
from skeleton.tenancy.context import current_context

from .app_registry import (
    all_apps,
    dependent_app_labels,
    effective_map,
    get_app,
    is_library,
    require_not_library,
    required_app_labels,
    validate_configuration,
    validate_dependencies,
)

_MEMO = "skeleton.system.application_states"
_STALE = object()  # A write happened in this request: stop memoizing (a savepoint may roll it back).


def _memo_key():
    context = current_context()
    return (_MEMO, context.using, context.organization_id)


def forget_application_states(*, everywhere=False):
    """Stop memoizing states in this request after a write (activation here, availability anywhere)."""
    from skeleton.tenancy.context import request_cache

    cache = request_cache()
    if cache is None:
        return
    if everywhere:
        cache[(_MEMO, "global")] = _STALE
    cache[_memo_key()] = _STALE


def _load_states():
    from .availability import offer_and_availability
    from .models import AppInstallation

    manifests = all_apps()
    # A library has no availability nor activation of its own (#792): its state is derived below.
    labels = [manifest.app_label for manifest in manifests if not manifest.library]
    # Effective availability (#395): offered by the platform and, with billing, paid for.
    offered, available = offer_and_availability(labels)
    records = {record.app_label: record for record in AppInstallation.objects.filter(app_label__in=labels)}
    states = {}
    for manifest in manifests:
        if manifest.library:
            states[manifest.app_label] = _library_state(manifest)
            continue
        record = records.get(manifest.app_label)
        stored = record.configuration if record else {}
        try:
            configuration, configuration_valid = validate_configuration(manifest, stored), True
        except ValidationError:
            # The stored value no longer fits the manifest (#251): show the defaults, close the app
            # in this organization and never rewrite the row over HTTP (a data migration fixes it).
            configuration, configuration_valid = validate_configuration(manifest, {}), False
        states[manifest.app_label] = {
            "app_label": manifest.app_label,
            "available": available[manifest.app_label],
            # Offered by the platform but not contracted: the apps page offers to contract it (#404).
            "contract_required": offered[manifest.app_label] and not available[manifest.app_label],
            "label": manifest.label,
            "description": manifest.description,
            "app_id": manifest.app_id,
            "version": manifest.version,
            # Closed by default (#22): the obsolete manifest default_enabled no longer activates anything.
            "enabled": record.enabled if record else False,
            "configuration": configuration,
            "configuration_valid": configuration_valid,
            "revision": record.revision if record else 0,
            "sysid": str(record.pk) if record else None,
            "library": False,
        }
    effective = effective_map(
        {
            label: state["available"] and state["enabled"] and state["configuration_valid"]
            for label, state in states.items()
            if not state["library"]
        }
    )
    for label, state in states.items():
        state["effective"] = effective[label]
        if state["library"]:
            state["available"] = state["enabled"] = effective[label]
            state["used_by"] = [dependent for dependent in dependent_app_labels(label) if effective.get(dependent)]
    return states


def _library_state(manifest):
    """The fixed part of a library's state; ``available``, ``enabled`` and ``effective`` are derived."""
    return {
        "app_label": manifest.app_label,
        "available": False,
        "contract_required": False,
        "label": manifest.label,
        "description": manifest.description,
        "app_id": manifest.app_id,
        "version": manifest.version,
        "enabled": False,
        "configuration": {},
        "configuration_valid": True,
        "revision": 0,
        "sysid": None,
        "library": True,
        "used_by": [],
    }


def application_states():
    """Availability, activation and configuration of every installed app in the current tenant.

    A fixed number of queries whatever the number of apps (availability, grants and
    installations), memoized for the current request only and never across requests.
    """
    from skeleton.tenancy.context import request_cache

    if current_context().organization_id is None:
        raise MissingTenantContext("Application state requires tenant context.")
    cache = request_cache()
    key = _memo_key()
    if cache is None or cache.get(key) is _STALE or cache.get((_MEMO, "global")) is _STALE:
        return _load_states()
    if key not in cache:
        cache[key] = _load_states()
    return cache[key]


def application_state(app_label):
    get_app(app_label)  # KeyError for an app that is not installed, as before.
    state = application_states()[app_label]
    return {**state, "configuration": dict(state["configuration"])}


def require_application_enabled(app_label):
    try:
        manifest = get_app(app_label)
    except KeyError:
        return  # The core has no optional tenant activation contract.
    states = application_states()
    if manifest.library:
        # A library is usable while an effective app depends on it (#792); otherwise it is closed
        # exactly like an unavailable app.
        state = states.get(manifest.app_label)
        if state is None or not state["effective"]:
            raise ApplicationUnavailable(gettext("O aplicativo não está disponível para esta organização."))
        return
    # Transitive: a dependency's own disabled or unavailable dependency also closes this application.
    # Libraries follow the app (#792), so only the apps it requires have a gate of their own.
    for label in (manifest.app_label, *required_app_labels(manifest.app_label)):
        state = states.get(label)
        dependency = label != manifest.app_label
        if state is None or not state["available"]:
            raise ApplicationUnavailable(
                "Application dependency is unavailable."
                if dependency
                else gettext("O aplicativo não está disponível para esta organização.")
            )
        if not state["configuration_valid"]:
            raise PermissionDenied(
                "Application dependency configuration is incompatible."
                if dependency
                else "Application configuration is incompatible with the installed version."
            )
        if not state["enabled"]:
            raise PermissionDenied(
                gettext("Uma dependência do aplicativo está desativada.")
                if dependency
                else gettext("O aplicativo está desativado nesta organização.")
            )


def reconcile_profiles():
    """The access profiles of the apps follow the activation just written (#1059), in this transaction."""
    from skeleton.access.profiles import reconcile_app_profiles

    reconcile_app_profiles(organization_id=current_context().organization_id)


def require_activation_allowed(app_label, *, enabled):
    """Raise ValidationError unless the current organization may switch ``app_label`` to ``enabled`` (#282).

    No actor authorization here: callers authorize first (configure_application) or run as
    infrastructure under system_context (CLI). Reads the organization of the current context.
    """
    from skeleton.common.exceptions import ApplicationNotEntitled

    from .availability import offer_and_availability

    require_not_library(app_label, field="enabled")
    forget_application_states()
    available = {}
    if enabled:
        # The app and its whole dependency closure; libraries follow the app (#792).
        offered, available = offer_and_availability([app_label, *required_app_labels(app_label)])
        if all(offered.values()):
            missing = [label for label, ok in available.items() if not ok]
            if missing:
                # Offered by the platform but not paid for (#395): the surfaces offer to contract it.
                names = ", ".join(get_app(label).label for label in missing)
                raise ApplicationNotEntitled(
                    {
                        "enabled": ValidationError(
                            gettext("Contrate o aplicativo para ativá-lo: %(names)s.") % {"names": names},
                            code="app_not_entitled",
                        )
                    }
                )
    if enabled and not all(available.values()):
        # Disabling stays allowed so an organization can close an app the platform withdrew.
        raise ValidationError(
            {
                "enabled": ValidationError(
                    gettext("O aplicativo não está disponível para esta organização."), code="app_unavailable"
                )
            }
        )
    if enabled:
        pending = [label for label in required_app_labels(app_label) if not application_state(label)["enabled"]]
        if pending:
            names = ", ".join(get_app(label).label for label in pending)
            raise ValidationError(
                {"enabled": gettext("Ative antes os aplicativos exigidos: %(names)s.") % {"names": names}}
            )
    else:
        blocking = [label for label in dependent_app_labels(app_label) if application_state(label)["enabled"]]
        if blocking:
            names = ", ".join(get_app(label).label for label in blocking)
            raise ValidationError(
                {"enabled": gettext("Desative antes os aplicativos dependentes: %(names)s.") % {"names": names}}
            )


@transaction.atomic
def activate_for_entitlement(app_label):
    """Turn ``app_label`` on in the current organization because billing granted the right (#396).

    Infrastructure only (``system_context`` of the organization, no actor): the same lock,
    availability and dependency checks as ``configure_application``, the stored configuration
    kept (defaults for a first activation) and the same ``app.enabled`` event. Already enabled
    is a no-op; a refusal raises ``ValidationError``.
    """
    return _activate_by_infrastructure(app_label)


def _activate_by_infrastructure(app_label):
    """The activation shared by billing (#396) and the platform (#699), in the current organization.

    A member of a suite (#1150) comes on with the suite: its required members first, then the
    app itself when it is an optional member.
    """
    from .app_registry import suite_of
    from .suites import suite_members

    suite = suite_of(app_label)
    if suite is None:
        return _activate_one(app_label)
    members = suite_members(suite.suite_id)
    record = None
    for label in (*members.required, *((app_label,) if app_label in members.optional else ())):
        record = _activate_one(label)
    return record if app_label in members.optional else _activate_one(app_label)


def _activate_one(app_label):
    from skeleton.access.services import organization_lock
    from skeleton.events.core_events import application_changed

    from .models import AppInstallation

    manifest = get_app(app_label)
    require_not_library(app_label)
    with organization_lock():
        record = AppInstallation.objects.filter(app_label=app_label).first()
        if record is not None and record.enabled:
            return record
        values = validate_configuration(manifest, record.configuration if record else {})
        require_activation_allowed(app_label, enabled=True)
        if record is None:
            record = AppInstallation(
                organization_id=current_context().organization_id,
                app_label=app_label,
                enabled=True,
                configuration=values,
            )
            record.save()
        else:
            record.enabled = True
            record.save(update_fields={"enabled"})
        forget_application_states(everywhere=True)
        application_changed(record, was_enabled=False)
        reconcile_profiles()
        return record


def _deactivate_by_infrastructure(app_label):
    """Turn ``app_label`` off in the current organization, keeping its configuration (#699).

    A required member of a suite (#1150) takes the whole suite off (optional members first);
    an optional member goes off alone.
    """
    from .app_registry import suite_of
    from .suites import is_required_member, suite_members

    suite = suite_of(app_label)
    if suite is None or not is_required_member(app_label):
        return _deactivate_one(app_label)
    members = suite_members(suite.suite_id, complete=False)
    record = None
    for label in (*reversed(members.optional), *reversed(members.required)):
        current = _deactivate_one(label)
        record = current if label == app_label else record
    return record


def _deactivate_one(app_label):
    from skeleton.access.services import organization_lock
    from skeleton.events.core_events import application_changed

    from .models import AppInstallation

    get_app(app_label)
    require_not_library(app_label)
    with organization_lock():
        record = AppInstallation.objects.filter(app_label=app_label).first()
        if record is None or not record.enabled:
            return record
        require_activation_allowed(app_label, enabled=False)
        record.enabled = False
        record.save(update_fields={"enabled"})
        forget_application_states(everywhere=True)
        application_changed(record, was_enabled=True)
        reconcile_profiles()
        return record


PLATFORM_APPS_REASON = "platform:apps"


@transaction.atomic
def assign_app(app_label, *, user, organization_id):
    """The platform gives one organization an app (#699): offers it and activates it with its dependencies.

    In ``selected`` mode the app (and each dependency not yet offered) is granted to the
    organization; then, in the system context of that organization only, the dependencies and
    the app are activated with the same checks as an activation by the organization (availability,
    billing entitlement, dependencies). An app already effective changes nothing.
    """
    from django.utils.translation import gettext

    from skeleton.accounts.platform import require_platform_context
    from skeleton.common.exceptions import ApplicationNotEntitled
    from skeleton.tenancy.context import system_context

    from .app_registry import suite_of
    from .availability import grant_app, platform_availability_map
    from .models import AppAvailability
    from .suites import grant_suite_locked, suite_members

    require_platform_context(user)
    require_not_library(app_label)
    # Dependencies first; the libraries follow the app (#792) and have no availability to grant.
    suite = suite_of(app_label)
    members = suite_members(suite.suite_id) if suite is not None else None
    targets = [app_label]
    if members is not None:
        # A member comes with its suite (#1150): the required members, then the app if optional.
        targets = [*members.required, *((app_label,) if app_label in members.optional else ())]
    labels = list(dict.fromkeys(label for target in targets for label in (*required_app_labels(target), target)))
    for label in labels:
        get_app(label)
        if not AppAvailability.objects.filter(app_label=label).exists():
            raise ValidationError(
                {
                    "app_label": ValidationError(
                        gettext("Defina a disponibilidade da app antes."), code="no_availability"
                    )
                }
            )
    if members is not None:
        from .availability import _active_organization

        grant_suite_locked(members, _active_organization(organization_id))
    for label in labels:
        if suite_of(label) is None and not platform_availability_map([label], organization_id=organization_id)[label]:
            grant_app(label, user=user, organization_id=organization_id)
    with system_context(reason=PLATFORM_APPS_REASON, organization_id=organization_id):
        try:
            for label in labels:
                _activate_by_infrastructure(label)
        except ApplicationNotEntitled as refused:
            message = gettext("App paga: use a cobrança da organização.")
            raise ApplicationNotEntitled({"app_label": ValidationError(message, code="app_not_entitled")}) from refused


@transaction.atomic
def unassign_app(app_label, *, user, organization_id, revoke_grant=True):
    """The platform takes an app back from one organization (#699).

    Deactivates it (refused while a dependent app is active there; the message lists them),
    keeps its configuration and data and, in ``selected`` mode with ``revoke_grant``, also
    revokes the grant. Nothing of the app's data is deleted.
    """
    from skeleton.accounts.platform import require_platform_context
    from skeleton.tenancy.context import system_context

    from .app_registry import suite_of
    from .availability import revoke_app
    from .models import AppAvailability
    from .suites import is_required_member, revoke_suite_locked, suite_members

    require_platform_context(user)
    get_app(app_label)
    require_not_library(app_label)
    with system_context(reason=PLATFORM_APPS_REASON, organization_id=organization_id):
        _deactivate_by_infrastructure(app_label)
    mode = AppAvailability.objects.filter(app_label=app_label).values_list("mode", flat=True).first()
    if not revoke_grant or mode != AppAvailability.Mode.SELECTED:
        return
    suite = suite_of(app_label)
    if suite is None:
        revoke_app(app_label, user=user, organization_id=organization_id)
    elif is_required_member(app_label):
        # The suite's gate closes as one (#1150); an optional member keeps it open.
        from .availability import _changed

        _changed()
        revoke_suite_locked(suite_members(suite.suite_id, complete=False), organization_id)


def platform_fields(manifest):
    """The configuration fields only the platform writes (``managed_by: "platform"``, #702)."""
    return tuple(field for field in manifest.configuration_fields if field.managed_by == "platform")


def _keep_platform_fields(manifest, configuration):
    """The organization's configuration with the platform's fields as they are stored (#702).

    An absent platform field keeps the stored value; a different one is refused with
    ``setting_locked``, before anything is written. Infrastructure is not restricted.
    """
    from .models import AppInstallation

    managed = platform_fields(manifest)
    if not managed or not isinstance(configuration, dict) or current_context().system:
        return configuration
    record = AppInstallation.objects.filter(app_label=manifest.app_label).first()
    stored = validate_configuration(manifest, record.configuration if record else {})
    result = dict(configuration)
    for field in managed:
        if field.name not in result:
            result[field.name] = stored[field.name]
        elif result[field.name] != stored[field.name]:
            message = gettext("Definido pela plataforma: %(name)s.") % {"name": field.label or field.name}
            raise ValidationError({"configuration": ValidationError(message, code="setting_locked")})
    return result


@transaction.atomic
def configure_application_by_platform(app_label, *, user, organization_id, values, revision):
    """The platform administrator writes the platform's fields of one organization (#702).

    Only fields with ``managed_by: "platform"`` are accepted, validated by the manifest; CAS by
    the revision of the organization's ``AppInstallation`` (0 before it exists: the row is
    created disabled with the defaults). Opens the system context of that organization only.
    """
    from skeleton.accounts.platform import require_platform_context
    from skeleton.tenancy.context import system_context

    require_platform_context(user)
    manifest = get_app(app_label)
    require_not_library(app_label)
    allowed = {field.name for field in platform_fields(manifest)}
    if not isinstance(values, dict) or set(values) - allowed:
        raise ValidationError(
            {"configuration": gettext("Só os campos geridos pela plataforma podem ser gravados aqui.")}
        )
    if type(revision) is not int:
        raise ConcurrentUpdate("Application configuration changed.")
    with system_context(reason=PLATFORM_FIELDS_REASON, organization_id=organization_id):
        return merge_configuration_by_infrastructure(app_label, values, revision=revision)


def merge_configuration_by_infrastructure(app_label, values, *, revision=None):
    """Merge ``values`` into the app's stored configuration in the current organization, without an actor.

    Shared by the platform's fields (#702) and the locked settings (#701). The stored
    configuration is validated as a whole by the manifest; an app never configured gets a
    disabled ``AppInstallation`` with the defaults and these values. With ``revision``, the
    row's revision (0 before it exists) must match it under the lock.
    """
    from skeleton.access.services import organization_lock

    from .models import AppInstallation

    manifest = get_app(app_label)
    with organization_lock():
        record = AppInstallation.objects.select_for_update().filter(app_label=app_label).first()
        if revision is not None and (record.revision if record else 0) != revision:
            raise ConcurrentUpdate("Application configuration changed.")
        stored = validate_configuration(manifest, record.configuration if record else {})
        merged = validate_configuration(manifest, {**stored, **values})
        if record is None:
            record = AppInstallation(
                organization_id=current_context().organization_id,
                app_label=app_label,
                enabled=False,
                configuration=merged,
            )
            record.save()
        elif record.configuration != merged:
            record.configuration = merged
            record.save(update_fields={"configuration"})
        forget_application_states(everywhere=True)
        return record


PLATFORM_FIELDS_REASON = "platform:setting-lock"


@transaction.atomic
def configure_application(app_label, *, user, enabled, configuration, revision):
    from skeleton.access.capabilities import APPS_MANAGE, require_capability
    from skeleton.access.services import organization_lock

    from .models import AppInstallation

    # The app manager (#17) administers activation and parameters without full administration.
    require_capability(user, APPS_MANAGE)
    manifest = get_app(app_label)
    require_not_library(app_label, field="enabled")
    validate_dependencies()
    if type(enabled) is not bool:
        raise ValidationError({"enabled": gettext("Use true or false.")})
    configuration = _keep_platform_fields(manifest, configuration)
    values = validate_configuration(manifest, configuration)
    from skeleton.tenancy.setting_locks import require_unlocked

    # Serialize even the first virtual revision=0 transition and dependency changes. The lock
    # re-validates the organization and the actor's capability once it is held (#253).
    with organization_lock(user, capability=APPS_MANAGE):
        # Activation and fields the platform locked (#701) keep their values, checked under lock.
        require_unlocked(
            {
                f"apps.{app_label}.enabled": enabled,
                **{f"apps.{app_label}.{name}": value for name, value in values.items()},
            },
            field_of={
                f"apps.{app_label}.enabled": "enabled",
                **{f"apps.{app_label}.{name}": "configuration" for name in values},
            },
        )
        record = AppInstallation.objects.filter(app_label=app_label).first()
        expected = record.revision if record else 0
        if type(revision) is not int or revision != expected:
            raise ConcurrentUpdate("Application configuration changed.")
        if record is not None:
            try:
                validate_configuration(manifest, record.configuration)
            except ValidationError:
                # Nothing is written while the stored row is incompatible (#251): the app is closed
                # until the operator's data migration fixes it.
                raise ValidationError(
                    {
                        "configuration": ValidationError(
                            "Stored configuration is incompatible with the installed version; a data migration is required.",
                            code="configuration_incompatible",
                        )
                    }
                ) from None
        was_enabled = bool(record and record.enabled)
        if enabled != was_enabled:
            _require_member_switch(app_label, enabled=enabled)
        require_activation_allowed(app_label, enabled=enabled)
        from skeleton.events.core_events import application_changed

        if record is None:
            record = AppInstallation(
                organization_id=current_context().organization_id,
                app_label=app_label,
                enabled=enabled,
                configuration=values,
            )
            record.save()
        else:
            record.enabled = enabled
            record.configuration = values
            record.save(update_fields={"enabled", "configuration"})
        application_changed(record, was_enabled=was_enabled)
        if enabled != was_enabled:
            reconcile_profiles()
        return record


def _require_member_switch(app_label, *, enabled):
    """A required member follows its suite; an optional one comes on only with the suite on (#1150)."""
    from .app_registry import suite_of
    from .suites import SUITE_MEMBER, is_required_member, suite_members

    suite = suite_of(app_label)
    if suite is None:
        return
    if is_required_member(app_label):
        message = gettext("%(app)s faz parte da suíte %(suite)s: ative ou desative a suíte inteira.") % {
            "app": get_app(app_label).label,
            "suite": suite.name,
        }
        raise ValidationError({"enabled": ValidationError(message, code=SUITE_MEMBER)})
    if enabled:
        members = suite_members(suite.suite_id)
        if not all(application_state(label)["enabled"] for label in members.required):
            message = gettext("Ative antes a suíte %(suite)s.") % {"suite": suite.name}
            raise ValidationError({"enabled": ValidationError(message, code="suite_inactive")})


def _passes_extra_gate(gated, *, permissions, capabilities):
    """The optional gate of a menu entry or of one of its variants (#1483): presentation only."""
    if gated.capability and gated.capability not in capabilities:
        return False
    if gated.permission:
        table_key, action = gated.permission.split(":", 1)
        return (table_key, action) in permissions
    return True


def navigation_for_user(user, *, permissions=None, capabilities=None):
    """Menu entries of usable apps whose table the user may act on, in a fixed number of queries.

    A first-party library never has a menu entry (#1113): it provides tables, services and APIs
    to the apps built on it, which are the ones that show screens. The same gates as ``authorized_queryset`` (activation of the app and of the model's app,
    exposed ``SecuredRecord``, table permission and token scope), evaluated in batch. A link
    grants nothing: every page revalidates on the server. ``permissions`` is the result of
    ``table_permissions(user)`` when the caller already read it in this request, and
    ``capabilities`` the one of ``capabilities_for(user)``, read here only when an entry asks one.

    An entry may also name a gate of its own and variants (#1483): the first variant the person
    passes changes the label, the route, the subject or the order, so one screen is "Repasse" for
    whom manages it and "Meu repasse" for whom only reads. Gates hide; they grant nothing.

    The entries come by ``order`` and, within one order, as the suites declare (#1316): each
    installed suite's members in ``members`` order, then the standalone apps by label.
    """
    from skeleton.access.policies import table_permissions
    from skeleton.common.models import SecuredRecord
    from skeleton.system.registry import get_spec

    states = application_states()
    entries = [
        (manifest, entry)
        for manifest in all_apps()
        if not manifest.library and states.get(manifest.app_label, {}).get("effective")
        for entry in manifest.navigation
    ]
    if not entries:
        return []
    allowed = permissions if permissions is not None else table_permissions(user)
    if capabilities is None:
        capabilities = frozenset()
        if any(gated.capability for _, entry in entries for gated in (entry, *entry.variants)):
            from skeleton.access.capabilities import capabilities_for

            capabilities = capabilities_for(user)
    from .app_icons import entry_icon, icons_shared_between_apps
    from .navigation_visibility import navigation_visible

    shared = icons_shared_between_apps()
    result = []
    visible: dict[str, bool] = {}
    for manifest, entry in entries:
        try:
            spec = get_spec(entry.table_key)
        except (KeyError, LookupError):
            continue
        owner = spec.model._meta.app_label
        if owner in states and not states[owner]["effective"]:
            continue
        if not issubclass(spec.model, SecuredRecord) or not spec.expose_api:
            continue
        if (spec.model._meta.label_lower, entry.action) not in allowed:
            continue
        if not _passes_extra_gate(entry, permissions=allowed, capabilities=capabilities):
            continue
        variant = next(
            (
                item
                for item in entry.variants
                if _passes_extra_gate(item, permissions=allowed, capabilities=capabilities)
            ),
            None,
        )
        url_name = (variant and variant.url_name) or entry.url_name
        # The app may hide its entries from whom has nothing to use in it (#1078): presentation only.
        if manifest.app_label not in visible:
            visible[manifest.app_label] = navigation_visible(manifest.app_label, actor=user)
        if not visible[manifest.app_label] or not navigation_visible(url_name, actor=user):
            continue
        icon = entry_icon(manifest, entry, shared=shared)
        result.append(
            {
                "app_label": manifest.app_label,
                "label": (variant and variant.label) or entry.label,
                "url_name": url_name,
                "url": reverse(url_name, kwargs={"organization_id": current_context().organization_id}),
                # The concept whose icon the menu draws, or the app's own stroke icon (#842).
                "concept": icon.concept,
                "icon_svg": icon.markup,
                "subject": (variant and variant.subject) or entry.subject,
                "order": entry.order if variant is None or variant.order is None else variant.order,
            }
        )
    return sorted(in_suite_order(result), key=lambda item: item["order"])  # Stable: the suites' order inside one.


def in_suite_order(entries):
    """The menu entries in the order the suites declare (#1316), without any query.

    Each installed suite's members in ``members`` order (#1141), then the standalone apps in the
    order given; the entries of one app keep their order. Grouping by subject (#1276) keeps it.
    """
    from .suites import group_by_suite

    return [item for group in group_by_suite(entries) for item in group["entries"]]


def group_by_subject(entries):
    """The rail's groups of app entries by subject (#1276), never by suite, without any query.

    Returns ``[{"subject": str, "entries": [...]}]`` in the order each subject first appears.
    A subject with a single entry joins the end of the group before it (or of the next one, when it
    is first, without passing ahead of that group's entries; #1316): the rail never draws a heading
    for one item. Entries without a subject go to a last group with
    an empty subject, and so does everything when no group has two entries.
    """
    order: list[str] = []
    found: dict[str, list] = {}
    loose = []
    for entry in entries:
        subject = (entry.get("subject") or "").strip()
        if not subject:
            loose.append(entry)
            continue
        key = subject.casefold()
        if key not in found:
            order.append(key)
            found[key] = []
        found[key].append(entry)
    groups = [{"subject": found[key][0]["subject"].strip(), "entries": found[key]} for key in order]
    merged: list[dict] = []
    pending: list = []  # Single entries before the first group of two or more.
    for group in groups:
        if len(group["entries"]) > 1:
            merged.append({"subject": group["subject"], "entries": group["entries"] + pending})
            pending = []
        elif merged:
            merged[-1]["entries"].extend(group["entries"])
        else:
            pending.extend(group["entries"])
    loose = pending + loose
    if loose or not merged:
        merged.append({"subject": "", "entries": loose})
    return merged


# The subject the core's own entry "Tarefas" stands under; an app of the same subject shares its heading.
WORK_SUBJECT = "Trabalho"


def rail_groups(entries, *, tasks=None):
    """The organization's rail (#1483): ``(top, groups)`` with the core's "Tarefas" in its place, without a query.

    ``tasks`` is the core's entry, or ``None``. With an app entry of the subject ``WORK_SUBJECT`` it
    opens that group; alone, it stays beside "Início", because a heading never covers one item.
    """
    if tasks is None:
        return [], group_by_subject(entries) if entries else []
    shares = any((entry.get("subject") or "").strip().casefold() == WORK_SUBJECT.casefold() for entry in entries)
    if not shares:
        return [tasks], group_by_subject(entries) if entries else []
    return [], group_by_subject([{**tasks, "subject": WORK_SUBJECT}, *entries])


def mark_current_entry(entries, path):
    """Mark the one menu entry the page belongs to (#842), in place, and return the entries.

    The entry whose address is the longest prefix of the path wins (``/apps/x/accounts/`` over
    ``/apps/x/``); on another page of the app (a record, a form) its first entry is marked. Only
    presentation: every page still authorizes on the server.
    """

    def app_root(entry):
        marker = f"/apps/{entry['app_label']}/"
        index = entry["url"].find(marker)
        return entry["url"][: index + len(marker)] if index >= 0 else entry["url"]

    for entry in entries:
        entry["current"] = False
    by_address = [entry for entry in entries if path.startswith(entry["url"])]
    if by_address:
        max(by_address, key=lambda entry: len(entry["url"]))["current"] = True
        return entries
    for entry in entries:
        if path.startswith(app_root(entry)):
            entry["current"] = True
            break
    return entries


def active_applications_for(user):
    """Apps a member sees as usable in the current tenant (#605): effective and visible to the role.

    An app is listed when it is effective (installed, available, enabled, with its dependencies)
    and either declares no navigation or has at least one entry the role may act on, with the
    same gates as the menu (``navigation_for_user``). Nothing about licensing or billing.
    """
    states = application_states()
    visible = {entry["app_label"] for entry in navigation_for_user(user)}
    result = []
    for manifest in sorted(all_apps(), key=lambda item: item.app_label):
        if not states.get(manifest.app_label, {}).get("effective"):
            continue
        if manifest.navigation and manifest.app_label not in visible:
            continue
        result.append(
            {
                "app_id": manifest.app_id or manifest.app_label,
                "label": manifest.app_label,
                "version": manifest.version,
                "title": str(manifest.label),
            }
        )
    return result


def _platform_admin(user):
    from skeleton.accounts.platform import is_platform_admin

    return is_platform_admin(user)


def application_navigation(request):
    context = current_context()
    if context.organization_id is None or not getattr(request.user, "is_authenticated", False):
        return {}
    from django.conf import settings

    from skeleton.access.capabilities import APPS_MANAGE, BILLING_VIEW, capabilities_for
    from skeleton.access.policies import is_organization_admin, table_permissions

    capabilities = capabilities_for(request.user)
    is_admin = is_organization_admin(request.user)
    permissions = table_permissions(request.user)
    # Read once per render: the shell processor that runs next (skeleton.web.navigation) reuses
    # these values for the settings area (#621) instead of querying them again.
    request.skeleton_navigation_facts = {
        "user_id": request.user.pk,
        "organization_id": context.organization_id,
        "capabilities": capabilities,
        "is_admin": is_admin,
        "table_permissions": permissions,
    }
    entries = mark_current_entry(
        navigation_for_user(request.user, permissions=permissions, capabilities=capabilities), request.path
    )
    states = application_states()
    # The first steps of an empty organization (#1077): no app (a library follows an app) in use.
    without_apps = not any(state.get("effective") for label, state in states.items() if not is_library(label))
    return {
        "application_navigation": entries,
        # The rail and the apps panel group the entries by subject, never by suite (#1276; it
        # replaces the suite groups of #1141, which stay in the settings area).
        "application_subjects": group_by_subject(entries),
        "organization_without_apps": without_apps,
        # Only who already administers the platform gets the link to the apps it offers (#1077).
        "can_offer_applications": without_apps and is_admin and _platform_admin(request.user),
        "can_manage_applications": APPS_MANAGE in capabilities,
        "can_manage_organization": is_admin,
        # The billing area (#404), only when the platform is sold with billing on.
        "can_view_billing": bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)) and BILLING_VIEW in capabilities,
    }
