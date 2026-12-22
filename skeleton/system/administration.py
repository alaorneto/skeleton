"""Application administration is derived from the active, code-owned registry."""

import logging

from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.urls import resolve, reverse
from django.utils.translation import gettext

from skeleton.access.capabilities import APPS_MANAGE, require_capability
from skeleton.tenancy.context import current_context

from .app_registry import get_app
from .applications import require_application_enabled
from .presentation import register_admin_handler, register_admin_requirement

__all__ = [
    "application_identity",
    "application_manifest",
    "effective_organization_screens",
    "effective_settings_areas",
    "guard_application_screen",
    "platform_screens",
    "register_admin_handler",
    "register_admin_requirement",
    "require_apps_manager",
    "resolve_application_screen",
    "screen_gate_open",
    "screen_requirement_reason",
    "screen_sections",
    "tenant_screen_url",
]

logger = logging.getLogger(__name__)
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def require_apps_manager(user):
    """The apps panel exists only for ``apps.manage`` (app manager or administrator): 404 otherwise (#24)."""
    from skeleton.access.capabilities import capabilities_for

    if APPS_MANAGE not in capabilities_for(user):
        raise Http404


def application_manifest(app_label):
    try:
        return get_app(app_label)
    except KeyError:
        raise Http404 from None


def application_identity(manifest):
    """Never derive release identity from editable catalog descriptions."""
    return {
        "app_id": manifest.app_id or manifest.app_label,
        "app_label": manifest.app_label,
        "label": manifest.label,
        "description": manifest.description,
        "version": manifest.version,
        "origin": manifest.origin,
        "compatibility": (manifest.canonical or {}).get("compatibility", {}),
        "dependencies": manifest.dependencies,
        # The names a person recognizes (#1077); a label not registered here stays as it is.
        "dependency_labels": [_app_label_or_code(label) for label in manifest.dependencies],
    }


def _app_label_or_code(app_label):
    from .app_registry import get_app

    try:
        return get_app(app_label).label
    except KeyError:
        return app_label


def screen_gate_open(screen, *, capabilities: frozenset[str], table_permissions: frozenset[tuple[str, str]]) -> bool:
    """Whether the person passes the visibility gate declared by an organization screen (#1103).

    Only hides entries in the settings area; every target route still revalidates on the server.
    """
    if screen.kind == "configuration" or screen.organization_admin_only:
        if APPS_MANAGE not in capabilities:
            return False
    if screen.capability and screen.capability not in capabilities:
        return False
    if screen.permission:
        table_key, action = screen.permission.split(":", 1)
        if (table_key, action) not in table_permissions:
            return False
    return True


def resolve_application_screen(app_label, screen_id, *, user, scope):
    """Shared policy for discovery, dispatch, and app-owned direct URLs."""
    manifest = application_manifest(app_label)
    screen = next((item for item in manifest.administration.screens if item.id == screen_id), None)
    if screen is None or screen.scope != scope:
        raise Http404
    if scope == "platform":
        from skeleton.accounts.platform import require_platform_context

        require_platform_context(user)
    else:
        if screen.kind == "configuration" or screen.organization_admin_only:
            # Tenant parameter screens (organization_admin_only in the manifest) need apps.manage (#24).
            require_capability(user, APPS_MANAGE)
        if screen.capability:
            require_capability(user, screen.capability)
        if screen.permission:
            from skeleton.access.policies import has_table_permission
            from skeleton.system.registry import get_spec

            table_key, action = screen.permission.split(":", 1)
            try:
                spec = get_spec(table_key)
            except KeyError:
                raise PermissionDenied("Screen table permission unavailable.") from None
            if not has_table_permission(spec.model, user=user, action=action):
                raise PermissionDenied("Screen table permission required.")
        if screen.kind == "custom":
            from skeleton.common.exceptions import ApplicationUnavailable

            from .availability import app_available

            if manifest.library:
                # A library has no availability of its own (#792): its settings screens (its only
                # screens, #1113) open while an effective app here uses it.
                require_application_enabled(app_label)
                return manifest, screen
            # App-owned code never runs for an organization the platform did not admit (#253); the
            # core configuration screen stays reachable so the organization can disable the app.
            if not app_available(app_label):
                raise ApplicationUnavailable("Application is unavailable to this organization.")
            if not screen.organization_admin_only:
                require_application_enabled(app_label)
    return manifest, screen


def screen_sections(manifest, *, user, scope):
    from django.urls import NoReverseMatch

    entries = {}
    for screen in sorted(manifest.administration.screens, key=lambda item: (item.order, item.id)):
        if screen.scope != scope:
            continue
        try:
            resolve_application_screen(manifest.app_label, screen.id, user=user, scope=scope)
        except PermissionDenied:
            continue
        if scope == "platform":
            url = reverse("platform:app-screen", kwargs={"app_label": manifest.app_label, "screen_id": screen.id})
        else:
            organization_id = current_context().organization_id
            try:
                # Link straight to the screen inside the settings area (#1103) without an extra redirect.
                url = tenant_screen_url(manifest, screen, organization_id)
            except (Http404, NoReverseMatch):
                url = reverse(
                    "application-admin-screen",
                    kwargs={
                        "organization_id": organization_id,
                        "app_label": manifest.app_label,
                        "screen_id": screen.id,
                    },
                )
        entries.setdefault(screen.section_id, []).append({"id": screen.id, "label": screen.label, "url": url})
    return [
        {"id": section.id, "label": section.label, "screens": entries[section.id]}
        for section in sorted(manifest.administration.sections, key=lambda item: (item.order, item.id))
        if section.id in entries
    ]


