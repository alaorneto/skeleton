"""Verified domains of organizations (#28, #929)."""

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step

from .guards import platform_page

# --------------------------------------------------------------------------- verified domains (#28)


def _domains_page(request, *, status=200, error=None):
    from skeleton.tenancy.domains import claims
    from skeleton.tenancy.site_domains import site_claims

    return render(
        request,
        "skeleton/web/platform/domains.html",
        {"platform_section": "domains", "rows": list(claims()), "site_rows": list(site_claims()), "error": error},
        status=status,
    )


@platform_page
@require_safe
def domains(request):
    return _domains_page(request)


def _describe_domain_revoke(request, sysid, *, site=False):
    """Revoking a domain claim cannot be undone here: only the organization can prove it again."""
    if site:
        from skeleton.tenancy.site_domains import site_claims as listing
    else:
        from skeleton.tenancy.domains import claims as listing
    claim = get_object_or_404(listing(), pk=sysid)
    return Confirmation(
        title=gettext("Revogar domínio próprio") if site else gettext("Revogar posse do domínio"),
        subject=f"{claim.domain} · {claim.claiming_organization.name}",
        message=gettext(
            "O endereço da organização deixa de responder neste domínio. Para voltar, ela precisa comprovar o "
            "domínio de novo pelo DNS."
        )
        if site
        else gettext(
            "A organização deixa de admitir pessoas por este domínio de e-mail. Para voltar, ela precisa "
            "verificar o domínio de novo pelo DNS."
        ),
        submit_label=gettext("Revogar domínio"),
        cancel_url=reverse("platform:domains"),
        eyebrow=gettext("Domínios"),
        hidden={"revision": claim.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "domains"},
    )


def _describe_site_domain_revoke(request, sysid):
    return _describe_domain_revoke(request, sysid, site=True)


@platform_page
@confirmation_step(_describe_domain_revoke)
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def domain_revoke(request, sysid):
    """Settle a disputed domain: drop the global claim; the organization's own row is untouched."""
    from skeleton.tenancy.domains import DomainUnavailable, revoke_claim

    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    try:
        with transaction.atomic():
            claim = revoke_claim(actor=request.user, claim_id=sysid, expected_revision=revision)
    except DomainUnavailable:
        raise Http404 from None
    except ConcurrentUpdate:
        return _domains_page(request, status=409, error="A posse mudou. Atualize a página.")
    messages.success(request, f"Posse de {claim.domain} revogada.")
    return redirect("platform:domains")


@platform_page
@confirmation_step(_describe_site_domain_revoke)
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def site_domain_revoke(request, sysid):
    """Drop the claim of a custom domain (#488): the organization's address stops answering on it."""
    from skeleton.tenancy.site_domains import DomainUnavailable, revoke_site_claim

    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    try:
        with transaction.atomic():
            claim = revoke_site_claim(actor=request.user, claim_id=sysid, expected_revision=revision)
    except DomainUnavailable:
        raise Http404 from None
    except ConcurrentUpdate:
        return _domains_page(request, status=409, error=gettext("A posse mudou. Atualize a página."))
    messages.success(request, gettext("Posse de %(domain)s revogada.") % {"domain": claim.domain})
    return redirect("platform:domains")
