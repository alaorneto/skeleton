"""HTML administration of the organization's apps (/o/<org>/apps/), over the service API (#338)."""

from dataclasses import asdict

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.capabilities import APPS_MANAGE
from skeleton.service_api import errors as service_errors
from skeleton.service_api.applications import ApplicationAdministrationService
from skeleton.service_api.suites import SuiteAdministrationService
from skeleton.system.administration import (
    application_identity,
    require_apps_manager,
    resolve_application_screen,
    screen_sections,
    tenant_screen_url,
)
from skeleton.system.app_registry import get_app, is_library
from skeleton.web.views import tenant_page


def _template_state(state):
    """The page context keeps the shape of the former state dict: keys, configuration by name."""
    return {**asdict(state), "configuration": {item.name: item.value for item in state.configuration}}


def _apps_capability(request, kwargs):
    require_apps_manager(request.user)
    return APPS_MANAGE


def _dependency_states(service, actor, manifest):
    """(label, enabled) of each dependency; one the organization cannot see reads as disabled."""
    visible = {state.app_label: state for state in service.applications(actor=actor)}
    result = []
    for label in manifest.dependencies:
        if is_library(label):
            continue  # A library follows this app (#792): nothing for the organization to switch on.
        state = visible.get(label)
        result.append((state.label, state.enabled) if state else (get_app(label).label, False))
    return result


@tenant_page(capability=_apps_capability)
@require_safe
def application_list(request, organization_id):
    states = ApplicationAdministrationService().applications(actor=request.user)
    suites = SuiteAdministrationService().suites(actor=request.user)
    return render(
        request,
        "skeleton/web/applications.html",
        {
            "organization_id": organization_id,
            "parameter_panel": True,
            # The suites first (#1150): each one with its members, switched as one unit.
            "suites": [_template_suite(suite) for suite in suites],
            # Available standalone apps and enabled ones the platform withdrew.
            "applications": [_template_state(state) for state in states if not state.suite_id],
        },
    )


def _template_suite(suite):
    from skeleton.system.app_registry import get_suite

    manifest = get_suite(suite.suite_id)
    return {
        "icon_svg": manifest.icon or "",
        "configurable": bool(manifest.configuration_fields),
        **{key: value for key, value in asdict(suite).items() if key != "members"},
        "members": [
            {**_template_state(member), "optional": member.app_label in suite.optional} for member in suite.members
        ],
        "locked": any(
            "enabled" in member.locked_fields for member in suite.members if member.app_label not in suite.optional
        ),
    }


def _refusal_messages(request, exc, label):
    if isinstance(exc, service_errors.Conflict):
        if exc.code == "setting_locked":
            messages.error(request, gettext("A ativação de %(label)s é definida pela plataforma.") % {"label": label})
        elif exc.code == "stale_revision":
            messages.error(
                request, gettext("%(label)s mudou em outra aba. Confira e tente de novo.") % {"label": label}
            )
        else:
            raise exc
        return
    found = [message for messages_ in exc.errors.values() for message in messages_]
    for message in found or [gettext("Verifique as dependências ativas.")]:
        messages.error(request, message)


def _posted_switch(request):
    """(enabled, revision) of a switch form, or None for a stale or forged page."""
    revision, enabled = request.POST.get("revision", ""), request.POST.get("enabled", "")
    if not revision.isdigit() or enabled not in ("0", "1"):
        return None
    return enabled == "1", int(revision)


@tenant_page(capability=_apps_capability)
@require_http_methods(["POST"])
def suite_switch(request, organization_id, suite_id):
    """Switch a whole suite on or off (#1150): every required member, with CAS on the suite revision."""
    service = SuiteAdministrationService()
    suite = service.suite(actor=request.user, suite_id=suite_id)  # NotFound: 404.
    posted = _posted_switch(request)
    if posted is None:
        messages.error(request, gettext("A página estava desatualizada. Tente de novo."))
        return redirect("application-list", organization_id=organization_id)
    enabled, revision = posted
    try:
        service.configure(actor=request.user, suite_id=suite_id, enabled=enabled, expected_revision=revision)
    except (service_errors.Conflict, service_errors.InvalidInput) as exc:
        _refusal_messages(request, exc, suite.name)
    else:
        messages.success(
            request,
            (
                gettext("Suíte %(label)s ativada.")
                if enabled
                else gettext("Suíte %(label)s desativada. Os registros foram preservados.")
            )
            % {"label": suite.name},
        )
    return redirect("application-list", organization_id=organization_id)


