"""Drawing interface slots on the owner app's screens (#1050, #1052).

``skeleton.system.slots`` says which contributions a person may see; this module runs them and
draws them with the core's components. For each visible contribution, ``context`` runs in the
request's tenant (or portal) context, never in ``system_context``, inside a savepoint, the same
way ``skeleton.web.widgets.render_widget`` runs a dashboard widget:

- a refusal of the app's service API (``PermissionDenied``, ``NotFound``, ``Forbidden``,
  ``Unavailable``) hides the contribution and is not logged;
- any other exception, a return value that does not fit the kind of the slot, a route that does
  not resolve or a link argument outside the subject hides the contribution (a panel shows the
  neutral box "Este conteúdo não está disponível agora.") and is logged as
  ``slots.contribution_failed`` with the class and the sanitized stack only, never the message.

Links are reversed by their full name as given (``"crm:loyalty"``, ``"crm_portal:card"`` in an
external slot) with the organization of the context and only the subject's ``sysid`` values: the
ones a ``Highlight`` or ``Notice`` names in ``href_args``, every subject value for an action or a
tab (the same arguments the system check of the route tries). Nothing else enters a URL. The
result of ``resolve_slot`` is kept on the request for the same slot, person and subject, so a
screen may call ``slot_items`` and ``render_slot`` without running ``context`` twice.

``panel_html`` runs one contribution of a panel slot and returns only its inner HTML, for a
screen that draws its own frame around each panel: the organization dashboard runs its widgets
this way (``skeleton.web.widgets``, #1055), with its own neutral box and log event
(``PanelOptions``).

A deferred panel (``SlotContribution.deferred``, #1166) does not run with the page: its frame
holds a deferred region whose route (``web:slot-panel``, ``slot_panel_url``) carries only the
organization, the slot, the contribution and the subject's ``sysid`` values. That route checks
everything again and runs ``context`` with ``panel_html``; ``load_deferred=True`` runs it in place
(the contract kit of ``skeleton.testing.slots``).
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.middleware.csrf import get_token
from django.template.context_processors import csrf
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.safestring import SafeString
from django.utils.translation import gettext

from skeleton.common.exceptions import ServiceRefusal
from skeleton.common.logging import log_internal_error
from skeleton.service_api import errors as service_errors
from skeleton.system.slots import (
    HIGHLIGHT_LIMIT,
    KINDS_WITH_CONTEXT,
    Highlight,
    Notice,
    SharedSavepointFailed,
    Slot,
    SlotContribution,
    SlotItem,
    get_slot,
    in_shared_savepoint,
    subject_values,
    transaction_broken,
    visible_contributions,
)
from skeleton.tenancy.context import current_context

__all__ = [
    "KIND_TEMPLATES",
    "SLOT_PANELS",
    "UNAVAILABLE_TEMPLATE",
    "PanelOptions",
    "panel_html",
    "render_slot_html",
    "resolve_slot",
    "shell_shortcuts",
    "slot_panel_url",
]

KIND_TEMPLATES = {kind: f"skeleton/web/slots/{kind}.html" for kind in ("highlight", "notice", "panel", "action", "tab")}
UNAVAILABLE_TEMPLATE = "skeleton/web/slots/unavailable.html"
# Refusals of the contributing app's own authorization: the contribution simply is not there.
REFUSALS = (PermissionDenied, ServiceRefusal, service_errors.NotFound, Http404)
FAILED_EVENT = "slots.contribution_failed"
_MEMO = "_skeleton_slots"


@dataclass(frozen=True)
class PanelOptions:
    """How ``panel_html`` shows a panel that cannot be drawn and where it logs the failure.

    ``refusal_shows_box``: a refusal of the app's service API shows the neutral box (not logged)
    instead of hiding the panel, as the dashboard always did for its widgets. ``refusal_is_404``:
    the route of a deferred panel (#1166) answers a refusal like an unknown name (``Http404``).
    """

    unavailable_template: str = UNAVAILABLE_TEMPLATE
    refusal_shows_box: bool = False
    refusal_is_404: bool = False
    failed_event: str = FAILED_EVENT
    source: str = "web:slots"


SLOT_PANELS = PanelOptions()


class SlotDataError(TypeError):
    """``context`` returned something that does not fit the kind of the slot (an error of the app)."""


@dataclass(frozen=True)
class _Entry:
    """One visible contribution after its ``context`` ran; ``item`` is ``None`` for a failed panel."""

    contribution: SlotContribution
    item: SlotItem | None


def resolve_slot(request: Any, slot_name: str, *, load_deferred: bool = False, **subject: UUID) -> tuple[SlotItem, ...]:
    """The contributions to ``slot_name`` that the person of ``request`` sees, with their data and links.

    ``subject`` is what the owner screen passes, exactly the names of ``Slot.subject``, every value
    a ``UUID`` (``ValueError`` otherwise: a programming error of the owner screen). Empty for a slot
    nobody declared. Requires the tenant (or portal) context of the request; ``request.user`` must
    be its actor. A contribution that is refused or fails is simply not in the result. A deferred
    panel (#1166) comes with ``data=None`` and its ``deferred_url``, unless ``load_deferred``.
    """
    entries = _entries(request, slot_name, subject, load_deferred=load_deferred)
    return tuple(entry.item for entry in entries if entry.item is not None)


def shell_shortcuts(request: Any, slot_name: str, organization_id: UUID) -> list[dict[str, Any]]:
    """Shortcuts declared for a shell slot (``skeleton.header`` or ``skeleton.user_menu``) (#1289).

    Resolves the slot with ``organization_id`` only, drops disabled or non-GET contributions and
    resolves each icon through ``skeleton.system.app_icons``.
    """
    from skeleton.system.app_icons import contribution_icon, icons_shared_between_apps

    items = resolve_slot(request, slot_name, organization_id=organization_id)
    if not items:
        return []
    shared = icons_shared_between_apps() if any(item.contribution.icon_svg for item in items) else None
    shortcuts: list[dict[str, Any]] = []
    for item in items:
        contribution = item.contribution
        if not item.enabled or contribution.method != "get" or not item.url:
            continue
        icon = contribution_icon(contribution, shared=shared)
        shortcuts.append(
            {
                "label": contribution.label,
                "url": item.url,
                "concept": icon.concept,
                "icon_svg": icon.markup,
                "current": request.path.startswith(item.url),
            }
        )
    return shortcuts


def render_slot_html(request: Any, slot_name: str, *, load_deferred: bool = False, **subject: UUID) -> SafeString:
    """The HTML of the slot with the core's component of its kind; ``""`` when nothing is visible."""
    slot = get_slot(slot_name)
    if slot is None:
        return SafeString("")
    entries = _entries(request, slot_name, subject, load_deferred=load_deferred)
    if not entries:
        return SafeString("")
    values: dict[str, Any] = {"slot": slot, "organization_id": current_context().organization_id}
    if slot.kind == "panel":
        values["panels"] = [panel for entry in entries if (panel := _panel(request, slot, entry)) is not None]
        if not values["panels"]:
            return SafeString("")
    elif slot.kind == "highlight":
        values["highlights"] = [
            {"highlight": highlight, "url": url}
            for entry in entries
            if entry.item is not None
            for highlight, url in zip(entry.item.data, entry.item.urls, strict=True)
        ]
    else:
        values["items"] = [entry.item for entry in entries if entry.item is not None]
        if slot.kind == "action":
            values["csrf_token"] = get_token(request)
        if slot.kind == "tab":
            values["current_path"] = request.path
    # No context processor runs: the page around it already has the shell.
    return SafeString(render_to_string(KIND_TEMPLATES[slot.kind], values))


def _panel_values(request: Any, slot: Slot, contribution: SlotContribution, data: Any) -> dict[str, Any]:
    """What a panel's template gets: the app's mapping under the core's own names.

    ``csrf_token`` is Django's lazy one (#1498): a form of the panel posts like any other of the page,
    and a panel without a form creates no token, so it changes neither the cookie nor ``Vary``.
    """
    return {
        **dict(data),
        "organization_id": current_context().organization_id,
        "slot": slot,
        "contribution": contribution,
        **csrf(request),
    }


def panel_html(
    request: Any,
    slot: Slot,
    contribution: SlotContribution,
    subject: Mapping[str, UUID],
    *,
    options: PanelOptions = SLOT_PANELS,
    extra: Mapping[str, Any] | None = None,
) -> SafeString | None:
    """The inner HTML of one panel contribution: the app's template, the neutral box, or ``None`` when hidden.

    For a contribution that ``visible_contributions`` (or ``visible_among``) already returned.
    ``context`` and the template run in one savepoint, in the request's context; the template gets
    the app's mapping plus ``organization_id``, ``slot``, ``contribution``, ``csrf_token`` and
    ``extra``, the box ``contribution`` and ``extra``. A refusal hides the panel (or shows the box, by ``options``);
    any other error, or data that is not a mapping, shows the box and is logged without the message.
    ``None`` from ``context`` hides the panel: nothing to show now.
    """
    if slot.kind != "panel" or contribution.context is None:
        raise ValueError(f"panel_html draws a contribution with a context in a panel slot, not in {slot.name!r}.")
    values = subject_values(slot, subject)
    extra = dict(extra or {})
    html = None
    try:
        with transaction.atomic():  # A failed query of the app never breaks the page's transaction.
            data = _checked(slot, contribution.context(request=request, actor=request.user, **values))
            if data is None:
                return None
            html = render_to_string(
                contribution.template, {**_panel_values(request, slot, contribution, data), **extra}
            )
    except REFUSALS:
        if options.refusal_is_404:
            raise Http404 from None
        if not options.refusal_shows_box:
            return None
    except Exception as error:  # noqa: BLE001 - a contribution never takes the owner screen down
        log_internal_error(options.failed_event, error, source=options.source, reason_code=contribution.name)
    if html is None:
        html = render_to_string(options.unavailable_template, {"contribution": contribution, **extra})
    return SafeString(html)


def slot_panel_url(slot: Slot, contribution: SlotContribution, subject: Mapping[str, UUID]) -> str:
    """The route that loads a deferred panel (#1166): the organization, names and ``sysid`` values only."""
    from skeleton.system.dashboard_widgets import DASHBOARD_SLOT

    values = subject_values(slot, subject)
    organization_id = current_context().organization_id
    if slot.name == DASHBOARD_SLOT.name:  # A widget loads through the dashboard's own route.
        return reverse("web:dashboard-widget", kwargs={"organization_id": organization_id, "name": contribution.name})
    kwargs = {"organization_id": organization_id, "slot": slot.name, "name": contribution.name}
    query = urlencode([(name, str(values[name])) for name in slot.subject])
    return f"{reverse('web:slot-panel', kwargs=kwargs)}?{query}"


def _deferred(slot: Slot, contribution: SlotContribution) -> bool:
    return contribution.deferred is True and slot.kind == "panel" and slot.audience == "member"


def _entries(
    request: Any, slot_name: str, subject: Mapping[str, UUID], *, load_deferred: bool = False
) -> tuple[_Entry, ...]:
    slot = get_slot(slot_name)
    if slot is None:
        return ()
    values = subject_values(slot, subject)
    context = current_context()
    key = (
        slot_name,
        context.organization_id,
        context.external,
        getattr(request.user, "pk", None),
        tuple(sorted((name, str(value)) for name, value in values.items())),
        load_deferred,
    )
    memo = getattr(request, _MEMO, None)
    if memo is None:
        memo = {}
        setattr(request, _MEMO, memo)
    if key not in memo:
        shown = visible_contributions(slot_name, user=request.user, subject=values)

        def waits(contribution: SlotContribution) -> bool:
            return _deferred(slot, contribution) and not load_deferred

        def run(shared: bool) -> tuple[_Entry, ...]:
            found = []
            for contribution in shown:
                if waits(contribution):
                    # Its context runs in the region's own request, after the page (#1166).
                    url = slot_panel_url(slot, contribution, values)
                    found.append(_Entry(contribution, SlotItem(contribution, None, (), deferred_url=url)))
                    continue
                entry = _run(request, slot, contribution, values, shared=shared)
                if entry is not None:
                    found.append(entry)
            return tuple(found)

        size = sum(1 for contribution in shown if contribution.context is not None and not waits(contribution))
        memo[key] = in_shared_savepoint(run, size=size)
    return memo[key]


def _run(
    request: Any, slot: Slot, contribution: SlotContribution, subject: dict[str, UUID], *, shared: bool = False
) -> _Entry | None:
    """Run ``context`` in a savepoint and resolve the links; ``None`` when the contribution is hidden.

    ``shared``: the slot's savepoint is already open (``in_shared_savepoint``, #1333), and an
    unexpected error raises ``SharedSavepointFailed`` instead of being logged.
    """
    try:
        if contribution.context is not None:
            # A failed query of the app never breaks the page's transaction.
            with nullcontext() if shared else transaction.atomic():
                data = _checked(slot, contribution.context(request=request, actor=request.user, **subject))
                if data is None and slot.kind in KINDS_WITH_CONTEXT:
                    return _hidden(shared)  # Nothing to show now: a highlight, notice or panel without data.
                urls = _urls(slot, contribution, data, subject)
        else:
            data = _checked(slot, None)
            if data is None and slot.kind in KINDS_WITH_CONTEXT:
                return None
            urls = _urls(slot, contribution, data, subject)
    except REFUSALS:
        return _hidden(shared)
    except Exception as error:  # noqa: BLE001 - a contribution never takes the owner screen down
        if shared:
            raise SharedSavepointFailed from error
        log_internal_error(FAILED_EVENT, error, source="web:slots", reason_code=contribution.name)
        return _Entry(contribution, None) if slot.kind == "panel" else None
    if shared and transaction_broken():
        raise SharedSavepointFailed
    return _Entry(contribution, SlotItem(contribution, data, urls))


def _hidden(shared: bool) -> None:
    """A contribution hidden by a refusal or by having nothing to show; in the slot's savepoint, only if it holds."""
    if shared and transaction_broken():
        raise SharedSavepointFailed
    return None


def _checked(slot: Slot, data: Any) -> Any:
    """The data of ``context`` in the shape of the slot's kind; ``SlotDataError`` when it does not fit.

    ``None`` from a highlight, notice or panel means nothing to show now.
    """
    kind = slot.kind
    if kind in ("action", "tab"):
        if data is None or isinstance(data, bool):
            return data
        raise SlotDataError(f"An {kind} contribution returns None or a bool.")
    if data is None:
        return None
    if kind == "highlight":
        if isinstance(data, Highlight):
            return (data,)
        if (
            isinstance(data, tuple)
            and 0 < len(data) <= HIGHLIGHT_LIMIT
            and all(isinstance(item, Highlight) for item in data)
        ):
            return data
        raise SlotDataError(f"A highlight contribution returns a Highlight or a tuple of 1 to {HIGHLIGHT_LIMIT}.")
    if kind == "notice":
        if isinstance(data, Notice):
            return data
        raise SlotDataError("A notice contribution returns a Notice.")
    if kind == "panel":
        if isinstance(data, Mapping):
            return data
        raise SlotDataError("A panel contribution returns a mapping.")
    raise SlotDataError(f"Unknown slot kind {kind!r}.")


def _urls(slot: Slot, contribution: SlotContribution, data: Any, subject: dict[str, UUID]) -> tuple[str, ...]:
    if slot.kind == "highlight":
        return tuple(_reverse(item.href_name, item.href_args, subject) for item in data)
    if slot.kind == "notice":
        return (_reverse(data.href_name, data.href_args, subject),)
    if slot.kind in ("action", "tab"):
        # Every subject value, the same arguments the system check of the route tries.
        return (_reverse(contribution.url_name, slot.subject, subject),)
    return ()


def _reverse(name: str, args: tuple[str, ...], subject: dict[str, UUID]) -> str:
    """The route ``name`` (``"<namespace>:<name>"``, as given) with the organization and the named subject values only."""
    if not name:
        return ""
    outside = [arg for arg in args if arg not in subject]
    if outside:
        raise ValueError(f"href_args {outside} are not in the slot's subject.")
    kwargs: dict[str, Any] = {arg: subject[arg] for arg in args}
    # The organization always comes from the request's tenant context, never overwritten by subject.
    kwargs["organization_id"] = current_context().organization_id
    return reverse(name, kwargs=kwargs)


def _panel(request: Any, slot: Slot, entry: _Entry) -> dict[str, Any] | None:
    """The panel's frame: its title, a stable id and the app's HTML, the neutral box, or ``None`` when refused."""
    from .fragments import deferred_region_html

    contribution = entry.contribution
    frame_id = "slot-" + contribution.name.replace(".", "-").replace("_", "-")
    if entry.item is not None and entry.item.deferred_url:
        region = deferred_region_html(
            entry.item.deferred_url, request=request, label=gettext("Carregando…"), title=contribution.label
        )
        return {"id": frame_id, "label": contribution.label, "html": region, "deferred": True}
    html = None
    if entry.item is not None:
        values = _panel_values(request, slot, contribution, entry.item.data)
        try:
            with transaction.atomic():  # The template may still run lazy queries of the app.
                html = render_to_string(contribution.template, values)
        except REFUSALS:
            return None
        except Exception as error:  # noqa: BLE001 - a contribution never takes the owner screen down
            log_internal_error(FAILED_EVENT, error, source="web:slots", reason_code=contribution.name)
            html = None
    if html is None:
        html = render_to_string(UNAVAILABLE_TEMPLATE, {"contribution": contribution})
    return {"id": frame_id, "label": contribution.label, "html": SafeString(html)}
