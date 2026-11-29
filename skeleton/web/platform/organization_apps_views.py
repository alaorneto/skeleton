"""Apps of one organization: assignment (#699) and the fields the platform configures (#702, #929)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.views import form_error

from .applications_views import _app_manifest
from .guards import platform_page
from .helpers import _model
from .organizations_views import _member_limit, _organization_page

# --------------------------------------------------------------------------- apps of one organization (#699)


def _limit_text(value):
    return gettext("ilimitado") if value is None else str(value)


def _app_assignment(request, sysid, app_label, *, assign):
    from skeleton.system.applications import assign_app, unassign_app

    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid, is_active=True)
    manifest = _app_manifest(app_label)
    before = _member_limit(request, organization)
    try:
        with transaction.atomic():
            if assign:
                assign_app(manifest.app_label, user=request.user, organization_id=organization.pk)
            else:
                unassign_app(manifest.app_label, user=request.user, organization_id=organization.pk)
    except (ValidationError, ConcurrentUpdate) as exc:
        detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else gettext("A app mudou. Tente de novo.")
        return _organization_page(request, organization, apps_error=detail, status=409)
    after = _member_limit(request, organization)
    done = gettext("%(app)s atribuída.") if assign else gettext("%(app)s retirada.")
    messages.success(
        request,
        f"{done % {'app': manifest.label}} "
        + gettext("Limite de membros: %(before)s → %(after)s")
        % {"before": _limit_text(before), "after": _limit_text(after)},
    )
    return redirect("platform:organization", sysid=organization.pk)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def organization_app_assign(request, sysid, app_label):
    """Offer (when selected) and activate the app with its dependencies in one organization."""
    return _app_assignment(request, sysid, app_label, assign=True)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def organization_app_unassign(request, sysid, app_label):
    """Deactivate the app in one organization (and revoke its grant); its data is kept."""
    return _app_assignment(request, sysid, app_label, assign=False)


# --------------------------------------------------------------------------- platform fields of an app (#702)


def _platform_fields_form(manifest, fields, data=None, initial=None):
    from django import forms

    declared = {"expected_revision": forms.IntegerField(min_value=0, widget=forms.HiddenInput)}
    for field in fields:
        options = {"label": field.label or field.name, "help_text": field.help_text, "required": False}
        if field.value_type is bool:
            declared[field.name] = forms.BooleanField(**options)
        elif field.value_type is int:
            declared[field.name] = forms.IntegerField(**{**options, "required": True})
        else:
            declared[field.name] = forms.CharField(max_length=field.max_length, **options)
    return type("PlatformFieldsForm", (forms.Form,), declared)(data, initial=initial)


def _stored_configuration(request, organization, manifest):
    """Revision and configuration of the app in the organization, read in the inspection context."""
    from skeleton.access.administration import read_only_inspection
    from skeleton.system.app_registry import validate_configuration
    from skeleton.system.models import AppInstallation
    from skeleton.tenancy.context import system_context

    with (
        system_context(reason="platform:organization-inspect", organization_id=organization.pk),
        read_only_inspection("default"),
    ):
        record = AppInstallation.objects.filter(app_label=manifest.app_label).first()
        stored = record.configuration if record else {}
    try:
        values = validate_configuration(manifest, stored)
    except ValidationError:
        values = validate_configuration(manifest, {})
    return (record.revision if record else 0), values


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_app_configuration(request, sysid, app_label):
    """The fields of an app only the platform writes (``managed_by: "platform"``), per organization."""
    from skeleton.system.administration import application_identity
    from skeleton.system.applications import configure_application_by_platform, platform_fields

    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid)
    manifest = _app_manifest(app_label)
    fields = platform_fields(manifest)
    if not fields:
        raise Http404
    revision, values = _stored_configuration(request, organization, manifest)
    initial = {**{field.name: values[field.name] for field in fields}, "expected_revision": revision}
    form = _platform_fields_form(manifest, fields, request.POST if request.method == "POST" else None, initial)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            expected = data.pop("expected_revision")
            data = {
                field.name: data[field.name] if data[field.name] is not None else values[field.name] for field in fields
            }
            try:
                with transaction.atomic():
                    configure_application_by_platform(
                        manifest.app_label,
                        user=request.user,
                        organization_id=organization.pk,
                        values=data,
                        revision=expected,
                    )
            except (ValidationError, ConcurrentUpdate) as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("Campos da plataforma salvos."))
                return redirect("platform:organization-app-configuration", sysid=organization.pk, app_label=app_label)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/organization_app_configuration.html",
        {
            "platform_section": "organizations",
            "subject": organization,
            "application": application_identity(manifest),
            "form": form,
        },
        status=status,
    )
