"""The settings area of an organization (#621): the hub ``/o/<org>/admin/``.

Only presentation: the hub lists, by group, the entries of ``SETTINGS_GROUPS`` this person sees;
each target view keeps its own authorization. Every member has the personal group (#1029), so
every member reaches the hub; the administrative groups show only to whom opens their gates.
"""

from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext

from skeleton.web.navigation import administers, can_open_settings, settings_navigation_for
from skeleton.web.views import tenant_page

__all__ = [
    "home_page_editor",
    "membership",
    "organization_admin",
    "organization_home_page",
    "organization_public_page",
    "public_page_editor",
]


@tenant_page()
def organization_admin(request, organization_id):
    """``/o/<org>/admin/``: the overview of the settings area (#1323).

    First what waits for a decision, then the numbers of the organization and the index of the areas.
    Every number and every pending item is read only for whom passes the gate of the screen it
    leads to, in the tenant context of the request. A plain member has nothing here to configure and
    goes to their own membership (#1483).
    """
    groups = settings_navigation_for(request, organization_id)
    if not can_open_settings(groups):
        raise Http404
    if not administers(groups):
        return redirect("web:membership", organization_id=organization_id)  # A plain member has only "Você".
    return render(
        request,
        "skeleton/web/settings/hub.html",
        {
            "title": gettext("Configuração"),
            "groups": groups,
            "sections": _overview_sections(groups),
            "organization_id": organization_id,
            **_overview_facts(request, organization_id),
        },
    )


def _overview_sections(groups):
    """The index of the overview: the areas under the headings of the rail, each with what is inside.

    An area card says its tabs ("Membros · Convites · Pessoas externas"), or what its only screen is
    for; the pages of the person and the screens of apps keep one card each.
    """
    sections = []
    by_section = {}
    for group in groups:
        if group.get("list"):
            sections.append(
                {
                    "id": group["id"],
                    "label": group["label"],
                    "icon_svg": group.get("icon_svg", ""),
                    "cards": [
                        {
                            "label": entry["label"],
                            "icon": entry["icon"],
                            "icon_svg": entry.get("icon_svg", ""),
                            "url": entry["url"],
                            "text": entry["description"],
                        }
                        for entry in group["items"]
                    ],
                }
            )
            continue
        section = by_section.get(group["section"])
        if section is None:
            section = {
                "id": group["section"].replace(".", "-") or "personal",
                "label": group["section_label"] or gettext("Você"),
                "icon_svg": "",
                "cards": [],
            }
            by_section[group["section"]] = section
            sections.append(section)
        tabs = [item for item in group["items"] if item["tab"]]
        if not group["section"]:
            # What is the person's own: one card per page, two of them outside the organization.
            section["cards"].extend(
                {
                    "label": item["label"],
                    "icon": item["icon"],
                    "icon_svg": "",
                    "url": item["url"],
                    "text": item["description"],
                }
                for item in group["items"]
            )
            continue
        text = tabs[0]["description"] if len(tabs) == 1 else " · ".join(str(item["label"]) for item in tabs)
        section["cards"].append(
            {
                "label": group["label"],
                "icon": group["icon"],
                "icon_svg": group["icon_svg"],
                "url": group["url"],
                "text": text,
            }
        )
    return sections


