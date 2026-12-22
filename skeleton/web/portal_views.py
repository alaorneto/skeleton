"""The core pages of the portal of external people (#533): the person's organizations and an organization's apps."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, Resolver404, resolve, reverse
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from skeleton.tenancy.aggregate import aggregate_route, for_each_external_organization, user_context
from skeleton.web.views import portal_page


@aggregate_route
@never_cache
@login_required
@require_safe
def portal(request):
    """The organizations where the person has an active external access and the portal is on."""
    found = for_each_external_organization(request.user, lambda organization_id: True, request_id=request.request_id)
    organizations = [{"organization_id": item.organization_id, "name": item.organization_name} for item in found]
    if len(organizations) == 1:  # Nothing to choose: straight to the only portal (#1490).
        return redirect("web:portal-organization", organization_id=organizations[0]["organization_id"])
    return render(request, "skeleton/portal/home.html", {"organizations": organizations})


@aggregate_route
@never_cache
@login_required
@require_safe
def portal_cards(request):
    """The portals of "Minhas organizações" (#1484): a region read apart, one external context per organization."""
    from skeleton.web.fragments import render_fragment

    def apps(organization_id):
        return [str(item["name"]) for item in _portal_apps(organization_id)]

    found = for_each_external_organization(request.user, apps, request_id=request.request_id)
    portals = [
        {"organization_id": item.organization_id, "name": item.organization_name, "apps": item.value} for item in found
    ]
    with user_context(request, source="web:portal-cards"):
        return render_fragment(
            request,
            "skeleton/web/home-portals.html",
            {"portals": portals},
            title=gettext("Portais"),
            back_url=reverse("web:home"),
        )


def _portal_apps(organization_id):
    from django.core.exceptions import PermissionDenied

    from skeleton.system.app_registry import all_apps
    from skeleton.system.applications import require_application_enabled
    from skeleton.tenancy.external import portal_card

    from .app_routing import portal_namespace

    apps = []
    for manifest in all_apps():
        if not manifest.portal_urls:
            continue
        try:
            require_application_enabled(manifest.app_label)
        except PermissionDenied:
            continue
        try:
            url = reverse(f"{portal_namespace(manifest.app_label)}:home", kwargs={"organization_id": organization_id})
        except NoReverseMatch:
            url = f"/portal/{organization_id}/apps/{manifest.app_label}/"
            try:
                resolve(url)
            except Resolver404:
                continue  # No page to open (#1490): the app only answers links it sends.
        description, icon = portal_card(manifest.app_label)
        # The app's visible name (#1460), with what it does for the person when the app says it.
        apps.append({"name": manifest.label, "url": url, "description": description, "icon": icon})
    return apps


@portal_page
@require_safe
def portal_organization(request, organization_id):
    """The apps with a portal that are active in the organization."""
    return render(request, "skeleton/portal/organization.html", {"apps": _portal_apps(organization_id)})
