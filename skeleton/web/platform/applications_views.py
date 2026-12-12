"""Applications of the instance: list, detail, availability, grants, limits, documentation and screens (#929)."""

from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.views import form_error

from .forms import (
    AppAvailabilityForm,
    AppGrantForm,
    AppLimitsForm,
    AppRevokeForm,
)
from .guards import platform_page

# --------------------------------------------------------------------------- applications


def _manifest(app_label):
    from skeleton.system.administration import application_manifest

    return application_manifest(app_label)


def _app_manifest(app_label):
    """An app with a gate of its own; a first-party library has no availability page (#792)."""
    manifest = _manifest(app_label)
    if manifest.library:
        raise Http404
    return manifest


@platform_page
@require_safe
def app_list(request):
    from skeleton.system.administration import application_identity
    from skeleton.system.app_registry import all_apps, all_suites, dependent_app_labels, suite_of
    from skeleton.system.suites import suite_members

    def card(manifest):
        # One card for apps and libraries (#807): kind, version, origin and dependencies; a
        # first-party library (#792) also lists the apps that use it.
        suite = suite_of(manifest.app_label)
        return {
            **application_identity(manifest),
            "library": manifest.library,
            "requires": _app_labels(manifest.dependencies),
            "used_by": _app_labels(dependent_app_labels(manifest.app_label)) if manifest.library else [],
            "suite": suite.name if suite is not None else "",  # Its availability is the suite's (#1150).
        }

    manifests = sorted(all_apps(), key=lambda manifest: manifest.label)
    applications = [card(manifest) for manifest in manifests if not manifest.library]
    libraries = [card(manifest) for manifest in manifests if manifest.library]
    suites = [
        {
            "suite_id": suite.suite_id,
            "name": suite.name,
            "description": suite.description,
            "version": suite.version,
            "members": _app_labels(suite_members(suite.suite_id, complete=False).labels),
        }
        for suite in all_suites()
    ]
    return render(
        request,
        "skeleton/web/platform/apps.html",
        {"platform_section": "apps", "applications": applications, "libraries": libraries, "suites": suites},
    )


@platform_page
@require_safe
def app_detail(request, app_label):
    from skeleton.appearance.app_themes import themes_of_app
    from skeleton.system.administration import application_identity, screen_sections
    from skeleton.system.app_registry import dependent_app_labels
    from skeleton.system.availability import availability_summary

    manifest = _manifest(app_label)
    return render(
        request,
        "skeleton/web/platform/app.html",
        {
            "platform_section": "apps",
            "instance_themes": themes_of_app(manifest),
            "application": application_identity(manifest),
            # A library has no availability: it follows the apps that use it (#792).
            "availability": None if manifest.library else availability_summary(manifest.app_label, user=request.user),
            "library": manifest.library,
            "used_by": _app_labels(dependent_app_labels(manifest.app_label)) if manifest.library else [],
            "has_documentation": bool(manifest.documentation_root),
            "instance_secrets": _instance_secret_rows(manifest),
            "sections": screen_sections(manifest, user=request.user, scope="platform"),
            "tenant_screens": sorted(
                (screen for screen in manifest.administration.screens if screen.scope == "organization"),
                key=lambda item: (item.order, item.id),
            ),
            **_access_profiles(manifest),
        },
    )


def _instance_secret_rows(manifest):
    """The app's secrets of the instance (#1208), with whether each is set; never a value."""
    from skeleton.system.app_secrets import INSTANCE, instance_secret_states

    declared = [secret for secret in manifest.secret_fields if secret.scope == INSTANCE]
    if not declared:
        return []
    states = instance_secret_states(manifest.app_label)
    return [{"name": secret.name, "label": secret.label, "set": states.get(secret.name, False)} for secret in declared]


def _access_profiles(manifest):
    """The access profiles the app offers and those it adds permissions to (#1059): manifest data only."""
    from skeleton.access.profiles import declared_profiles

    declared = declared_profiles()

    def permissions(entries):
        return [{"table_key": entry.table_key, "actions": ", ".join(entry.actions)} for entry in entries]

    return {
        "access_profiles": [
            {
                "id": profile.id,
                "label": profile.label,
                "description": profile.description,
                "permissions": permissions(profile.table_permissions),
            }
            for profile in manifest.access_profiles
        ],
        "profile_contributions": [
            {
                "profile": contribution.profile,
                # A profile nobody installed offers: the contribution stays inert until it is.
                "label": declared[contribution.profile].label if contribution.profile in declared else "",
                "permissions": permissions(contribution.table_permissions),
            }
            for contribution in manifest.access_profile_contributions
        ],
    }


