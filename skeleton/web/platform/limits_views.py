"""Limits of one organization (#697, #929)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.views import form_error

from .guards import platform_page
from .helpers import _model

# --------------------------------------------------------------------------- organization limits (#697)


def _limit_source_label(source):
    """``billing``, ``platform`` or ``app:<label>`` as the page names it."""
    from skeleton.system.app_registry import get_app

    if source.startswith("app:"):
        label = source.removeprefix("app:")
        try:
            return gettext("App %(name)s") % {"name": get_app(label).label}
        except KeyError:
            return gettext("App %(name)s") % {"name": label}
    return {
        "billing": gettext("Cobrança"),
        "packages": gettext("Pacotes"),
        "platform": gettext("Bônus da plataforma"),
    }.get(source, source)


def _limit_source_amount(contribution):
    """``+N``, or the unlimited contribution of billing (members above the allowance are billed, #1037)."""
    if contribution.unlimited:
        return gettext("sem limite: usuários adicionais cobrados")
    return f"+{contribution.amount}"


def _limit_override_form(rows, metric):
    """The adjustment form, filled with the adjustment of ``metric`` when the row has one."""
    from django.utils import timezone

    from .forms import LimitOverrideForm

    override = next((item["row"].override for item in rows if item["row"].status.metric == metric), None)
    if override is None:
        initial = {"expected_revision": 0, "mode": "bonus", "metric": metric}
    else:
        expires_at = timezone.localtime(override.expires_at) if override.expires_at else None
        initial = {
            "metric": metric,
            "mode": override.mode,
            "value": override.value,
            "reason": override.reason,
            "expires_at": expires_at,
            "expected_revision": override.revision,
        }
    return LimitOverrideForm(initial=initial)


def _limits_page(request, organization, *, form=None, error=None, status=200):
    from skeleton.system.limits import limit_breakdown

    rows = [
        {
            "row": row,
            "sources": [
                (_limit_source_label(item.source), _limit_source_amount(item)) for item in row.status.contributions
            ],
        }
        for row in limit_breakdown(actor=request.user, organization=organization)
    ]
    return render(
        request,
        "skeleton/web/platform/organization_limits.html",
        {
            "platform_section": "organizations",
            "subject": organization,
            "rows": rows,
            "form": form or _limit_override_form(rows, request.GET.get("metric")),
            "error": error,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_limits(request, sysid):
    """Where each limit of the organization comes from, and the platform's adjustment of it.

    POST with ``action=remove`` removes one adjustment; any other POST sets one. Both with CAS
    on the adjustment's revision (0 creates or restores a removed one).
    """
    from skeleton.system.limits import remove_limit_override, set_limit_override

    from .forms import LimitOverrideForm, LimitOverrideRemoveForm

    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid)
    if request.method != "POST":
        return _limits_page(request, organization)
    if request.POST.get("action") == "remove":
        remove = LimitOverrideRemoveForm(request.POST)
        if not remove.is_valid():
            return _limits_page(request, organization, error=gettext("Pedido de remoção inválido."), status=400)
        try:
            with transaction.atomic():
                remove_limit_override(
                    actor=request.user,
                    organization=organization,
                    metric=remove.cleaned_data["metric"],
                    expected_revision=remove.cleaned_data["expected_revision"],
                )
        except ConcurrentUpdate:
            detail = gettext("O ajuste mudou desde que a página foi aberta. Revise antes de remover.")
            return _limits_page(request, organization, error=detail, status=409)
        messages.success(request, gettext("Ajuste removido: o limite volta ao cálculo."))
        return redirect("platform:organization-limits", sysid=organization.pk)
    form = LimitOverrideForm(request.POST)
    if not form.is_valid():
        return _limits_page(request, organization, form=form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            set_limit_override(
                actor=request.user,
                organization=organization,
                metric=data["metric"],
                mode=data["mode"],
                value=data["value"],
                reason=data["reason"],
                expires_at=data["expires_at"],
                expected_revision=data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _limits_page(request, organization, form=form, status=status)
    messages.success(request, gettext("Ajuste de limite salvo."))
    return redirect("platform:organization-limits", sysid=organization.pk)