@tenant_page(capability=_apps_capability)
@require_http_methods(["POST"])
def suite_member_switch(request, organization_id, suite_id, app_label):
    """Switch one optional member of an active suite on or off (#1150), keeping its configuration."""
    service = ApplicationAdministrationService()
    suite = SuiteAdministrationService().suite(actor=request.user, suite_id=suite_id)  # NotFound: 404.
    if app_label not in suite.optional:
        raise Http404
    state = service.application(actor=request.user, app_label=app_label)
    posted = _posted_switch(request)
    if posted is None:
        messages.error(request, gettext("A página estava desatualizada. Tente de novo."))
        return redirect("application-list", organization_id=organization_id)
    enabled, revision = posted
    try:
        service.configure(
            actor=request.user,
            app_label=app_label,
            enabled=enabled,
            configuration=tuple((item.name, item.value) for item in state.configuration),
            expected_revision=revision,
        )
    except (service_errors.Conflict, service_errors.InvalidInput) as exc:
        _refusal_messages(request, exc, state.label)
    else:
        messages.success(request, _activation_message(state.label, was_enabled=state.enabled, enabled=enabled))
    return redirect("application-list", organization_id=organization_id)


@tenant_page(capability=_apps_capability)
@require_safe
def application_admin(request, organization_id, app_label):
    state = ApplicationAdministrationService().application(actor=request.user, app_label=app_label)
    manifest = get_app(app_label)
    return render(
        request,
        "skeleton/web/application_admin.html",
        {
            "organization_id": organization_id,
            "application": application_identity(manifest),
            "parameter_panel": True,
            "state": _template_state(state),
            "sections": screen_sections(manifest, user=request.user, scope="organization"),
        },
    )


@tenant_page()
@require_safe
def application_admin_screen(request, organization_id, app_label, screen_id):
    """Redirect to the screen's canonical route inside the settings area (#1103)."""
    try:
        manifest, screen = resolve_application_screen(app_label, screen_id, user=request.user, scope="organization")
    except PermissionDenied:
        # Parameter panel routes stay invisible (404) to actors without the screen gate (#24).
        raise Http404 from None
    if screen.kind == "configuration" or screen.organization_admin_only:
        ApplicationAdministrationService().application(actor=request.user, app_label=app_label)  # 404 if hidden.
    return redirect(tenant_screen_url(manifest, screen, organization_id))


def _activation_message(label, *, was_enabled, enabled):
    """What the save did, in the app's own name (#1077)."""
    if enabled and not was_enabled:
        return gettext("%(label)s ativado.") % {"label": label}
    if was_enabled and not enabled:
        return gettext("%(label)s desativado. Os registros foram preservados.") % {"label": label}
    return gettext("Configuração de %(label)s salva.") % {"label": label}


@tenant_page(capability=_apps_capability)
@require_http_methods(["POST"])
def application_activate(request, organization_id, app_label):
    """Activate an available app in one step from the apps panel (#1077), keeping its configuration.

    The same service, CAS and refusals as the configuration form: a locked activation, a disabled
    dependency or a stale revision come back as a message on the list, never as a 500.
    """
    service = ApplicationAdministrationService()
    state = service.application(actor=request.user, app_label=app_label)  # NotFound: 404.
    revision = request.POST.get("revision", "")
    if not revision.isdigit():
        messages.error(request, gettext("A página estava desatualizada. Tente de novo."))
        return redirect("application-list", organization_id=organization_id)
    try:
        service.configure(
            actor=request.user,
            app_label=app_label,
            enabled=True,
            configuration=tuple((item.name, item.value) for item in state.configuration),
            expected_revision=int(revision),
        )
    except service_errors.Conflict as exc:
        if exc.code == "setting_locked":
            messages.error(
                request, gettext("A ativação de %(label)s é definida pela plataforma.") % {"label": state.label}
            )
        elif exc.code == "stale_revision":
            messages.error(
                request, gettext("%(label)s mudou em outra aba. Confira e tente de novo.") % {"label": state.label}
            )
        else:
            raise
    except service_errors.InvalidInput as exc:
        found = [message for messages_ in exc.errors.values() for message in messages_]
        for message in found or [gettext("Verifique as dependências ativas.")]:
            messages.error(request, message)
    else:
        messages.success(request, _activation_message(state.label, was_enabled=state.enabled, enabled=True))
    return redirect("application-list", organization_id=organization_id)


def _printable_secret(value):
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise forms.ValidationError(gettext("Use só caracteres imprimíveis."))


