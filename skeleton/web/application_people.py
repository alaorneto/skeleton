"""Who uses an app, seen and chosen from the app's own page (#1486).

The block "Quem usa" shows the app's access profiles with the people in each one and the other roles
that open it (``skeleton.access.app_users``), only to who may read people or accesses. Choosing
people is putting them in the managed group of a profile, by the same service as the group page
(``assignments.add_group_members``): it needs ``access.manage`` besides the gate of the apps
screens, and only groups of this app's profiles are accepted.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.access import app_users, assignments, overview
from skeleton.access.capabilities import ACCESS_MANAGE, APPS_MANAGE, capabilities_for, require_capability
from skeleton.system.administration import require_apps_manager
from skeleton.web.people_forms import AppPeopleForm, display_name
from skeleton.web.people_views import FAILURES
from skeleton.web.role_views import report_people
from skeleton.web.views import form_error, tenant_page

__all__ = ["after_activation", "app_use_block", "application_people", "application_trail", "people_text"]


def people_text(count: int) -> str:
    if not count:
        return gettext("Ninguém ainda")
    return gettext("1 pessoa") if count == 1 else gettext("%(count)s pessoas") % {"count": count}


def application_trail(organization_id: Any, current: Any, *between: dict[str, Any]) -> list[dict[str, Any]]:
    """ "Configuração › Aplicativos › ...", the way back from every page of an app."""
    return [
        {
            "label": gettext("Configuração"),
            "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
        },
        {
            "label": gettext("Aplicativos"),
            "url": reverse("application-list", kwargs={"organization_id": organization_id}),
        },
        *between,
        {"label": current},
    ]


def _names(profile: app_users.ProfileUse) -> str:
    names = [display_name(user) for user in profile.first]
    more = profile.people - len(names)
    if more > 0:
        return gettext("%(names)s e mais %(count)s") % {"names": ", ".join(names), "count": more}
    return overview.join_words(names)


def app_use_block(user: Any, organization_id: Any, app_label: str, *, effective: bool) -> dict[str, Any] | None:
    """The rows of "Quem usa" with the actions this person has, or None for who may not read people.

    A constant number of queries. ``nobody`` says that only who administers sees the app.
    """
    if not app_users.may_see_people(user):
        return None
    use = app_users.app_use(app_label)
    manages = ACCESS_MANAGE in capabilities_for(user)
    add_url = reverse("application-people", kwargs={"organization_id": organization_id, "app_label": app_label})

    def access(resource: str, page: str = "list", sysid: Any = None) -> str:
        kwargs = {"organization_id": organization_id, "resource": resource}
        return reverse(f"web:access-{page}", kwargs={**kwargs, "sysid": sysid} if sysid else kwargs)

    profiles = [
        {
            "label": profile.label,
            "description": profile.description,
            "people": _names(profile) or people_text(0),
            "url": access("groups", "edit", profile.group.pk) if manages and profile.group else "",
            "add_url": f"{add_url}?profile={profile.group.pk}" if manages and effective and profile.group else "",
        }
        for profile in use.profiles
    ]
    roles = [
        {
            "label": role.name,
            "people": people_text(role.people),
            "url": access("roles", "edit", role.role_id) if manages else "",
        }
        for role in use.roles
    ]
    return {
        "profiles": profiles,
        "roles": roles,
        "by_app": use.people is None,  # No table of the app takes permissions: the app itself decides.
        "nobody": use.people == 0,
        "add_url": add_url if manages and effective and any(row["add_url"] for row in profiles) else "",
        "roles_url": access("roles") if manages else "",
        "groups_url": access("groups") if manages else "",
    }


def after_activation(request: Any, organization_id: Any, app_label: str, label: str) -> Any:
    """Where activating an app leads: straight to "Quem usa" for who gives access and has whom to choose.

    The others stay on the page of the app, with what is missing said in the message. Whoever may not
    read people learns nothing about who has access.
    """
    if ACCESS_MANAGE in capabilities_for(request.user):
        if app_users.app_use(app_label).people == 0 and app_users.profile_groups(app_label):
            messages.success(request, gettext("%(label)s está ativo. Falta escolher quem usa.") % {"label": label})
            return redirect("application-people", organization_id=organization_id, app_label=app_label)
        messages.success(request, gettext("%(label)s está ativo.") % {"label": label})
    else:
        messages.success(
            request,
            gettext("%(label)s está ativo. Quem cuida dos acessos escolhe quem usa.") % {"label": label},
        )
    return redirect("application-admin", organization_id=organization_id, app_label=app_label)


def _gate(request: Any, kwargs: dict[str, Any]) -> str:
    require_apps_manager(request.user)
    return str(APPS_MANAGE)


@tenant_page(capability=_gate)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def application_people(request: Any, organization_id: Any, app_label: str) -> Any:
    """Choose an access profile of the app and who gets it, without going through the groups."""
    from skeleton.service_api.applications import ApplicationAdministrationService
    from skeleton.system.applications import application_states

    require_capability(request.user, ACCESS_MANAGE)
    state = ApplicationAdministrationService().application(actor=request.user, app_label=app_label)  # 404 if hidden.
    if not application_states()[app_label]["effective"]:
        raise Http404
    profiles = app_users.profile_groups(app_label)
    if not profiles:
        raise Http404
    page = reverse("application-admin", kwargs={"organization_id": organization_id, "app_label": app_label})
    form = AppPeopleForm(
        request.POST if request.method == "POST" else None,
        initial={"profile": _asked_profile(request, profiles)},
        organization_id=organization_id,
        profiles=profiles,
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            profile = form.profile()
            members = list(overview.active_members().filter(pk__in=form.cleaned_data["people"]))
            already = _already(profile.group)
            try:
                result = assignments.add_group_members(
                    profile.group,
                    user=request.user,
                    memberships=[member for member in members if member.pk not in already],
                )
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                report_people(
                    request,
                    result,
                    [member for member in members if member.pk in already],
                    one=gettext("%(people)s já pode usar %(target)s."),
                    many=gettext("%(people)s já podem usar %(target)s."),
                    present=gettext("Já tinham esse acesso a %(target)s: %(people)s."),
                    target=state.label,
                )
                return redirect(page)
    return render(
        request,
        "skeleton/web/application_people.html",
        {
            "title": gettext("Quem usa %(app)s") % {"app": state.label},
            "description": gettext("As pessoas passam a ver o aplicativo na hora."),
            "form": form,
            # Only who is there already: this page is the one that adds.
            "use": app_use_block(request.user, organization_id, app_label, effective=False),
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": application_trail(organization_id, gettext("Quem usa"), {"label": state.label, "url": page}),
        },
        status=status,
    )


def _asked_profile(request: Any, profiles: list[Any]) -> str:
    """The profile whose button brought the person here, or the first one."""
    offered = {str(profile.group.pk) for profile in profiles}
    asked = request.GET.get("profile", "")
    return asked if asked in offered else str(profiles[0].group.pk)


def _already(group: Any) -> set[UUID]:
    from skeleton.access.models import GroupMember

    return set(GroupMember.objects.filter(group=group).values_list("membership_id", flat=True))