def _overview_facts(request, organization_id):
    """Numbers and pending items of the overview, each one only behind the gate of its own screen.

    One statement counts members, open invitations and open join requests (``count_together``);
    the apps come from the states the shell already read for this request.
    """
    from django.urls import reverse
    from django.utils import timezone

    from skeleton.access.capabilities import ADMISSION_DECIDE, APPS_MANAGE, RESOURCE_VIEW_CAPABILITIES
    from skeleton.common.db import count_together
    from skeleton.tenancy.admission import pending_requests
    from skeleton.tenancy.models import Invitation, Membership
    from skeleton.web.navigation import navigation_facts
    from skeleton.web.setup_wizard import setup_wizard_home_card

    capabilities = navigation_facts(request, request.user, organization_id)["capabilities"]
    sees_members = RESOURCE_VIEW_CAPABILITIES["memberships"] in capabilities
    sees_invitations = RESOURCE_VIEW_CAPABILITIES["invitations"] in capabilities
    decides = ADMISSION_DECIDE in capabilities
    manages_apps = APPS_MANAGE in capabilities
    members, invitations, requests = count_together(
        Membership.objects.filter(is_active=True) if sees_members else None,
        Invitation.objects.filter(accepted_at__isnull=True, expires_at__gt=timezone.now())
        if sees_invitations
        else None,
        pending_requests() if decides else None,
    )

    def url(name, **kwargs):
        return reverse(name, kwargs={"organization_id": organization_id, **kwargs})

    stats = []
    if sees_members:
        stats.append({"key": "members", "value": members, "url": url("web:access-list", resource="memberships")})
    if sees_invitations:
        stats.append(
            {"key": "invitations", "value": invitations, "url": url("web:access-list", resource="invitations")}
        )
    if decides:
        stats.append({"key": "requests", "value": requests, "url": url("web:join-requests")})
    if manages_apps:
        from skeleton.system.app_registry import is_library
        from skeleton.system.applications import application_states

        active = sum(
            1
            for label, state in application_states().items()
            if state["available"] and state["enabled"] and not is_library(label)
        )
        stats.append({"key": "apps", "value": active, "url": url("application-list")})
    return {
        "stats": stats,
        # Whoever may decide something here sees the block, also empty ("Nada precisa de você agora.").
        "shows_pending": decides or manages_apps,
        "join_requests": requests if decides else 0,
        "join_requests_url": url("web:join-requests") if decides else "",
        "setup_wizard_card": setup_wizard_home_card(request.user, organization_id) if manages_apps else None,
    }


@tenant_page()
def membership(request, organization_id):
    """``/o/<org>/admin/me/``: the person's own membership here and the way out of it (#1029).

    Reads only the active membership of ``request.user``, the roles it holds (directly or by a
    group), its groups and, for who does not administer the organization, what those roles open
    in each app (#1485: the policies decide, ``access.overview`` explains); leaving stays on ``web:leave-organization``, with CSRF and the membership revision.
    """
    from skeleton.access import overview
    from skeleton.access.policies import active_membership, is_organization_admin

    record = active_membership(request.user)
    if record is None:
        raise Http404
    held = overview.holdings([record])[record.pk]
    through_groups = [role for roles in held.group_roles.values() for role in roles]
    roles = sorted({role.name for role in (*held.roles, *through_groups)}, key=str.casefold)
    shows_access = not is_organization_admin(request.user)
    access = [row for row in overview.member_access(record, held) if not row.blocked] if shows_access else []
    return render(
        request,
        "skeleton/web/settings/membership.html",
        {
            "title": gettext("Seu vínculo"),
            "membership": record,
            "roles": roles,
            "groups": [group.name for group in held.groups],
            "shows_access": shows_access,
            "access": access,
            "organization_id": organization_id,
        },
    )


# --------------------------------------------------------------------------- organization pages (#623, #624)


class _OrganizationPageStore:
    """The editor's store over ``skeleton.tenancy.pages`` for one slot of the context organization."""

    def __init__(self, actor, slot):
        self.actor, self.slot = actor, slot

    def load(self):
        from skeleton.tenancy.pages import organization_page

        return organization_page(self.slot)

    def save(self, *, document, published, expected_revision):
        from skeleton.tenancy.pages import save_organization_page

        return save_organization_page(
            actor=self.actor,
            slot=self.slot,
            document=document,
            published=published,
            expected_revision=expected_revision,
        )


def _require_admin(request):
    from skeleton.access.policies import is_organization_admin

    if not is_organization_admin(request.user):
        raise Http404  # Delegated managers and members: the same neutral 404 as a missing page.


