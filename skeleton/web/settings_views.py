"""The settings area of an organization (#621): the hub ``/o/<org>/admin/``.

Only presentation: the hub lists, by group, the entries of ``SETTINGS_GROUPS`` this person sees;
each target view keeps its own authorization. Every member has the personal group (#1029), so
every member reaches the hub; the administrative groups show only to whom opens their gates.
"""

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext, ngettext

from skeleton.web.navigation import administers, can_open_settings, settings_navigation_for
from skeleton.web.views import tenant_page

__all__ = [
    "home_page_editor",
    "membership",
    "organization_admin",
    "organization_home_page",
    "organization_public_page",
    "organization_public_page_address",
    "public_page_editor",
]


@tenant_page()
def organization_admin(request, organization_id):
    """``/o/<org>/admin/``: the overview of the settings area (#1323).

    The numbers of the organization, what waits for a decision and the settings of the apps, which are
    not in the rail (#1486). The index of the areas shows only to who would otherwise see an empty page.
    Every number and every pending item is read only for whom passes the gate of the screen it
    leads to, in the tenant context of the request. A plain member has nothing here to configure and
    goes to their own membership (#1483).
    """
    groups = settings_navigation_for(request, organization_id)
    if not can_open_settings(groups):
        raise Http404
    if not administers(groups):
        return redirect("web:membership", organization_id=organization_id)  # A plain member has only "Você".
    app_cards = _app_cards(request, organization_id, groups)
    facts = _overview_facts(request, organization_id)
    return render(
        request,
        "skeleton/web/settings/hub.html",
        {
            "title": gettext("Visão geral"),
            "groups": groups,
            "app_cards": app_cards,
            "sections": [] if facts["stats"] or facts["shows_pending"] or app_cards else _overview_sections(groups),
            "organization_id": organization_id,
            **facts,
        },
    )