@tenant_page(capability=_apps_capability)
@require_http_methods(["GET", "POST"])
def application_configuration(request, organization_id, app_label):
    service = ApplicationAdministrationService()
    state = service.application(actor=request.user, app_label=app_label)  # NotFound: 404, as before.
    manifest = get_app(app_label)
    fields = {
        "enabled": forms.BooleanField(required=False, label=gettext("Aplicativo ativo")),
        "revision": forms.IntegerField(min_value=0, widget=forms.HiddenInput),
    }
    for field in manifest.configuration_fields:
        options = {"label": field.label or field.name.replace("_", " ").capitalize(), "help_text": field.help_text}
        if field.value_type is str:
            fields[field.name] = forms.CharField(max_length=field.max_length, required=False, **options)
        elif field.value_type is bool:
            fields[field.name] = forms.BooleanField(required=False, **options)
        else:
            fields[field.name] = forms.IntegerField(**options)
    # Secrets (#1202): write-only, never sent back; an empty field keeps the stored value.
    from skeleton.system.app_secrets import MAX_SECRET_LENGTH, secret_states

    from .form_widgets import SecretInput

    # Only the organization's secrets: one of the instance is written on the platform (#1208).
    organization_secrets = [secret for secret in manifest.secret_fields if secret.scope == "organization"]
    stored_secrets = secret_states(app_label) if organization_secrets else {}
    for secret in organization_secrets:
        status_text = gettext("Definido.") if stored_secrets.get(secret.name) else gettext("Não definido.")
        fields[f"secret_{secret.name}"] = forms.CharField(
            required=False,
            strip=False,
            max_length=MAX_SECRET_LENGTH,
            label=secret.label,
            help_text=" ".join(
                part
                for part in (
                    secret.help_text,
                    status_text,
                    gettext("Em branco mantém o valor gravado."),
                )
                if part
            ),
            widget=SecretInput(),
            validators=[_printable_secret],
        )
    dependencies = _dependency_states(service, request.user, manifest)
    fields["enabled"].help_text = gettext("Desativar preserva os registros e a configuração. ") + (
        gettext("Dependências: ")
        + ", ".join(f"{label} ({'ativa' if enabled else 'desativada'})" for label, enabled in dependencies)
        + "."
        if dependencies
        else gettext("Sem dependências.")
    )
    from skeleton.system.suites import is_required_member

    if state.suite_id and is_required_member(app_label):
        # A required member is switched with its suite on the apps page (#1150).
        fields["enabled"].disabled = True
        fields["enabled"].help_text = gettext("Ativado e desativado com a suíte, na página de apps.")
    form_type = type("ApplicationConfigurationForm", (forms.Form,), fields)
    data = request.POST.copy() if request.method == "POST" else None
    from .organization_settings_views import lock_fields

    # The activation and fields the platform locked (#701) are read-only and keep their value.
    form = lock_fields(
        form_type(
            data,
            initial={
                "enabled": state.enabled,
                "revision": state.revision,
                **{item.name: item.value for item in state.configuration},
            },
        ),
        state.locked_fields,
        data,
    )
    status = 200
    incompatible = not state.configuration_valid  # #251
    if incompatible:
        messages.error(
            request,
            gettext(
                "A configuração gravada desta app é incompatível com a versão instalada. Ela fica fechada nesta "
                "organização até o operador aplicar a migration de dados; nada pode ser alterado por aqui."
            ),
        )
    if request.method == "POST":
        if incompatible:
            status = 400
        elif set(request.POST) - (set(form.fields) | {"csrfmiddlewaretoken"}):
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            data = dict(form.cleaned_data)
            enabled, revision = data.pop("enabled"), data.pop("revision")
            secrets_ = {
                name.removeprefix("secret_"): data.pop(name) for name in list(data) if name.startswith("secret_")
            }
            try:
                service.configure(
                    actor=request.user,
                    app_label=app_label,
                    enabled=enabled,
                    configuration=tuple(data.items()),
                    expected_revision=revision,
                )
                if any(secrets_.values()):
                    from skeleton.system.app_secrets import write_secrets

                    # Audited as a changed row with the value redacted; never logged.
                    write_secrets(app_label, user=request.user, values=secrets_)
                messages.success(request, _activation_message(state.label, was_enabled=state.enabled, enabled=enabled))
                return redirect("application-admin", organization_id=organization_id, app_label=app_label)
            except service_errors.Conflict as exc:
                if exc.code == "setting_locked":
                    form.add_error(None, gettext("Definido pela plataforma."))
                    status = 409
                elif exc.code != "stale_revision":
                    raise
                else:
                    form.add_error(None, gettext("A configuração mudou. Atualize a página."))
                    status = 409
            except service_errors.InvalidInput as exc:
                # The service's own messages: dependency, availability or value (#338).
                for messages_ in exc.errors.values():
                    for message in messages_:
                        form.add_error(None, message)
                if not exc.errors:
                    form.add_error(None, gettext("Verifique os campos e as dependências ativas."))
                status = 400
        else:
            status = 400

    def section(identifier, label, names):
        return {
            "id": identifier,
            "label": label,
            "columns": 1,
            "tab_id": None,
            "fields": [
                {
                    "bound": form[name],
                    "label": form[name].label,
                    "help_text": form[name].help_text,
                    "read_only": False,
                    "col_span": 12,
                }
                for name in names
            ],
        }

    sections = [section("application-activation", gettext("Ativação"), ["enabled"])]
    for group in sorted(manifest.administration.configuration_sections, key=lambda item: (item.order, item.id)):
        names = [field.name for field in manifest.configuration_fields if field.section_id == group.id]
        if names:
            sections.append(section(group.id, group.label, names))
    unassigned = [field.name for field in manifest.configuration_fields if field.section_id is None]
    if unassigned:
        sections.append(section("application-configuration", gettext("Configuração"), unassigned))
    if organization_secrets:
        sections.append(
            section(
                "application-secrets",
                gettext("Segredos"),
                [f"secret_{secret.name}" for secret in organization_secrets],
            )
        )
    from django.urls import reverse

    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("%(label)s — Configuração") % {"label": manifest.label},
            "form": form,
            "sections": sections,
            "organization_id": organization_id,
            "parameter_panel": True,
            "breadcrumbs": [
                {"label": "Apps", "url": reverse("application-list", kwargs={"organization_id": organization_id})},
                {
                    "label": manifest.label,
                    "url": reverse(
                        "application-admin", kwargs={"organization_id": organization_id, "app_label": app_label}
                    ),
                },
                {"label": gettext("Configuração")},
            ],
            "configuration_dependencies": manifest.dependencies,
        },
        status=status,
    )


