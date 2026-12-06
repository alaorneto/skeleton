"""Availability of a suite as one unit (#1150): mode and grants of every member at once."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.views import form_error

from .applications_views import _app_labels
from .forms import AppAvailabilityForm, AppGrantForm, AppRevokeForm
from .guards import platform_page


def _suite(suite_id):
    from skeleton.system.app_registry import get_suite

    try:
        return get_suite(suite_id)
    except KeyError:
        raise Http404 from None


def _page(request, suite, *, mode_form=None, revoke_error=None, status=200):
    from skeleton.system.suites import suite_availability_summary

    summary = suite_availability_summary(suite.suite_id, user=request.user)
    return render(
        request,
        "skeleton/web/platform/suite_availability.html",
        {
            "platform_section": "apps",
            "suite": {"suite_id": suite.suite_id, "name": suite.name, "version": suite.version},
            "availability": summary,
            "members": _app_labels(summary.members),
            "requires": _app_labels(summary.requires),
            "required_by": _app_labels(summary.required_by),
            "mode_form": mode_form
            or AppAvailabilityForm(initial={"mode": summary.mode or "selected", "expected_revision": summary.revision}),
            "revoke_error": revoke_error,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def suite_availability(request, suite_id):
    """Show the suite's gate; POST changes the mode of every member with CAS."""
    from skeleton.system.suites import set_suite_availability

    suite = _suite(suite_id)
    if request.method != "POST":
        return _page(request, suite)
    form = AppAvailabilityForm(request.POST)
    if not form.is_valid():
        return _page(request, suite, mode_form=form, status=400)
    try:
        with transaction.atomic():
            set_suite_availability(
                suite.suite_id,
                user=request.user,
                mode=form.cleaned_data["mode"],
                revision=form.cleaned_data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _page(request, suite, mode_form=form, status=status)
    messages.success(request, gettext("Disponibilidade da suíte atualizada."))
    return redirect("platform:suite-availability", suite_id=suite.suite_id)


def _grant_page(request, suite, form, *, status=200):
    return render(
        request,
        "skeleton/web/platform/suite_grant.html",
        {"platform_section": "apps", "suite": {"suite_id": suite.suite_id, "name": suite.name}, "grant_form": form},
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def suite_grant(request, suite_id):
    """Admit one organization to the whole suite (its own page, #1104); it still decides activation."""
    from skeleton.system.suites import grant_suite, suite_availability_summary

    suite = _suite(suite_id)
    granted = suite_availability_summary(suite.suite_id, user=request.user).granted_ids
    if request.method != "POST":
        return _grant_page(request, suite, AppGrantForm(granted_ids=granted))
    form = AppGrantForm(request.POST, granted_ids=granted)
    if not form.is_valid():
        return _grant_page(request, suite, form, status=400)
    organization = form.cleaned_data["organization"]
    try:
        with transaction.atomic():
            grant_suite(suite.suite_id, user=request.user, organization_id=organization.pk)
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _grant_page(request, suite, form, status=status)
    messages.success(
        request,
        gettext("%(organization)s pode usar %(suite)s.") % {"organization": organization.name, "suite": suite.name},
    )
    return redirect("platform:suite-availability", suite_id=suite.suite_id)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def suite_revoke(request, suite_id):
    """Close the suite's gate for one organization; its activation and configuration are kept."""
    from skeleton.system.suites import revoke_suite

    suite = _suite(suite_id)
    form = AppRevokeForm(request.POST)
    if not form.is_valid():
        return _page(request, suite, revoke_error=gettext("Pedido de revogação inválido."), status=400)
    try:
        with transaction.atomic():
            revoke_suite(
                suite.suite_id,
                user=request.user,
                organization_id=form.cleaned_data["organization"],
                expected_revision=form.cleaned_data["expected_revision"],
            )
    except ConcurrentUpdate:
        detail = gettext("A concessão mudou desde que a página foi aberta. Revise antes de revogar.")
        return _page(request, suite, revoke_error=detail, status=409)
    except ValidationError as exc:
        return _page(request, suite, revoke_error=" ".join(exc.messages), status=400)
    messages.success(request, gettext("Concessão revogada. A escolha de ativação da organização foi preservada."))
    return redirect("platform:suite-availability", suite_id=suite.suite_id)