def _app_cards(request, organization_id, groups):
    """One card per app, or suite, with settings of its own outside the areas of the rail (#1486).

    An app with one screen links it. With several, the card opens the page of the app, which lists
    them; who does not manage the apps has no such page and gets one card for each screen.
    """
    from django.urls import reverse

    from skeleton.access.capabilities import APPS_MANAGE
    from skeleton.access.overview import join_words
    from skeleton.web.navigation import navigation_facts

    manages = APPS_MANAGE in navigation_facts(request, request.user, organization_id)["capabilities"]
    cards = []
    for group in groups:
        if not group.get("list"):
            continue
        by_app = {}
        for entry in group["items"]:
            by_app.setdefault(entry.get("app_label") or entry.get("suite_id"), []).append(entry)
        for app_label, entries in by_app.items():
            first = entries[0]
            icon = {"icon": first["icon"], "icon_svg": first.get("icon_svg", "") or group.get("icon_svg", "")}
            if len(entries) > 1 and not manages:
                cards.extend(
                    {**icon, "label": entry["label"], "text": entry["description"], "url": entry["url"]}
                    for entry in entries
                )
                continue
            url = first["url"]
            if len(entries) > 1:
                kwargs = {"organization_id": organization_id, "app_label": app_label}
                url = reverse("application-admin", kwargs=kwargs)
            names = [str(entry["label"]) for entry in entries]
            text = join_words([names[0], *(name[:1].lower() + name[1:] for name in names[1:])])
            cards.append({**icon, "label": first["description"], "text": text, "url": url})
    return cards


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

    from skeleton.access.capabilities import (
        ADMISSION_DECIDE,
        APPS_MANAGE,
        INVITATIONS_MANAGE,
        RESOURCE_VIEW_CAPABILITIES,
    )
    from skeleton.common.db import count_together
    from skeleton.tenancy.admission import pending_requests
    from skeleton.tenancy.models import Invitation, Membership
    from skeleton.web.attention import attention_querysets, attention_rows
    from skeleton.web.navigation import navigation_facts
    from skeleton.web.setup_wizard import setup_wizard_home_card

    capabilities = navigation_facts(request, request.user, organization_id)["capabilities"]
    sees_members = RESOURCE_VIEW_CAPABILITIES["memberships"] in capabilities
    sees_invitations = RESOURCE_VIEW_CAPABILITIES["invitations"] in capabilities
    decides = ADMISSION_DECIDE in capabilities
    manages_apps = APPS_MANAGE in capabilities
    members, invitations, requests, *waiting = count_together(
        Membership.objects.filter(is_active=True) if sees_members else None,
        Invitation.objects.filter(accepted_at__isnull=True, expires_at__gt=timezone.now())
        if sees_invitations
        else None,
        pending_requests() if decides else None,
        *attention_querysets(request, organization_id),
    )

    def url(name, **kwargs):
        return reverse(name, kwargs={"organization_id": organization_id, **kwargs})

    stats = []
    if sees_members:
        from skeleton.system.limits import MEMBERS, limit_status

        limit = limit_status(MEMBERS).limit
        stats.append(
            {
                "key": "members",
                "value": members,
                "url": url("web:access-list", resource="memberships"),
                "hint": gettext("de %(limit)s vagas") % {"limit": limit} if limit is not None else "",
            }
        )
    if sees_invitations:
        # ``waiting`` follows attention_querysets: requests, invoices, expired invitations, steps.
        expired = waiting[2] if INVITATIONS_MANAGE in capabilities else 0
        hint = ngettext("%(count)s vencido", "%(count)s vencidos", expired) % {"count": expired} if expired else ""
        stats.append(
            {
                "key": "invitations",
                "value": invitations,
                "url": url("web:access-list", resource="invitations"),
                "hint": hint,
            }
        )
    if decides:
        hint = ""
        if requests:
            from skeleton.flows.presentation import day_words

            oldest = pending_requests().values_list("created_at", flat=True).first()
            hint = gettext("o mais antigo: %(day)s") % {"day": day_words(oldest)} if oldest else ""
        stats.append({"key": "requests", "value": requests, "url": url("web:join-requests"), "hint": hint})
    if manages_apps:
        from skeleton.system.app_registry import is_library
        from skeleton.system.applications import application_states

        active = sum(
            1
            for label, state in application_states().items()
            if state["available"] and state["enabled"] and not is_library(label)
        )
        stats.append({"key": "apps", "value": active, "url": url("application-list"), "hint": ""})
    # The same rows of the home (#1484), and the setup that is still open.
    pending = attention_rows(organization_id, waiting, origin="settings")
    wizard = setup_wizard_home_card(request.user, organization_id) if manages_apps else None
    if wizard is not None:
        step = {"current": wizard["current_number"], "total": wizard["total"]}
        pending.append(
            {
                "title": gettext("Configuração inicial: passo %(current)s de %(total)s") % step,
                "detail": wizard["step_label"],
                "icon": "configuration",
                "tone": "brand",
                "action": {"label": gettext("Continuar"), "url": wizard["wizard_url"]},
            }
        )
    return {
        "stats": stats,
        "invite_url": url("web:access-create", resource="invitations") if INVITATIONS_MANAGE in capabilities else "",
        # Whoever may decide something here sees the block, also empty ("Nada precisa de você agora.").
        "shows_pending": decides or manages_apps or bool(pending),
        "pending": pending,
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


def _settings_crumb(organization_id):
    from django.urls import reverse

    return {
        "label": gettext("Geral"),
        "url": reverse("web:organization-settings", kwargs={"organization_id": organization_id}),
    }


def _public_standing(state, organization_id):
    """What is missing for a visitor to see the public page: publish it, then the address (#1489).

    The address is one of the settings: turning it on is a separate write, with their revision. When
    the platform locked it off, or the instance offers none, the panel says so and offers nothing.
    """
    from django.urls import reverse

    from skeleton.tenancy.organization_settings import current_settings, revision_of, site_refusal
    from skeleton.tenancy.setting_locks import locked_fields
    from skeleton.tenancy.site import organization_origin, site_of, site_origin
    from skeleton.web.page_editor import PageStanding

    row = current_settings()
    address_on = row is not None and row.site_enabled
    site = site_of(organization_id) if address_on else None
    address = site_origin(site) if site is not None else None
    if not state.published:
        detail = gettext("Confira os blocos e publique. Depois falta ligar o endereço próprio.")
        if address:
            detail = gettext("Confira os blocos e publique. Ela vai aparecer em %(address)s.") % {"address": address}
        return PageStanding(
            "draft",
            now={
                "eyebrow": gettext("Rascunho"),
                "title": gettext("Só quem administra vê esta página"),
                "detail": detail,
            },
        )
    if address:
        return PageStanding("on_air", address=address)
    organization = _current_organization(organization_id)
    refusal = site_refusal(organization)
    if refusal or "site_enabled" in locked_fields("organization"):
        return PageStanding(
            "off_air",
            now={
                "eyebrow": gettext("Fora do ar"),
                "title": gettext("A página está publicada, mas ninguém de fora a vê"),
                "detail": refusal
                or gettext(
                    "O endereço próprio desta organização foi desligado pela plataforma. Para ligá-lo, fale com "
                    "quem cuida da plataforma."
                ),
            },
        )
    return PageStanding(
        "off_air",
        now={
            "eyebrow": gettext("Falta 1 passo"),
            "title": gettext("Ligue o endereço próprio para a página aparecer"),
            "detail": gettext(
                "Ela vai ficar em %(address)s, visível para qualquer pessoa, com o nome, a cor e o logo da organização."
            )
            % {"address": organization_origin(organization.slug)},
            "primary": {
                "label": gettext("Ligar endereço próprio"),
                "url": reverse("web:organization-page-public-address", kwargs={"organization_id": organization_id}),
                "icon": "globe",
                "method": "post",
                "fields": {"revision": revision_of(row)},
            },
        },
    )


def _current_organization(organization_id):
    from skeleton.tenancy.models import Organization

    return Organization.objects.get(pk=organization_id)


def public_page_editor(request, organization_id):
    from skeleton.common.page_blocks import ORGANIZATION_PUBLIC
    from skeleton.web.page_editor import PageEditor

    return PageEditor(
        kind=ORGANIZATION_PUBLIC,
        store=_OrganizationPageStore(request.user, "public"),
        url_name="web:organization-page-public",
        url_kwargs={"organization_id": organization_id},
        base_template="skeleton/web/base.html",
        title=gettext("Página pública"),
        eyebrow=gettext("Organização"),
        description=gettext("O que visitantes veem antes de entrar."),
        scope="organization",
        crumbs=(_settings_crumb(organization_id),),
        blocks_help=gettext("Sem página publicada, o endereço próprio leva à entrada."),
        standing=lambda state: _public_standing(state, organization_id),
        preview=lambda request, state: _public_preview(request, state, organization_id),
        extra_context={"organization_id": organization_id},  # The organization shell (sidebar).
    )


@tenant_page()
def organization_public_page(request, organization_id, operation, index=None):
    """``/o/<org>/admin/pages/public/``: the shared block editor (#619) over the public page."""
    from skeleton.web.page_editor import dispatch

    _require_admin(request)
    return dispatch(request, public_page_editor(request, organization_id), operation, index=index)


@tenant_page()
def organization_public_page_address(request, organization_id):
    """Turn the organization's own address on from its public page (#1489): ``POST``, with the settings revision."""
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.http import HttpResponseNotAllowed

    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.service_api.organizations import is_setting_locked
    from skeleton.tenancy.organization_settings import enable_site
    from skeleton.web.forms import validation_messages
    from skeleton.web.page_editor import editor_page

    _require_admin(request)
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    value = request.POST.get("revision", "")
    try:
        with transaction.atomic():
            enable_site(actor=request.user, expected_revision=int(value) if value.isdecimal() else -1)
    except ConcurrentUpdate:
        error, status = gettext("As configurações mudaram. Confira e tente de novo."), 409
    except ValidationError as exc:
        error, status = " ".join(validation_messages(exc)), 409 if is_setting_locked(exc) else 400
    else:
        messages.success(request, gettext("Endereço próprio ligado."))
        return redirect("web:organization-page-public", organization_id=organization_id)
    return editor_page(request, public_page_editor(request, organization_id), error=error, status=status)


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
        description=gettext("O que os membros veem ao abrir a organização."),
        crumbs=(_settings_crumb(organization_id),),
        blocks_help=gettext("Sem página publicada, valem Aplicativos, Minhas tarefas e Notificações."),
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