@tenant_page(capability=_apps_capability)
@require_http_methods(["GET", "POST"])
def suite_configuration(request, organization_id, suite_id):
    """The suite's own configuration in the organization (#1141), with CAS and the platform's locks."""
    from django.urls import reverse

    from skeleton.system.app_registry import get_suite

    service = SuiteAdministrationService()
    suite = service.suite(actor=request.user, suite_id=suite_id)  # NotFound: 404.
    declared = get_suite(suite_id).configuration_fields
    if not declared:
        raise Http404
    current = service.settings(actor=request.user, suite_id=suite_id)
    fields = {"revision": forms.IntegerField(min_value=0, widget=forms.HiddenInput)}
    for field in declared:
        options = {"label": field.label or field.name.replace("_", " ").capitalize(), "help_text": field.help_text}
        if field.value_type is str:
            fields[field.name] = forms.CharField(max_length=field.max_length, required=False, **options)
        elif field.value_type is bool:
            fields[field.name] = forms.BooleanField(required=False, **options)
        else:
            fields[field.name] = forms.IntegerField(**options)
    form_type = type("SuiteConfigurationForm", (forms.Form,), fields)
    data = request.POST.copy() if request.method == "POST" else None
    from .organization_settings_views import lock_fields

    platform = tuple(field.name for field in declared if field.managed_by == "platform")
    form = lock_fields(
        form_type(data, initial={"revision": current.revision, **{item.name: item.value for item in current.values}}),
        tuple({*current.locked_fields, *platform}),
        data,
    )
    status = 200
    if request.method == "POST":
        if set(request.POST) - (set(form.fields) | {"csrfmiddlewaretoken"}):
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            values = dict(form.cleaned_data)
            revision = values.pop("revision")
            try:
                service.configure_settings(
                    actor=request.user,
                    suite_id=suite_id,
                    configuration=tuple(values.items()),
                    expected_revision=revision,
                )
            except service_errors.Conflict as exc:
                if exc.code == "setting_locked":
                    form.add_error(None, gettext("Definido pela plataforma."))
                elif exc.code == "stale_revision":
                    form.add_error(None, gettext("A configuração mudou. Atualize a página."))
                else:
                    raise
                status = 409
            except service_errors.InvalidInput as exc:
                for messages_ in exc.errors.values():
                    for message in messages_:
                        form.add_error(None, message)
                if not exc.errors:
                    form.add_error(None, gettext("Verifique os campos."))
                status = 400
            else:
                messages.success(request, gettext("Configuração da suíte %(label)s salva.") % {"label": suite.name})
                return redirect("application-suite-configuration", organization_id=organization_id, suite_id=suite_id)
        else:
            status = 400
    section = {
        "id": "suite-configuration",
        "label": gettext("Configuração comum às apps da suíte"),
        "columns": 1,
        "tab_id": None,
        "fields": [
            {
                "bound": form[field.name],
                "label": form[field.name].label,
                "help_text": form[field.name].help_text,
                "read_only": False,
                "col_span": 12,
            }
            for field in declared
        ],
    }
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("%(label)s — Configurações da suíte") % {"label": suite.name},
            "form": form,
            "sections": [section],
            "organization_id": organization_id,
            "parameter_panel": True,
            "breadcrumbs": [
                {"label": "Apps", "url": reverse("application-list", kwargs={"organization_id": organization_id})},
                {"label": suite.name},
                {"label": gettext("Configurações da suíte")},
            ],
        },
        status=status,
    )
