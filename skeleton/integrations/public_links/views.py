"""``/l/<organization>/<token>/``: the page of an app's public link (#1204), without an account.

Every refusal (unknown, expired, used, revoked, another organization, app disabled, malformed
token) is the same neutral page with status 404; too many attempts is the same page with 429. The
handler of the app returns an ``HttpResponse`` or a ``PublicLinkPage`` the core renders (the page
keeps the CSRF token of the visitor's browser).
"""

from __future__ import annotations

from uuid import UUID

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

INVALID_TEMPLATE = "skeleton/integrations/public_links/invalid.html"


# The token never leaves in a Referer header to another site. Not "no-referrer": with it the browser
# sends "Origin: null" on the page's own form, and the CSRF check refuses the POST.
REFERRER_POLICY = "same-origin"


def _refused(request, status):
    response = render(request, INVALID_TEMPLATE, status=status)
    response["Referrer-Policy"] = REFERRER_POLICY
    return response


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def public_link(request, organization_id: UUID, token: str):
    from skeleton.common.client_ip import client_ip
    from skeleton.service_api.public_links import PublicLinkPage
    from skeleton.tenancy.context import system_context

    from . import services

    try:
        services.throttle(organization_id, token, client_ip(request))
    except services.TooManyAttempts:
        return _refused(request, 429)
    form = (
        {name: request.POST.get(name, "")[:4000] for name in list(request.POST)[:50]}
        if request.method == "POST"
        else {}
    )
    form.pop("csrfmiddlewaretoken", None)
    # The first value of each query parameter (#1404); the service keeps only those the scope declares.
    query = {name: request.GET.getlist(name)[0] for name in list(request.GET)[:50]} if request.method != "POST" else {}
    try:
        with system_context(reason=services.REASON, organization_id=organization_id):
            method = "GET" if request.method == "HEAD" else request.method
            answer = services.visit(organization_id=organization_id, token=token, method=method, form=form, query=query)
            if isinstance(answer, PublicLinkPage):
                answer = render(request, answer.template, dict(answer.context), status=answer.status)
    except services.InvalidPublicLink:
        return _refused(request, 404)
    except services.TooManyAttempts:
        return _refused(request, 429)
    if not isinstance(answer, HttpResponse):
        raise TypeError("A public link handler returns an HttpResponse or a PublicLinkPage.")
    answer["Referrer-Policy"] = REFERRER_POLICY
    return answer