def _public_preview(request, state, organization_id):
    from django.urls import reverse

    from skeleton.service_api.organizations import OrganizationService
    from skeleton.web.public_page import public_page

    back_url = reverse("web:organization-page-public", kwargs={"organization_id": organization_id})
    return public_page(
        request,
        state,
        scope="organization",
        organization_name=OrganizationService().current(actor=request.user).name,
        preview=(state.published, back_url),
    )


def public_page_editor(request, organization_id):
    from django.urls import reverse

    from skeleton.common.page_blocks import ORGANIZATION_PUBLIC
    from skeleton.tenancy.organization_settings import current_settings
    from skeleton.web.page_editor import PageEditor

    settings_row = current_settings()
    address_off = settings_row is None or not settings_row.site_enabled
    return PageEditor(
        kind=ORGANIZATION_PUBLIC,
        store=_OrganizationPageStore(request.user, "public"),
        url_name="web:organization-page-public",
        url_kwargs={"organization_id": organization_id},
        base_template="skeleton/web/base.html",
        title=gettext("Página pública"),
        eyebrow=gettext("Organização"),
        description=gettext(
            "O que quem não entrou vê no endereço próprio da organização, com o nome, a cor e o logo dela. "
            "Sem página publicada, o endereço leva ao login, como antes. Use blocos de texto simples ou um "
            "modelo de página oferecido pela instância."
        ),
        scope="organization",
        notice=gettext("A página só aparece no endereço próprio da organização, que está desligado.")
        if address_off
        else "",
        notice_link=(
            gettext("Configurações gerais"),
            reverse("web:organization-settings", kwargs={"organization_id": organization_id}),
        )
        if address_off
        else None,
        preview=lambda request, state: _public_preview(request, state, organization_id),
        extra_context={"organization_id": organization_id},  # The organization shell (sidebar).
    )


@tenant_page()
def organization_public_page(request, organization_id, operation, index=None):
    """``/o/<org>/admin/pages/public/``: the shared block editor (#619) over the public page."""
    from skeleton.web.page_editor import dispatch

    _require_admin(request)
    return dispatch(request, public_page_editor(request, organization_id), operation, index=index)


def _home_preview(request, state, organization_id):
    from django.urls import reverse

    from skeleton.web.home import render_home

    return render_home(
        request,
        organization_id,
        state.document,
        preview=True,
        published=state.published,
        back_url=reverse("web:organization-page-home", kwargs={"organization_id": organization_id}),
    )


def home_page_editor(request, organization_id):
    from skeleton.common.page_blocks import ORGANIZATION_HOME
    from skeleton.system.dashboard_widgets import visible_widgets
    from skeleton.web.page_editor import PageEditor

    # The administrator chooses among the widgets they see; any registered name stays valid (#624).
    choices = tuple((widget.name, widget.label) for widget in visible_widgets(request.user) if not widget.region)
    return PageEditor(
        kind=ORGANIZATION_HOME,
        store=_OrganizationPageStore(request.user, "home"),
        url_name="web:organization-page-home",
        url_kwargs={"organization_id": organization_id},
        base_template="skeleton/web/base.html",
        title=gettext("Página inicial"),
        eyebrow=gettext("Organização"),
        description=gettext(
            "O início que os membros veem ao entrar na organização: textos, contatos, links, os aplicativos, "
            "as tarefas e as notificações de cada pessoa e os quadros dos aplicativos. Sem página publicada, "
            "vale o padrão: aplicativos, minhas tarefas e notificações. Cada pessoa só vê o que já pode ver."
        ),
        widget_choices=choices,
        preview=lambda request, state: _home_preview(request, state, organization_id),
        extra_context={"organization_id": organization_id},
    )


@tenant_page()
def organization_home_page(request, organization_id, operation, index=None):
    """``/o/<org>/admin/pages/home/``: the shared block editor (#619) over the internal home (#624)."""
    from skeleton.web.page_editor import dispatch

    _require_admin(request)
    return dispatch(request, home_page_editor(request, organization_id), operation, index=index)
