"""Widgets of the organization dashboard declared by apps (#620), registered in code like job types.

An app registers a ``DashboardWidget`` in ``AppConfig.ready()``: a template of its own and a
``context(*, request, actor)`` callable that authorizes through the app's service API. The core
shows a widget only to whom may see it (``visible_widgets``: the owner app is effective in the
organization and the person passes the optional gate) and renders it in ``skeleton/web/widgets.py``,
where any error of the app becomes a neutral box. The gate only hides: it never grants access,
and ``context`` runs in the request's tenant context, never in ``system_context``.
Check ``skeleton.E045`` validates every registration.

The dashboard is the core's panel slot ``skeleton.dashboard`` (#1055, ``skeleton.system.slots``):
each widget is also registered as the equivalent ``SlotContribution`` (``widget_contribution``),
so ``skeleton_slots`` lists it, and ``visible_widgets`` and ``render_widget`` filter and run it
with the slots' own rules. This registry stays the source of the widgets: the editor of the home
page chooses them by name, and a contribution made with ``contribute`` to ``skeleton.dashboard``
instead of ``register_dashboard_widget`` is reported by check ``skeleton.E056``.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy

from .slots import CORE_OWNER, MAX_SLOT_LIMIT, Slot, SlotContribution, contribute, get_contribution, uncontribute

__all__ = [
    "DASHBOARD_SLOT",
    "DashboardWidget",
    "WidgetContext",
    "dashboard_widget_problems",
    "dashboard_widgets",
    "get_dashboard_widget",
    "register_dashboard_widget",
    "visible_widgets",
    "widget_contribution",
]

_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")


@dataclass(frozen=True)
class DashboardWidget:
    """One box of the organization dashboard; ``name`` is ``"<owner_app>.<slug>"``.

    ``label`` names the box in the editor and is its default title. ``template`` is the app's own
    template; ``context(*, request, actor)`` returns its mapping and authorizes by the app's service
    API (default deny). The optional gate, like a menu entry: ``(table_key, action)`` among the
    person's table permissions, or ``capability`` among their capabilities. ``deferred`` (#1166,
    the default): the dashboard draws the box with "Carregando…" and ``context`` runs in a request
    of its own, so a slow widget never delays the page; ``False`` runs it with the page, as before.
    """

    name: str
    owner_app: str
    label: Any
    template: str
    context: Callable[..., Mapping[str, Any]]
    table_key: str = ""
    action: str = "read"
    capability: str = ""
    deferred: bool = True


# The organization dashboard as a slot of the core (#1055); declared in SystemConfig.ready().
DASHBOARD_SLOT = Slot(
    name=f"{CORE_OWNER}.dashboard",
    owner_app=CORE_OWNER,
    kind="panel",
    subject=("organization_id",),  # From the tenant context of the request, never from the client.
    label=gettext_lazy("Painel inicial da organização"),
    limit=MAX_SLOT_LIMIT,
    description=gettext_lazy("Quadros registrados com register_dashboard_widget."),
)


@dataclass(frozen=True)
class WidgetContext:
    """The widget's ``context(*, request, actor)`` as the ``context`` of its slot contribution.

    The slot passes the subject (``organization_id``), which a widget does not take. ``dict()``
    keeps what the widget's rendering always did: anything but a mapping or pairs is an error of
    the app (the neutral box, logged), never "nothing to show".
    """

    widget: DashboardWidget

    def __call__(self, *, request: Any, actor: Any, organization_id: Any = None) -> dict[str, Any]:
        return dict(self.widget.context(request=request, actor=actor))


def widget_contribution(widget: DashboardWidget) -> SlotContribution:
    """The contribution to ``skeleton.dashboard`` equivalent to ``widget``: same name, app, gate and template."""
    return SlotContribution(
        slot=DASHBOARD_SLOT.name,
        name=widget.name,
        owner_app=widget.owner_app,
        label=widget.label,
        context=WidgetContext(widget),
        template=widget.template,
        table_key=widget.table_key,
        action=widget.action,
        capability=widget.capability,
        deferred=widget.deferred,
    )


_registry: dict[str, DashboardWidget] = {}


def register_dashboard_widget(widget: DashboardWidget) -> DashboardWidget:
    """Register in ``AppConfig.ready()``; a repeated name or a name outside ``owner_app`` is refused."""
    match = _NAME.fullmatch(widget.name or "")
    if match is None:
        raise ImproperlyConfigured(
            f"Dashboard widget name {widget.name!r} must be '<owner_app>.<slug>' with slug [a-z0-9_]{{1,40}}."
        )
    if match["owner"] != widget.owner_app:
        raise ImproperlyConfigured(
            f"Dashboard widget {widget.name!r} must start with its owner_app {widget.owner_app!r}."
        )
    existing = _registry.get(widget.name)
    if existing is not None:
        if existing == widget:
            return existing  # The same declaration loaded again (a second ready()); nothing changes.
        raise ImproperlyConfigured(f"Dashboard widget {widget.name!r} is already registered.")
    # Widgets share the names of slot contributions: a contribution under the same name is refused here.
    contribute(widget_contribution(widget))
    _registry[widget.name] = widget
    return widget


def unregister_dashboard_widget(name: str) -> None:
    """Tests only: remove a registration (restore the registry at the end of the test)."""
    widget = _registry.pop(name, None)
    contribution = get_contribution(name)
    if widget is not None and contribution is not None and isinstance(contribution.context, WidgetContext):
        uncontribute(name)


def dashboard_widgets() -> tuple[DashboardWidget, ...]:
    return tuple(_registry[name] for name in sorted(_registry))


def get_dashboard_widget(name: str) -> DashboardWidget | None:
    return _registry.get(name)


def visible_widgets(user: Any) -> tuple[DashboardWidget, ...]:
    """Widgets of effective apps whose gate ``user`` passes, by name, in a fixed number of queries.

    Requires the tenant context of a request whose actor is ``user``. The filter is the one of the
    slots (``skeleton.system.slots.visible_among`` on ``skeleton.dashboard``): app states, table
    permissions and capabilities are read at most once per request, whatever the number of widgets.
    """
    from skeleton.tenancy.context import current_context

    from .slots import visible_among

    widgets = dashboard_widgets()
    organization_id = current_context().organization_id
    if not widgets or organization_id is None:
        return ()  # No organization in the context: no dashboard, nothing to show.
    subject = {"organization_id": organization_id}
    shown = visible_among(
        DASHBOARD_SLOT, [widget_contribution(widget) for widget in widgets], user=user, subject=subject
    )
    names = {contribution.name for contribution in shown}
    return tuple(widget for widget in widgets if widget.name in names)


def dashboard_widget_problems() -> list[str]:
    """What check E045 reports: unknown owner app or table, invalid action, missing template, bad context."""
    from django.apps import apps
    from django.template import TemplateDoesNotExist
    from django.template.loader import get_template

    from skeleton.access.policies import ACTIONS

    from .app_registry import is_library
    from .registry import get_spec

    problems = []
    installed = {config.label for config in apps.get_app_configs()}
    for widget in dashboard_widgets():
        if widget.owner_app not in installed:
            problems.append(f"{widget.name}: owner_app {widget.owner_app!r} is not an installed app")
        elif is_library(widget.owner_app):
            # A library shows no screens (#1113): the dashboard widget belongs to the app built on it.
            problems.append(f"{widget.name}: owner_app {widget.owner_app!r} is a first-party library")
        if widget.table_key:
            try:
                get_spec(widget.table_key)
            except (KeyError, LookupError):
                problems.append(f"{widget.name}: table_key {widget.table_key!r} has no registered TableSpec")
        if widget.action not in ACTIONS:
            problems.append(f"{widget.name}: action {widget.action!r} is not a table action")
        if not callable(widget.context):
            problems.append(f"{widget.name}: context is not callable")
        if not isinstance(widget.deferred, bool):
            problems.append(f"{widget.name}: deferred must be True or False")
        elif widget.deferred is False:  # Only an explicit False is new (#1166): True is the default.
            from .checks.slots import deferred_floor_problem

            if floor := deferred_floor_problem(widget.owner_app):
                problems.append(f"{widget.name}: {floor[0]}")
        try:
            get_template(widget.template)
        except TemplateDoesNotExist:
            problems.append(f"{widget.name}: template {widget.template!r} does not exist")
    return problems
