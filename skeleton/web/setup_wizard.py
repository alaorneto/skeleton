"""Web frame, home card and entry point for the app-contributed setup wizard (#1106).

After the steps of the apps comes one step of the core, "Equipe" (#1486): inviting the people. It is
optional and shows only to who may invite: it never blocks a step, never changes whether the
organization is ready and is not in ``SetupWizardService``, which answers about the apps' steps.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from django.http import Http404, HttpRequest, HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_safe

from skeleton.access.capabilities import APPS_MANAGE, INVITATIONS_MANAGE, has_capability
from skeleton.system.setup_wizard import SetupProgress, SetupStepState, all_setup_steps, setup_progress
from skeleton.web.views import tenant_page

__all__ = [
    "TEAM_STEP",
    "can_open_setup_wizard",
    "organization_setup",
    "setup_step_context",
    "setup_step_url",
    "setup_wizard_home_card",
    "wizard_progress",
]

TEAM_STEP = "core.team"


def can_open_setup_wizard(user: Any) -> bool:
    """Whether the user may open the organization setup wizard (same gate as app configuration)."""
    return has_capability(user, APPS_MANAGE)


def setup_step_url(step: SetupStepState, organization_id: Any) -> str:
    return reverse(step.url_name, kwargs={"organization_id": organization_id})


def _team_invited() -> bool:
    """Whether someone besides the first person came in or was invited."""
    from skeleton.tenancy.models import Invitation, Membership

    return Invitation.objects.exists() or Membership.objects.filter(is_active=True)[:2].count() > 1


def wizard_progress(user: Any) -> SetupProgress:
    """The steps of the apps and, for who may invite, the core's own last one, which is optional."""
    progress = setup_progress(user)
    if not progress.steps or not has_capability(user, INVITATIONS_MANAGE):
        return progress
    done = _team_invited()
    number = progress.total + 1
    team = SetupStepState(
        code=TEAM_STEP,
        label=gettext("Equipe"),
        description=gettext("Convide quem vai trabalhar com você. Cada pessoa recebe um e-mail."),
        order=progress.steps[-1].order + 1,
        number=number,
        url_name="web:setup-team",
        owner_app="",
        done=done,
        current=progress.ready and not done,
        unlocked=True,
    )
    return replace(
        progress,
        steps=(*progress.steps, team),
        total=number,
        completed=progress.completed + int(done),
        current_number=number if progress.ready else progress.current_number,
    )


def setup_step_context(
    request: HttpRequest, organization_id: Any, step_code: str
) -> dict[str, Any] | HttpResponseRedirect:
    """Build frame context for an app's setup step, or redirect if an earlier step is still pending.

    Returns a redirect to the first pending step when ``step_code`` is locked; raises ``Http404``
    when ``step_code`` is not among the organization's effective setup steps. The app view keeps
    its own authorization check.
    """
    progress = wizard_progress(request.user)
    step = progress.step(step_code)
    if step is None:
        raise Http404
    if not step.unlocked and progress.first_pending is not None:
        return redirect(setup_step_url(progress.first_pending, organization_id))

    flow_steps = []
    for item in progress.steps:
        linkable = item.done or item.current
        url = ""
        if linkable:
            try:
                url = setup_step_url(item, organization_id)
            except NoReverseMatch:
                url = ""
        flow_steps.append(
            {
                "number": item.number,
                "label": item.label,
                "current": item.code == step.code,
                "done": item.done,
                "url": url,
            }
        )

    dashboard_url = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    index = step.number - 1
    prev_url = setup_step_url(progress.steps[index - 1], organization_id) if index > 0 else dashboard_url
    next_url = (
        setup_step_url(progress.steps[index + 1], organization_id) if index + 1 < progress.total else dashboard_url
    )
    return {
        "organization_id": organization_id,
        "flow_steps": flow_steps,
        "wizard_progress": progress,
        "wizard_step": step,
        "wizard_prev_url": prev_url,
        "wizard_next_url": next_url,
        "wizard_is_last": index + 1 == progress.total,
        # Leaving a step for later: nothing is written and the home keeps showing where to go on.
        "wizard_later_url": dashboard_url,
        "breadcrumbs": [
            {
                "label": gettext("Configuração"),
                "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
            },
            {
                "label": gettext("Aplicativos"),
                "url": reverse("application-list", kwargs={"organization_id": organization_id}),
            },
            {"label": step.label},
        ],
        "settings_area": True,
    }


def setup_wizard_home_card(user: Any, organization_id: Any) -> dict[str, Any] | None:
    """Home card data while setup steps remain pending; ``None`` once ready or without permission."""
    if not all_setup_steps() or not can_open_setup_wizard(user):
        return None
    progress = wizard_progress(user)
    if not progress.steps or progress.ready or progress.first_pending is None:
        return None
    pending = progress.first_pending
    try:
        step_url = setup_step_url(pending, organization_id)
    except NoReverseMatch:
        return None
    return {
        "current_number": progress.current_number,
        "total": progress.total,
        "completed": progress.completed,
        "step_label": pending.label,
        "step_description": pending.description,
        "url": step_url,
        "wizard_url": reverse("web:organization-setup", kwargs={"organization_id": organization_id}),
    }


@tenant_page(capability=APPS_MANAGE)
@require_safe
def organization_setup(request: HttpRequest, organization_id: Any) -> HttpResponseRedirect:
    """Entry point ``/o/<org>/setup/``: redirect to the first pending step (or the first when ready)."""
    progress = wizard_progress(request.user)
    if not progress.steps:
        raise Http404
    team = progress.step(TEAM_STEP)
    waiting = team if team is not None and not team.done else None
    target = progress.first_pending or waiting or progress.steps[0]
    return redirect(setup_step_url(target, organization_id))