def screen_requirement_reason(screen, *, request):
    """``None`` when the person may change the screen, else why not (#1058); always ``None`` without ``require``.

    The condition only restricts: it runs after the screen's own authorization. It fails closed: a
    condition that is missing, raises or answers anything but ``None`` or a text keeps the screen
    read-only, with a neutral reason when it gave none.
    """
    if not screen.require:
        return None
    from .presentation import get_admin_requirement

    neutral = gettext("Esta configuração não pode ser alterada agora.")
    try:
        reason = get_admin_requirement(screen.require)(request=request, actor=request.user)
    except Exception as exc:  # noqa: BLE001 - fail closed: read-only, only the class goes to the log.
        logger.warning(
            "admin_requirement_failed",
            extra={"operation": "admin_requirement", "reason_code": screen.require, "error_class": type(exc).__name__},
        )
        return neutral
    if reason is None:
        return None
    return reason if isinstance(reason, str) and reason.strip() else neutral


def guard_application_screen(request, view_name, *, app_label=None):
    """Parameter screens require tenant administration; other app routes require activation.

    For a ``custom`` organization screen that declares ``require`` (#1058), returns the keyword
    arguments its view receives: ``read_only`` and ``read_only_reason``. A refused condition lets
    only safe methods through; any write is refused with 403 before the view runs.
    """
    if app_label is not None:
        manifest = application_manifest(app_label)
    else:
        namespace = view_name.split(":", 1)[0]
        try:
            manifest = get_app(namespace)
        except KeyError:
            return None
    for screen in manifest.administration.screens:
        if (
            screen.scope == "organization"
            and screen.kind == "custom"
            and (screen.url_name == view_name or view_name in screen.routes)
        ):
            resolve_application_screen(manifest.app_label, screen.id, user=request.user, scope="organization")
            if not screen.require:
                return None
            reason = screen_requirement_reason(screen, request=request)
            if reason is not None and request.method not in SAFE_METHODS:
                raise PermissionDenied(reason)
            if screen.url_name == view_name:
                return {"read_only": reason is not None, "read_only_reason": reason or ""}
            return None
    require_application_enabled(manifest.app_label)
    return None


def tenant_screen_url(manifest, screen, organization_id):
    if screen.kind == "configuration":
        return reverse(
            "application-configuration", kwargs={"organization_id": organization_id, "app_label": manifest.app_label}
        )
    if not screen.url_name or screen.url_name.split(":", 1)[0] != manifest.app_label:
        raise Http404
    url = reverse(screen.url_name, kwargs={"organization_id": organization_id})
    from skeleton.tenancy.routing import organization_prefix

    prefix = organization_prefix(organization_id) + f"apps/{manifest.app_label}/"
    if not url.startswith(prefix) or url.startswith("//") or resolve(url).view_name != screen.url_name:
        raise Http404
    return url


def effective_organization_screens():
    """``(manifest, screen)`` of the organization screens of the apps effective here (#1058).

    In the order of the apps in the navigation and, within an app, by the ``order`` of the screen.
    No query beyond the memoized application states: the settings area lists them for whom holds
    ``apps.manage``; each screen keeps its own authorization when opened.
    """
    from .app_registry import all_apps
    from .applications import application_states

    states = application_states()
    return [
        (manifest, screen)
        for manifest in all_apps()
        if states.get(manifest.app_label, {}).get("effective")
        for screen in sorted(manifest.administration.screens, key=lambda item: (item.order, item.id))
        if screen.scope == "organization"
    ]


def effective_settings_areas():
    """``(sections, areas)`` that the apps effective here declare for the settings rail (#1483).

    ``{"<app_label>.<id>": (manifest, spec)}`` each, in order. An area whose section no effective app
    declares is left out, and so its screens stay loose: a name nobody declares is never an error.
    No query beyond the memoized application states.
    """
    from .app_registry import all_apps
    from .applications import application_states

    states = application_states()
    manifests = [item for item in all_apps() if states.get(item.app_label, {}).get("effective")]

    def collect(kind):
        found = [(manifest, spec) for manifest in manifests for spec in getattr(manifest.administration, kind)]
        found.sort(key=lambda item: (item[1].order, item[1].label))
        return {f"{manifest.app_label}.{spec.id}": (manifest, spec) for manifest, spec in found}

    sections = collect("settings_sections")
    areas = {name: item for name, item in collect("settings_areas").items() if item[1].section in sections}
    return sections, areas


def platform_screens():
    """``(manifest, screen)`` of the platform screens of the installed apps whose handler is registered (#1058)."""
    from .app_registry import all_apps
    from .presentation import get_admin_handler

    result = []
    for manifest in all_apps():
        for screen in sorted(manifest.administration.screens, key=lambda item: (item.order, item.id)):
            if screen.scope != "platform" or screen.kind != "custom":
                continue
            try:
                get_admin_handler(manifest.app_label, screen.handler_id)
            except KeyError:
                continue  # The screen answers 404 until the app registers it: no dead link.
            result.append((manifest, screen))
    return result