def _app_labels(labels):
    from skeleton.system.app_registry import all_apps

    names = {manifest.app_label: manifest.label for manifest in all_apps()}
    return [{"app_label": label, "label": names.get(label, label)} for label in labels]


def _availability_page(
    request, manifest, *, mode_form=None, grant_form=None, revoke_error=None, limits_form=None, status=200
):
    """Availability of one app (#23): global rows only; no organization's activation is read here."""
    from skeleton.system.administration import application_identity
    from skeleton.system.app_registry import suite_of
    from skeleton.system.availability import availability_summary
    from skeleton.system.limits import MEMBERS, base_for

    summary = availability_summary(manifest.app_label, user=request.user)
    suite = suite_of(manifest.app_label)
    return render(
        request,
        "skeleton/web/platform/app_availability.html",
        {
            "platform_section": "apps",
            "application": application_identity(manifest),
            # A member's mode and grants are the suite's (#1150): the page points there.
            "suite": {"suite_id": suite.suite_id, "name": suite.name} if suite is not None else None,
            "availability": summary,
            "requires": _app_labels(summary.requires),
            "required_by": _app_labels(summary.required_by),
            "mode_form": mode_form
            or AppAvailabilityForm(initial={"mode": summary.mode or "selected", "expected_revision": summary.revision}),
            "grant_form": grant_form or AppGrantForm(granted_ids=summary.granted_ids),
            "revoke_error": revoke_error,
            "limits_form": limits_form or AppLimitsForm.for_limits(summary.limits, revision=summary.revision),
            # Without an instance default, what the app adds becomes the whole member limit (#696).
            "limits_without_base": bool(summary.limits.get(MEMBERS)) and base_for(MEMBERS) is None,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def app_availability(request, app_label):
    """Show the gate; POST changes the mode with CAS on the availability row."""
    from skeleton.system.availability import set_app_availability

    manifest = _app_manifest(app_label)
    if request.method != "POST":
        return _availability_page(request, manifest)
    form = AppAvailabilityForm(request.POST)
    if not form.is_valid():
        return _availability_page(request, manifest, mode_form=form, status=400)
    try:
        with transaction.atomic():
            set_app_availability(
                manifest.app_label,
                user=request.user,
                mode=form.cleaned_data["mode"],
                revision=form.cleaned_data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _availability_page(request, manifest, mode_form=form, status=status)
    messages.success(request, "Disponibilidade atualizada.")
    return redirect("platform:app-availability", app_label=manifest.app_label)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def app_grant(request, app_label):
    """Admit one organization to the app; it still decides activation itself."""
    from skeleton.system.availability import availability_summary, grant_app

    manifest = _app_manifest(app_label)
    granted = availability_summary(manifest.app_label, user=request.user).granted_ids
    form = AppGrantForm(request.POST, granted_ids=granted)
    if not form.is_valid():
        return _availability_page(request, manifest, grant_form=form, status=400)
    organization = form.cleaned_data["organization"]
    try:
        with transaction.atomic():
            grant_app(manifest.app_label, user=request.user, organization_id=organization.pk)
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _availability_page(request, manifest, grant_form=form, status=status)
    messages.success(request, f"{organization.name} pode usar {manifest.label}.")
    return redirect("platform:app-availability", app_label=manifest.app_label)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def app_revoke(request, app_label):
    """Close the gate for one organization; its activation and configuration are kept (#21)."""
    from skeleton.system.availability import revoke_app

    manifest = _app_manifest(app_label)
    form = AppRevokeForm(request.POST)
    if not form.is_valid():
        return _availability_page(request, manifest, revoke_error="Pedido de revogação inválido.", status=400)
    try:
        with transaction.atomic():
            revoke_app(
                manifest.app_label,
                user=request.user,
                organization_id=form.cleaned_data["organization"],
                expected_revision=form.cleaned_data["expected_revision"],
            )
    except ConcurrentUpdate:
        detail = "A concessão mudou desde que a página foi aberta. Revise antes de revogar."
        return _availability_page(request, manifest, revoke_error=detail, status=409)
    except ValidationError as exc:
        return _availability_page(request, manifest, revoke_error=" ".join(exc.messages), status=400)
    messages.success(request, "Concessão revogada. A escolha de ativação da organização foi preservada.")
    return redirect("platform:app-availability", app_label=manifest.app_label)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def app_limits(request, app_label):
    """What the app adds to each organization limit where it is effective (#696), with CAS."""
    from skeleton.system.availability import set_app_limits

    manifest = _app_manifest(app_label)
    form = AppLimitsForm(request.POST)
    if not form.is_valid():
        return _availability_page(request, manifest, limits_form=form, status=400)
    try:
        with transaction.atomic():
            set_app_limits(
                manifest.app_label,
                user=request.user,
                limits=form.limits(),
                revision=form.cleaned_data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _availability_page(request, manifest, limits_form=form, status=status)
    messages.success(request, gettext("Acréscimos de limite atualizados."))
    return redirect("platform:app-availability", app_label=manifest.app_label)


def _instance_secret_form(manifest, data=None):
    """Write-only fields of the app's secrets of the instance (#1208); the value never comes back."""
    from django import forms

    from skeleton.system.app_secrets import INSTANCE, MAX_SECRET_LENGTH, instance_secret_states
    from skeleton.web.form_widgets import SecretInput

    states = instance_secret_states(manifest.app_label)
    fields = {}
    for secret in manifest.secret_fields:
        if secret.scope != INSTANCE:
            continue
        status_text = gettext("Definido.") if states.get(secret.name) else gettext("Não definido.")
        fields[secret.name] = forms.CharField(
            required=False,
            strip=False,
            max_length=MAX_SECRET_LENGTH,
            label=secret.label,
            help_text=" ".join(
                part for part in (secret.help_text, status_text, gettext("Em branco mantém o valor gravado.")) if part
            ),
            widget=SecretInput(),
            validators=[_printable_secret],
        )
    if not fields:
        raise Http404
    return type("InstanceSecretForm", (forms.Form,), fields)(data), states


def _printable_secret(value):
    from django import forms

    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise forms.ValidationError(gettext("Use só caracteres imprimíveis."))


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def app_secrets(request, app_label):
    """The app's secrets of the instance (#1208): written by the platform operator, never shown again.

    One value for every organization, such as a provider's signing secret. The form never sends a
    value back; an empty field keeps the stored one. The audit records only that the row changed.
    """
    from skeleton.system.administration import application_identity
    from skeleton.system.app_secrets import write_instance_secrets

    manifest = _manifest(app_label)
    data = request.POST if request.method == "POST" else None
    form, states = _instance_secret_form(manifest, data)
    status = 200
    if data is not None:
        if set(data) - (set(form.fields) | {"csrfmiddlewaretoken"}):
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            try:
                with transaction.atomic():
                    changed = write_instance_secrets(manifest.app_label, user=request.user, values=form.cleaned_data)
            except ValidationError as exc:
                status = form_error(form, exc)
            else:
                if changed:
                    messages.success(request, gettext("Segredos da instância gravados."))
                else:
                    messages.info(request, gettext("Nenhum segredo informado; nada mudou."))
                return redirect("platform:app-secrets", app_label=manifest.app_label)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/app_secrets.html",
        {"platform_section": "apps", "application": application_identity(manifest), "form": form},
        status=status,
    )


@platform_page
@require_safe
def app_documentation(request, app_label):
    from skeleton.system.administration import application_identity

    manifest = _manifest(app_label)
    if not manifest.documentation_root:
        raise Http404
    root = Path(manifest.documentation_root).resolve()
    documents = []
    for filename in ("spec.md", "adr.md", "service-api.md"):
        source = root / filename
        if filename == "service-api.md" and not source.is_file():
            continue  # Historical apps predate it; check E012 reports it for apps that declare a service API.
        if not source.resolve().is_relative_to(root) or not source.is_file():
            raise Http404
        documents.append({"name": filename, "text": source.read_text(encoding="utf-8")})
    return render(
        request,
        "skeleton/web/platform/app_documentation.html",
        {"platform_section": "apps", "application": application_identity(manifest), "documents": documents},
    )


@platform_page
def app_screen(request, app_label, screen_id):
    from skeleton.system.administration import resolve_application_screen
    from skeleton.system.presentation import get_admin_handler

    manifest, screen = resolve_application_screen(app_label, screen_id, user=request.user, scope="platform")
    if screen.kind != "custom":
        raise Http404
    try:
        handler = get_admin_handler(manifest.app_label, screen.handler_id)
    except KeyError:
        raise Http404 from None
    if screen.sensitive:
        # A sensitive screen needs a recent authentication on every method, GET included (#311).
        return recent_authentication_required(handler)(request)
    return handler(request)
