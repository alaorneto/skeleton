"""The configurable internal home of an organization (#624): the published blocks or the default.

Only presentation. The core blocks read with the same authorized queries as their full screens
(``skeleton.flows.inbox`` for the person's tasks, ``skeleton.notifications.inbox`` for their
notifications), always in the request's tenant context and limited to five rows. A ``widget``
block shows only a widget that ``visible_widgets`` returns to this person; a widget of an app
turned off, or whose gate the person does not pass, simply disappears, and a widget that fails
becomes the neutral box (``skeleton.web.widgets``). A deferred widget (the default, #1166) is only
its frame and a deferred region here: its ``context`` runs in ``web:dashboard-widget``.

The widgets with a ``region`` (#1483) come by themselves for the people they are for: ``now`` on
top, ``main`` before the blocks and ``side`` beside them. When some app fills ``main`` for the
person, its content takes the place of the default blocks; blocks the administrator published stay.

Without ``main`` content of an app, the core answers what the person has to do now (#1484): the task
late the longest on top (unless an app fills ``now``), what waits for a decision of who administers
(``skeleton.web.attention``), the next tasks and the unread notices; beside them, where the person
stopped (a deferred region) and the apps. Who has just arrived, with nothing of the kind, gets the
first steps instead.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.shortcuts import render
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_safe

from .views import tenant_page

__all__ = ["HOME_ROWS", "home_blocks", "home_recents", "home_regions", "render_home"]

HOME_ROWS = 5
WELCOME_DAYS = 14
# The notices the tasks of the page already tell.
TASK_NOTICES = ("flows.task_assigned", "flows.task_reminder", "flows.task_overdue")


def home_blocks(
    request: Any, organization_id: Any, blocks: list[dict[str, Any]], *, tasks: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """The blocks ready for ``pages/blocks.html``: data of the core blocks and the widgets' HTML.

    ``tasks``: the rows of the tasks block when the page already read them.
    """
    from skeleton.system.dashboard_widgets import visible_widgets

    from .widgets import render_widget

    kwargs = {"organization_id": organization_id}
    widgets: dict[str, Any] | None = None
    result = []
    told = any(block.get("type") == "tasks" for block in blocks)
    for block in blocks:
        kind = block.get("type")
        if kind == "tasks":
            from skeleton.flows.inbox import task_rows

            rows = tasks if tasks is not None else task_rows(request.user, mine=True, limit=HOME_ROWS)
            result.append({**block, "rows": rows, "url": reverse("flows:tasks", kwargs=kwargs)})
        elif kind == "notifications":
            from skeleton.notifications.inbox import unread_rows

            rows = unread_rows(request.user, limit=HOME_ROWS, exclude=TASK_NOTICES if told else ())
            result.append({**block, "rows": rows, "url": reverse("notifications:organization", kwargs=kwargs)})
        elif kind == "widget":
            if widgets is None:
                widgets = {widget.name: widget for widget in visible_widgets(request.user)}
            widget = widgets.get(block.get("name", ""))
            if widget is None or widget.region:
                continue  # App off or gate not passed: the box disappears, the page stays valid.
            if widget.deferred:
                html = _deferred(request, organization_id, widget)
            else:
                html = render_widget(request, widget)
            result.append({**block, "label": widget.label, "html": html})
        else:
            result.append(block)
    return result


def _deferred(request: Any, organization_id: Any, widget: Any) -> Any:
    from .fragments import deferred_region_html

    url = reverse("web:dashboard-widget", kwargs={"organization_id": organization_id, "name": widget.name})
    return deferred_region_html(url, request=request, label=gettext("Carregando…"), title=widget.label)


def home_regions(request: Any, organization_id: Any) -> dict[str, list[dict[str, Any]]]:
    """``{now, main, side}`` (#1483): the boxes the apps have for this person, each ``{name, label, html}``."""
    from skeleton.system.dashboard_widgets import HOME_REGIONS, visible_widgets

    from .widgets import render_region_widget

    regions: dict[str, list[dict[str, Any]]] = {region: [] for region in HOME_REGIONS}
    for widget in visible_widgets(request.user):
        if widget.region not in regions:
            continue
        html = _deferred(request, organization_id, widget) if widget.deferred else render_region_widget(request, widget)
        if html is not None:
            regions[widget.region].append(
                {"name": widget.name, "label": widget.label, "html": html, "bare": not widget.frame}
            )
    return regions


def _day_line(facts: list[str]) -> str:
    """ "Segunda, 21/12 · 3 tarefas abertas, 1 atrasada.": the date and what is open, never an empty count."""
    today = timezone.localdate()
    day = f"{formats.date_format(today, 'l').split('-')[0].capitalize()}, {formats.date_format(today, 'd/m')}"
    return f"{day} · {', '.join(facts)}." if facts else f"{day}."


def _greeting(user: Any) -> str:
    from .people import display_name

    hour = timezone.localtime().hour
    name = display_name(user).split(" ")[0]
    if hour < 12:
        return gettext("Bom dia, %(name)s") % {"name": name} if name else gettext("Bom dia")
    if hour < 18:
        return gettext("Boa tarde, %(name)s") % {"name": name} if name else gettext("Boa tarde")
    return gettext("Boa noite, %(name)s") % {"name": name} if name else gettext("Boa noite")


def _task_facts(mine: int, late: int) -> list[str]:
    facts = []
    if mine:
        facts.append(ngettext("%(count)s tarefa aberta", "%(count)s tarefas abertas", mine) % {"count": mine})
    if late:
        facts.append(ngettext("%(count)s atrasada", "%(count)s atrasadas", late) % {"count": late})
    return facts


def _first_help(request: Any, organization_id: Any) -> list[dict[str, Any]]:
    """The way into the Ajuda, only where some app has its center on."""
    from .navigation import organization_help_url

    url = organization_help_url(request, organization_id)
    if not url:
        return []
    return [
        {
            "title": gettext("Conheça a Ajuda"),
            "detail": gettext("Como fazer cada coisa, passo a passo"),
            "url": url,
            "icon": "help",
        }
    ]


def _welcome(request: Any, organization: Any, organization_id: Any) -> dict[str, Any] | None:
    """The heading and the first steps of who arrived in the last days; ``None`` for everyone else."""
    from skeleton.access.policies import active_membership
    from skeleton.flows.presentation import day_words

    from .people import display_name

    arrived = active_membership(request.user).created_at
    if arrived < timezone.now() - timedelta(days=WELCOME_DAYS):
        return None
    name = display_name(request.user).split(" ")[0]
    return {
        "title": gettext("Boas-vindas, %(name)s") % {"name": name} if name else gettext("Boas-vindas"),
        "line": gettext("Você entrou na organização %(organization)s %(day)s.")
        % {"organization": organization.name, "day": day_words(arrived)},
        "rows": [
            *_first_help(request, organization_id),
            {
                "title": gettext("Escolha como receber avisos"),
                "detail": gettext("Na tela, por e-mail ou no celular"),
                "url": reverse("notifications:preferences"),
                "icon": "notifications",
            },
            {
                "title": gettext("Complete o seu perfil"),
                "detail": gettext("Nome, idioma e fuso horário"),
                "url": reverse("web:profile"),
                "icon": "account",
            },
        ],
    }


def _core_home(request: Any, organization: Any, organization_id: Any, *, boxed: bool, busy: bool) -> dict[str, Any]:
    """What the core shows when nobody published a page and no app fills ``main`` for this person.

    ``boxed``: an app already has the top of the page. ``busy``: something else on the page waits for
    the person (the setup), so it is not a first day.
    """
    from skeleton.common.db import count_together
    from skeleton.flows.inbox import task_querysets, task_rows
    from skeleton.system.app_registry import is_library
    from skeleton.system.applications import application_states
    from skeleton.system.recent_access import recent_queryset

    from .attention import attention_querysets, attention_rows

    user = request.user
    # One statement says what there is to read: a home with nothing waiting costs no more than that.
    open_now, overdue, available, recent, *waiting = count_together(
        *task_querysets(user), recent_queryset(user), *attention_querysets(request, organization_id)
    )
    rows = task_rows(user, mine=True, limit=HOME_ROWS + 1) if open_now else []
    late = rows.pop(0) if overdue and rows and not boxed else None
    attention = attention_rows(organization_id, waiting)
    welcome = None
    if not (rows or late or available or attention or recent or boxed or busy):
        welcome = _welcome(request, organization, organization_id)
    without_apps = not any(state["effective"] for label, state in application_states().items() if not is_library(label))
    tasks = {"type": "tasks", "heading": gettext("Próximas tarefas") if late else "", "available": available}
    notices = {"type": "notifications", "heading": ""}
    apps = {"type": "apps", "heading": "", "narrow": not without_apps}
    main = [] if late and not rows and not available else [tasks]
    side = []
    if not welcome:
        (side if attention else main).append(notices)
    (main if without_apps else side).append(apps)
    blocks = home_blocks(request, organization_id, main + side, tasks=rows[:HOME_ROWS])
    return {
        "late_task": late,
        "attention": attention,
        "welcome": welcome,
        "with_recents": bool(recent),
        "blocks": blocks[: len(main)],
        "side_blocks": blocks[len(main) :],
        "facts": _attention_facts(attention) or _task_facts(open_now, overdue),
    }


def _attention_facts(attention: list[dict[str, Any]]) -> list[str]:
    if not attention:
        return []
    count = len(attention)
    return [
        ngettext("%(count)s assunto precisa de você", "%(count)s assuntos precisam de você", count) % {"count": count}
    ]


def _attention(request: Any, organization_id: Any) -> dict[str, Any]:
    """What only this person solves, on a home filled by an app or published by the organization (#1484).

    An app does not know about a request to join or an overdue invoice, and the page the organization
    wrote is the same for everyone: neither may hide them from who decides.
    """
    from skeleton.common.db import count_together
    from skeleton.flows.inbox import task_querysets

    from .attention import attention_querysets, attention_rows

    open_now, overdue, *waiting = count_together(
        *task_querysets(request.user)[:2], *attention_querysets(request, organization_id)
    )
    attention = attention_rows(organization_id, waiting)
    return {"attention": attention, "facts": _attention_facts(attention) or _task_facts(open_now, overdue)}


def render_home(
    request: Any,
    organization_id: Any,
    document: dict[str, Any],
    *,
    organization: Any = None,
    default: bool = False,
    **extra: Any,
):
    """The internal home with ``document`` (the published page, the default or a preview).

    ``default`` says nobody published ``document``: its blocks give way to what an app shows in
    ``main`` to this person.
    """
    from skeleton.system.dashboard_widgets import home_heading

    if organization is None:
        from skeleton.service_api.organizations import OrganizationService

        organization = OrganizationService().current(actor=request.user)
    wizard_card = None
    if not extra.get("preview"):
        from .setup_wizard import setup_wizard_home_card

        wizard_card = setup_wizard_home_card(request.user, organization_id)
    regions = home_regions(request, organization_id)
    heading = home_heading(request.user)
    core: dict[str, Any] = {}
    if default and not regions["main"]:
        core = _core_home(
            request, organization, organization_id, boxed=bool(regions["now"]), busy=wizard_card is not None
        )
    else:
        blocks = [] if default else list(document.get("blocks", []))
        core["blocks"] = home_blocks(request, organization_id, blocks)
        core |= _attention(request, organization_id)
        if extra.get("preview"):
            core["attention"] = []  # The page being written, without what waits for who writes it.
    welcome = core.get("welcome")
    if heading is None:
        title, line = _greeting(request.user), _day_line(core.pop("facts"))
        heading = {"title": welcome["title"] if welcome else title, "line": welcome["line"] if welcome else line}
    return render(
        request,
        "skeleton/web/dashboard.html",
        {
            "organization": organization,
            "organization_id": organization_id,
            "regions": regions,
            "heading": heading,
            "can_invite": _can_invite(request, organization_id),
            **core,
            "setup_wizard_card": wizard_card,
            **extra,
        },
    )


def _can_invite(request: Any, organization_id: Any) -> bool:
    from skeleton.access.capabilities import INVITATIONS_MANAGE

    from .navigation import navigation_facts

    return INVITATIONS_MANAGE in navigation_facts(request, request.user, organization_id)["capabilities"]


@tenant_page()
@require_safe
def home_recents(request: Any, organization_id: Any) -> Any:
    """``/o/<org>/dashboard/recents/``: "Continuar de onde parei", loaded after the page (#1484).

    The person's own recent accesses, resolved now by the same authorized reading of the search; an item
    she no longer reads is left out.
    """
    from skeleton.records.search import list_recent

    from .fragments import render_fragment

    return render_fragment(
        request,
        "skeleton/web/pages/home-recents.html",
        {"items": list_recent(request.user, limit=HOME_ROWS), "organization_id": organization_id},
        title=gettext("Continuar de onde parei"),
        back_url=reverse("web:dashboard", kwargs={"organization_id": organization_id}),
    )
