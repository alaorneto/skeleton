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

A widget with a ``region`` (#1483) is part of the home of whoever it is for, without anyone
publishing it: ``now`` (the highlight on top), ``main`` and ``side``. It never appears in the editor.
``register_home_heading`` lets an app say the title and the line of the home for a person.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy

from .slots import CORE_OWNER, MAX_SLOT_LIMIT, Slot, SlotContribution, contribute, get_contribution, uncontribute

__all__ = [
    "DASHBOARD_SLOT",
    "HOME_REGIONS",
    "HOME_REGIONS_CORE_MINIMUM",
    "DashboardWidget",
    "HomeHeading",
    "WidgetContext",
    "dashboard_widget_problems",
    "dashboard_widgets",
    "get_dashboard_widget",
    "home_heading",
    "register_dashboard_widget",
    "register_home_heading",
    "visible_widgets",
    "widget_contribution",
]

_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")
logger = logging.getLogger("skeleton.dashboard")

# The places of the home an app may fill by itself (#1483), and the first core that has them.
HOME_REGIONS = ("now", "main", "side")
HOME_REGIONS_CORE_MINIMUM = "0.42.0"


@dataclass(frozen=True)
class DashboardWidget:
    """One box of the organization dashboard; ``name`` is ``"<owner_app>.<slug>"``.

    ``label`` names the box in the editor and is its default title. ``template`` is the app's own
    template; ``context(*, request, actor)`` returns its mapping and authorizes by the app's service
    API (default deny). The optional gate, like a menu entry: ``(table_key, action)`` among the
    person's table permissions, or ``capability`` among their capabilities. ``deferred`` (#1166,
    the default): the dashboard draws the box with "Carregando…" and ``context`` runs in a request
    of its own, so a slow widget never delays the page; ``False`` runs it with the page, as before.

    ``region`` (#1483) puts the box in the home by itself, with ``order`` inside its region, instead
    of leaving it for the administrator to publish: ``now`` is the highlight on top (the template
    draws its own panel, no frame), ``main`` the main column and ``side`` the second one. Then
    ``visible(*, actor)`` says whether the box is for this person (it only hides) and ``context``
    may return ``None``: nothing to show now. ``frame=False`` leaves the box of ``main`` or ``side``
    without the card around it, for a template that draws a table: a table is its own card.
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
    region: str = ""
    order: int = 100
    visible: Callable[..., bool] | None = None
    frame: bool = True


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
    the app (the neutral box, logged), never "nothing to show", which only a box of a region has.
    """

    widget: DashboardWidget

    def __call__(self, *, request: Any, actor: Any, organization_id: Any = None) -> dict[str, Any] | None:
        data = self.widget.context(request=request, actor=actor)
        return None if data is None and self.widget.region else dict(data)


@dataclass(frozen=True)
class _WidgetVisible:
    """The widget's ``visible(*, actor)`` as the one of its slot contribution."""

    widget: DashboardWidget

    def __call__(self, *, actor: Any, organization_id: Any = None) -> bool:
        visible = self.widget.visible
        return visible is None or bool(visible(actor=actor))


def widget_contribution(widget: DashboardWidget) -> SlotContribution:
    """The contribution to ``skeleton.dashboard`` equivalent to ``widget``: same name, app, gate and template."""
    return SlotContribution(
        slot=DASHBOARD_SLOT.name,
        name=widget.name,
        owner_app=widget.owner_app,
        label=widget.label,
        order=widget.order,
        context=WidgetContext(widget),
        visible=_WidgetVisible(widget) if widget.visible is not None else None,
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
    """Widgets of effective apps whose gate ``user`` passes, by order and name, in a fixed number of queries.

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
    return tuple(_registry[contribution.name] for contribution in shown)


@dataclass(frozen=True)
class HomeHeading:
    """The title of the home for one person and the line under it, both plain text."""

    title: Any
    line: Any = ""


_headings: dict[str, tuple[int, Callable[..., HomeHeading | None]]] = {}


def register_home_heading(owner_app: str, heading: Callable[..., HomeHeading | None], *, order: int = 100) -> None:
    """Register in ``AppConfig.ready()`` ``heading(*, actor) -> HomeHeading | None`` (#1483), one per app.

    It runs with the page, in the request's tenant context and as the person, so it must be quick.
    ``None`` leaves the title to the next app by ``order`` and, in the end, to the core.
    """
    if not isinstance(owner_app, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", owner_app) or not callable(heading):
        raise ImproperlyConfigured("register_home_heading takes the label of the app and a callable.")
    if owner_app in _headings and _headings[owner_app] != (order, heading):
        raise ImproperlyConfigured(f"{owner_app} already registered its home heading.")
    _headings[owner_app] = (order, heading)


def home_heading(user: Any) -> HomeHeading | None:
    """The heading of the first effective app with one for ``user``; an error costs only the heading."""
    from django.core.exceptions import PermissionDenied
    from django.db import transaction

    from skeleton.tenancy.context import current_context

    if not _headings or current_context().organization_id is None:
        return None
    from .applications import application_states

    states = application_states()
    for owner_app, (_, heading) in sorted(_headings.items(), key=lambda item: (item[1][0], item[0])):
        if not states.get(owner_app, {}).get("effective"):
            continue
        try:
            with transaction.atomic():  # A failed query of the app never breaks the page's transaction.
                found = heading(actor=user)
            if found is not None and not isinstance(found, HomeHeading):
                raise TypeError("A home heading returns HomeHeading or None.")
        except PermissionDenied:
            continue
        except Exception as error:  # noqa: BLE001 - the title of an app never takes the home down
            logger.warning(
                "home_heading_failed",
                extra={"event": "home_heading_failed", "app_label": owner_app, "error_class": type(error).__name__},
            )
            continue
        if found is not None:
            return found
    return None


def _region_problems(widget: DashboardWidget) -> list[str]:
    """The region, order and ``visible`` of a widget (#1483), and the core its app may start on."""
    problems = []
    if widget.region not in ("", *HOME_REGIONS):
        problems.append(f"{widget.name}: region {widget.region!r} is not one of {', '.join(HOME_REGIONS)}")
    if type(widget.order) is not int:
        problems.append(f"{widget.name}: order must be an integer")
    if widget.visible is not None and not callable(widget.visible):
        problems.append(f"{widget.name}: visible is not callable")
    if widget.region or widget.visible is not None or widget.order != 100 or not widget.frame:
        from .checks.slots import _core_floor_problem

        floor = _core_floor_problem(
            widget.owner_app, feature="region, order and visible", minimum=HOME_REGIONS_CORE_MINIMUM, advice=""
        )
        if floor:
            problems.append(f"{widget.name}: {floor[0]}")
    return problems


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
        problems.extend(_region_problems(widget))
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
