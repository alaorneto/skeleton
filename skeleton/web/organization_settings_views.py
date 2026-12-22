"""``/o/<org>/settings/``: the administrator edits the organization's defaults and brand (#167, #168).

The logo route serves the image inline only to members of the organization (the tenant
middleware answers 404 to anyone else), with private caching and ``nosniff``.
"""

from __future__ import annotations

import re

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, HttpResponseNotModified
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.branding import open_logo, remove_logo, replace_logo
from skeleton.tenancy.organization_settings import (
    CALENDAR_FIELDS,
    WRITE_FIELDS,
    current_settings,
    revision_of,
    update_settings,
)

from .confirm import Confirmation, confirmation_step
from .form_widgets import ChoiceCards, SearchSelect
from .views import tenant_page

DAY_NAMES = (
    gettext_lazy("Segunda"),
    gettext_lazy("Terça"),
    gettext_lazy("Quarta"),
    gettext_lazy("Quinta"),
    gettext_lazy("Sexta"),
    gettext_lazy("Sábado"),
    gettext_lazy("Domingo"),
)
SHIFTS = 2  # Shifts offered per day; a stored calendar with more shows them all.
_PART = re.compile(r"^(business_hours|holidays)_\d+$")
EXTRA_HOLIDAYS = 3


def _slot_names(shifts):
    names = []
    for shift in range(1, shifts + 1):
        if shift == 1:
            names += [gettext("Início"), gettext("Fim")]
        else:
            names += [
                gettext("Início do %(number)sº turno") % {"number": shift},
                gettext("Fim do %(number)sº turno") % {"number": shift},
            ]
    return names


class _TimeInput(forms.TimeInput):
    input_type = "time"


def _intervals(text):
    """``{weekday: [[start, end], ...]}`` read leniently from the stored text, for the inputs only."""
    from skeleton.tenancy.business_hours import DAYS, INTERVAL

    days = {}
    for line in str(text or "").splitlines():
        parts = line.split()
        day = DAYS.get(parts[0].lower().rstrip(":")) if parts else None
        if day is not None:
            days[day] = [item.split("-") for item in parts[1:] if INTERVAL.match(item)]
    return days


def shifts_of(text):
    return max([SHIFTS, *(len(items) for items in _intervals(text).values())])


class BusinessHoursWidget(forms.MultiWidget):
    """The week as a table (#957): a start and an end per shift and day, as ``type=time``.

    The value is the text the service reads (``seg 09:00-12:00 13:00-18:00``); a POST without the
    inputs (a locked field, a script) still sends that text under the field's own name.
    """

    template_name = "skeleton/web/settings/business_hours.html"

    def __init__(self, attrs=None, *, shifts=SHIFTS):
        self.shifts = shifts
        super().__init__([_TimeInput(format="%H:%M") for _ in range(7 * 2 * shifts)], attrs)

    def __deepcopy__(self, memo):
        copy = super().__deepcopy__(memo)
        copy.shifts = self.shifts
        return copy

    def decompress(self, value):
        days = _intervals(value)
        values = []
        for day in range(7):
            shifts = days.get(day, [])
            for shift in range(self.shifts):
                values.extend(shifts[shift] if shift < len(shifts) else ["", ""])
        return values

    def value_from_datadict(self, data, files, name):
        if f"{name}_0" not in data and name in data:
            return data.get(name)  # The text itself: the service validates it whole.
        return [data.get(f"{name}_{index}", "") for index in range(len(self.widgets))]

    def value_omitted_from_data(self, data, files, name):
        return f"{name}_0" not in data and name not in data

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        subwidgets = context["widget"]["subwidgets"]
        names = _slot_names(self.shifts)
        width = len(names)
        for index, sub in enumerate(subwidgets):
            sub["label"] = names[index % width]
        context["widget"]["days"] = [
            {"label": DAY_NAMES[day], "subwidgets": subwidgets[day * width : (day + 1) * width]} for day in range(7)
        ]
        context["widget"]["slot_names"] = names
        return context


class BusinessHoursField(forms.MultiValueField):
    def __init__(self, *, shifts=SHIFTS, **kwargs):
        self.shifts = shifts
        fields = [forms.CharField(required=False) for _ in range(7 * 2 * shifts)]
        kwargs.setdefault("widget", BusinessHoursWidget(shifts=shifts))
        super().__init__(fields, require_all_fields=False, required=False, **kwargs)

    def clean(self, value):
        if isinstance(value, str):  # The text form, from a POST without the inputs.
            return value
        return super().clean(value)

    def compress(self, data_list):
        from skeleton.tenancy.business_hours import LABELS

        if not data_list:
            return ""
        width = 2 * self.shifts
        lines = []
        problems = []
        for day in range(7):
            values = [(data_list[day * width + index] or "").strip()[:5] for index in range(width)]
            shifts = []
            for start, end in zip(values[::2], values[1::2], strict=True):
                if not start and not end:
                    continue
                name = DAY_NAMES[day]
                if not start or not end:
                    problems.append(gettext("%(day)s: informe o início e o fim de cada turno.") % {"day": name})
                    break
                if end <= start:
                    problems.append(gettext("%(day)s: o fim vem depois do início.") % {"day": name})
                    break
                if shifts and start < shifts[-1][1]:
                    problems.append(gettext("%(day)s: cada turno começa depois do fim do anterior.") % {"day": name})
                    break
                shifts.append((start, end))
            if shifts:
                lines.append(" ".join([LABELS[day], *(f"{start}-{end}" for start, end in shifts)]))
        if problems:
            raise ValidationError(problems)
        return "\n".join(lines)


class HolidaysWidget(forms.Widget):
    """The holidays as a list of ``type=date`` inputs (#957), with a few empty ones to add more.

    The value stays the text of one ISO date per line; a POST without the inputs sends the text.
    """

    template_name = "skeleton/web/settings/holidays.html"
    use_fieldset = True

    def format_value(self, value):
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        return [line.strip() for line in str(value or "").split() if line.strip()]

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        dates = context["widget"]["value"] or []
        base = context["widget"]["attrs"].get("id", "id_" + name)
        context["widget"]["inputs"] = [
            {"name": f"{name}_{index}", "id": f"{base}_{index}", "value": item, "number": index + 1}
            for index, item in enumerate([*dates, *([""] * EXTRA_HOLIDAYS)])
        ]
        return context

    def id_for_label(self, id_):
        return f"{id_}_0" if id_ else id_

    def value_from_datadict(self, data, files, name):
        keys = sorted(
            (int(key.rsplit("_", 1)[1]), key)
            for key in data
            if key.startswith(f"{name}_") and key.rsplit("_", 1)[1].isdigit()
        )
        if not keys:
            return data.get(name)
        return "\n".join(value for _, key in keys if (value := str(data.get(key, "")).strip()))

    def value_omitted_from_data(self, data, files, name):
        return name not in data and not any(key.startswith(f"{name}_") for key in data)


def _timezone_choices() -> list[tuple[str, str]]:
    from skeleton.common.timezones import time_zone_choices

    return [("", gettext("Padrão da instalação")), *time_zone_choices()]


def _instance_language() -> str:
    """The language of the installation as people call it, for the option that follows it."""
    names = dict(settings.LANGUAGES)
    code = settings.LANGUAGE_CODE
    return str(gettext(names.get(code) or names.get(code.split("-")[0]) or code)).lower()


class OrganizationSettingsForm(forms.Form):
    display_name = forms.CharField(
        label=gettext_lazy("Nome de exibição"),
        max_length=200,
        required=False,
        help_text=gettext_lazy("Aparece no menu e nos e-mails. Vazio: o nome da organização."),
        widget=forms.TextInput(attrs={"autocomplete": "organization"}),
    )
    default_language = forms.ChoiceField(
        label=gettext_lazy("Idioma padrão"),
        required=False,
        help_text=gettext_lazy("Vale para quem não escolheu um idioma no perfil."),
    )
    default_timezone = forms.ChoiceField(
        label=gettext_lazy("Fuso horário padrão"),
        required=False,
        help_text=gettext_lazy("Vale para quem não escolheu um fuso no perfil."),
        widget=SearchSelect,
    )
    brand_color = forms.CharField(
        label=gettext_lazy("Cor da marca"),
        max_length=7,
        required=False,
        help_text=gettext_lazy("Escura: o texto fica branco."),
        widget=forms.TextInput(attrs={"placeholder": "#1d4ed8", "autocomplete": "off"}),
    )
    business_hours = BusinessHoursField(
        label=gettext_lazy("Horário"),
        help_text=gettext_lazy(
            "Prazos de tarefas contam só o expediente. Até dois turnos por dia; dia em branco não tem expediente."
        ),
    )
    holidays = forms.CharField(
        label=gettext_lazy("Feriados"),
        required=False,
        widget=HolidaysWidget,
        help_text=gettext_lazy(
            "Um feriado por linha. Para incluir mais do que cabe, salve e volte: aparecem linhas novas em branco."
        ),
    )
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    sections = (
        (gettext_lazy("Nome e marca"), (("display_name", 8), ("brand_color", 4))),
        (gettext_lazy("Idioma e fuso"), ("default_language", "default_timezone")),
        (gettext_lazy("Expediente"), (("business_hours", 12), ("holidays", 12))),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        languages = [("", gettext("Padrão da instalação")), *settings.LANGUAGES]
        language = self.fields["default_language"]
        language.choices = languages
        if len(languages) <= 5:
            # Few languages: radio cards (#957); a derived project with many keeps the select.
            language.widget = ChoiceCards(
                choices=languages,
                descriptions={"": gettext("Hoje: %(language)s") % {"language": _instance_language()}},
                icons={code: "globe" for code, _ in languages},
            )
        self.fields["default_timezone"].choices = _timezone_choices()
        shifts = shifts_of(self.initial.get("business_hours"))
        if shifts > SHIFTS:  # A calendar stored with more shifts keeps them all on the screen.
            hours = self.fields["business_hours"]
            self.fields["business_hours"] = BusinessHoursField(
                shifts=shifts, label=hours.label, help_text=hours.help_text
            )


class SiteAddressForm(forms.Form):
    """The organization's own address (#480), shown only when the instance and the slug allow it."""

    site_enabled = forms.BooleanField(
        label=gettext_lazy("Usar um endereço próprio"),
        required=False,
    )

    def __init__(self, *args, origin="", **kwargs):
        super().__init__(*args, **kwargs)
        if origin:
            self.fields["site_enabled"].help_text = gettext(
                "%(address)s. Nome, cor, logo e ícone ficam visíveis para qualquer pessoa, mesmo sem login."
            ) % {"address": origin}


class OrganizationSlugForm(forms.Form):
    """The organization's identifier (#765): its own form, with the organization's revision."""

    slug = forms.SlugField(
        label=gettext_lazy("Identificador"),
        max_length=63,
        help_text=gettext_lazy("Letras minúsculas, números e hífen."),
    )
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def __init__(self, *args, organization, **kwargs):
        from .slug_check import slug_check_attrs

        kwargs.setdefault("initial", {"slug": organization.slug, "expected_revision": organization.revision})
        super().__init__(*args, **kwargs)
        slug_check_attrs(
            self.fields["slug"],
            url=reverse("web:organization-slug-check", kwargs={"organization_id": organization.pk}),
            current=organization.slug,
        )


def _organization(organization_id):
    from skeleton.tenancy.models import Organization

    return Organization.objects.get(pk=organization_id)


def _site_address(organization_id):
    """``(origin, refusal)``: the address when available, else why the section offers no checkbox."""
    from skeleton.tenancy.models import Organization
    from skeleton.tenancy.organization_settings import site_refusal
    from skeleton.tenancy.site import base_domain, organization_origin

    if not base_domain():
        return None, gettext("Esta instalação não oferece endereço próprio para organizações.")
    organization = Organization.objects.get(pk=organization_id)
    if site_refusal(organization):
        return None, gettext("O identificador desta organização não pode ser usado como endereço.")
    return organization_origin(organization.slug), ""


LOCKED_HELP = gettext_lazy("Definido pela plataforma.")


def lock_fields(form, locked, data=None):
    """Show the fields the platform locked (#701) as read-only and keep their value in the POST.

    A disabled field is not sent by the browser: its displayed value is put back before the
    form validates, so the service receives the locked value. A forged different value still
    reaches the service, which refuses it with ``setting_locked``.
    """
    for name in locked:
        field = form.fields.get(name)
        if field is None:
            continue
        field.widget.attrs["disabled"] = True
        field.help_text = LOCKED_HELP
        if data is not None and name not in data:
            value = form.initial.get(name, field.initial)
            if isinstance(field, forms.BooleanField):
                if value:
                    data[name] = "on"
            else:
                data[name] = "" if value is None else value
    return form


def _locked():
    from skeleton.tenancy.setting_locks import locked_fields

    return set(locked_fields("organization"))


def _apply_error(form: OrganizationSettingsForm, error: ValidationError, site_form=None) -> None:
    if hasattr(error, "error_dict"):
        for field, problems in error.message_dict.items():
            if site_form is not None and field in site_form.fields:
                site_form.add_error(field, problems)
            else:
                form.add_error(field if field in form.fields else None, problems)
    else:
        form.add_error(None, error.messages)


def _page(
    request, organization_id, form, *, status=200, logo_errors=(), site_form=None, icon_errors=(), slug_form=None
):
    record = current_settings()
    organization = _organization(organization_id)
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    origin, site_refused = _site_address(organization_id)
    locked = _locked()
    if site_form is None:
        site_form = SiteAddressForm(
            initial={"site_enabled": bool(record is not None and record.site_enabled)}, origin=origin
        )
    lock_fields(form, locked)
    lock_fields(site_form, locked)
    return render(
        request,
        "skeleton/web/organization_settings.html",
        {
            "form": form,
            "organization_slug": organization.slug,
            "site_form": site_form if origin else None,
            "site_origin": origin,
            "site_refused": site_refused,
            "organization_id": organization_id,
            "revision": revision_of(record),
            "has_logo": bool(record is not None and record.logo_key),
            "logo_errors": list(logo_errors),
            "has_icon": bool(record is not None and record.icon_key),
            "logo_locked": "logo" in locked,
            "icon_locked": "icon" in locked,
            "icon_errors": list(icon_errors),
            "cancel_url": dashboard,
        },
        status=status,
    )


def _subpage_breadcrumbs(organization_id, label):
    settings_url = reverse("web:organization-settings", kwargs={"organization_id": organization_id})
    return settings_url, [
        {
            "label": gettext("Configuração"),
            "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
        },
        {"label": gettext("Geral"), "url": settings_url},
        {"label": label},
    ]


def _slug_consequences(organization):
    """The address of today and what changing the identifier breaks, for its own page (#1489)."""
    from skeleton.tenancy.site import organization_origin

    record = current_settings()
    origin = organization_origin(organization.slug) if record is not None and record.site_enabled else None
    items = [gettext("Outra organização pode pegar o identificador antigo.")]
    if origin:
        items = [
            gettext("O endereço %(address)s para de abrir na hora.") % {"address": origin},
            gettext("Links antigos precisam ser enviados de novo."),
            *items,
        ]
    return {"current_address": origin or "", "consequences": items}


def _initial(record):
    from skeleton.tenancy.business_hours import format_holidays, format_hours

    initial = {name: getattr(record, name, "") for name in WRITE_FIELDS}
    initial["business_hours"] = format_hours(getattr(record, "business_hours", None))
    initial["holidays"] = format_holidays(getattr(record, "holidays", None))
    initial["revision"] = revision_of(record)
    return initial


def _form(request, record):
    initial = _initial(record)
    if request.method != "POST":
        return OrganizationSettingsForm(None, initial=initial)
    data = request.POST.copy()
    form = OrganizationSettingsForm(data, initial=initial)
    return lock_fields(form, _locked(), data)


@tenant_page(admin=True)
@never_cache
@require_http_methods(["GET", "POST"])
def organization_settings(request, organization_id):
    record = current_settings()
    form = _form(request, record)
    origin, _refused = _site_address(organization_id)
    site_form = None
    if request.method == "POST" and origin:
        site_data = request.POST.copy()
        site_form = lock_fields(
            SiteAddressForm(
                site_data, initial={"site_enabled": bool(record is not None and record.site_enabled)}, origin=origin
            ),
            _locked(),
            site_data,
        )
    status = 200
    if request.method == "POST":
        allowed = set(form.fields) | set(SiteAddressForm.base_fields) | {"csrfmiddlewaretoken"}
        # The inputs of the week and of the holidays are parts of their two fields (#957).
        if {name for name in request.POST if not _PART.match(name)} - allowed:
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid() and (site_form is None or site_form.is_valid()):
            data = {name: form.cleaned_data[name] for name in (*WRITE_FIELDS, *CALENDAR_FIELDS)}
            if site_form is not None:
                # Only offered when the address is available; otherwise the stored choice is kept.
                data["site_enabled"] = site_form.cleaned_data["site_enabled"]
            elif "site_enabled" in request.POST:
                data["site_enabled"] = True  # The service refuses it with the reason.
            try:
                with transaction.atomic():
                    update_settings(actor=request.user, data=data, expected_revision=form.cleaned_data["revision"])
            except ConcurrentUpdate:
                form.add_error(None, gettext("As configurações mudaram. Atualize a página antes de tentar novamente."))
                status = 409
            except ValidationError as exc:
                from skeleton.service_api.organizations import is_setting_locked

                _apply_error(form, exc, site_form)
                status = 409 if is_setting_locked(exc) else 400
            else:
                messages.success(request, gettext("Configurações salvas."))
                return redirect("web:organization-settings", organization_id=organization_id)
        else:
            status = 400
    return _page(request, organization_id, form, status=status, site_form=site_form)


@tenant_page(admin=True)
@never_cache
@require_http_methods(["GET", "POST"])
def organization_slug_update(request, organization_id):
    """The administrator changes the organization's identifier on its own page (#765, #1104)."""
    from skeleton.tenancy.slugs import change_own_slug

    organization = _organization(organization_id)
    settings_url, breadcrumbs = _subpage_breadcrumbs(organization_id, gettext("Identificador"))
    if request.method == "GET":
        return render(
            request,
            "skeleton/web/organization_slug.html",
            {
                "organization_id": organization_id,
                "slug_form": OrganizationSlugForm(organization=organization),
                "settings_url": settings_url,
                "breadcrumbs": breadcrumbs,
                **_slug_consequences(organization),
            },
        )
    slug_form = OrganizationSlugForm(request.POST, organization=organization)
    status = 400
    if slug_form.is_valid():
        try:
            with transaction.atomic():
                organization = change_own_slug(
                    actor=request.user,
                    slug=slug_form.cleaned_data["slug"],
                    expected_revision=slug_form.cleaned_data["expected_revision"],
                )
        except ConcurrentUpdate:
            slug_form.add_error(None, gettext("A organização mudou. Atualize a página antes de tentar novamente."))
            status = 409
        except ValidationError as exc:
            _apply_error(slug_form, exc)
        else:
            messages.success(request, gettext("Identificador atualizado."))
            return redirect(_settings_url(request, organization))
    return render(
        request,
        "skeleton/web/organization_slug.html",
        {
            "organization_id": organization_id,
            "slug_form": slug_form,
            "settings_url": settings_url,
            "breadcrumbs": breadcrumbs,
            **_slug_consequences(organization),
        },
        status=status,
    )


def _settings_url(request, organization):
    """The settings page; on the organization's own slug host, at the address of the new slug."""
    from skeleton.tenancy.routing import site_organization_id
    from skeleton.tenancy.site import classify_host, organization_origin

    path = reverse("web:organization-settings", kwargs={"organization_id": organization.pk})
    if site_organization_id() == organization.pk and classify_host(request.get_host()).kind == "organization":
        origin = organization_origin(organization.slug)
        if origin:
            return origin + path
    return path


@tenant_page(admin=True)
@require_safe
def organization_slug_check(request, organization_id):
    """Whether the typed identifier is free for this organization (#765); only for its administrator."""
    from .slug_check import slug_check_response

    return slug_check_response(request, organization_id=organization_id, with_address=True)


def _describe_image_removal(kind):
    """The removed image is gone: getting it back means uploading the file again (#955)."""
    texts = {
        "logo": (
            gettext_lazy("Remover logo"),
            gettext_lazy(
                "O logo sai do menu e dos e-mails da organização. Para voltar a tê-lo, envie o arquivo de novo."
            ),
        ),
        "icon": (
            gettext_lazy("Remover ícone"),
            gettext_lazy(
                "O ícone sai da aba do navegador e dos atalhos; volta o ícone padrão. Para tê-lo de novo, envie o "
                "arquivo outra vez."
            ),
        ),
    }

    def describe(request, organization_id):
        if request.GET.get("action") != "remove":
            return None
        record = current_settings()
        if record is None or not getattr(record, f"{kind}_key") or kind in _locked():
            raise Http404
        title, message = texts[kind]
        return Confirmation(
            title=title,
            message=message,
            submit_label=title,
            cancel_url=reverse("web:organization-settings", kwargs={"organization_id": organization_id}),
            hidden={"action": "remove", "revision": revision_of(record)},
            context={
                "organization_id": organization_id,
                "breadcrumbs": _subpage_breadcrumbs(organization_id, title)[1],
            },
        )

    return describe


def _render_logo_page(request, organization_id, *, status=200, logo_errors=()):
    record = current_settings()
    locked = _locked()
    settings_url, breadcrumbs = _subpage_breadcrumbs(organization_id, gettext("Logo"))
    return render(
        request,
        "skeleton/web/organization_logo.html",
        {
            "organization_id": organization_id,
            "revision": revision_of(record),
            "has_logo": bool(record is not None and record.logo_key),
            "logo_locked": "logo" in locked,
            "logo_errors": list(logo_errors),
            "settings_url": settings_url,
            "breadcrumbs": breadcrumbs,
        },
        status=status,
    )


@tenant_page(admin=True)
@never_cache
@confirmation_step(_describe_image_removal("logo"))
@require_http_methods(["GET", "POST"])
def organization_logo_update(request, organization_id):
    if request.method == "GET":
        return _render_logo_page(request, organization_id)
    action = request.POST.get("action")
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1
    try:
        with transaction.atomic():
            if action == "upload" and "logo" in request.FILES:
                replace_logo(actor=request.user, upload=request.FILES["logo"], expected_revision=revision)
            elif action == "remove":
                remove_logo(actor=request.user, expected_revision=revision)
            else:
                raise ValidationError({"logo": gettext("Escolha um arquivo de imagem.")})
    except ConcurrentUpdate:
        return _render_logo_page(
            request,
            organization_id,
            status=409,
            logo_errors=[gettext("As configurações mudaram. Atualize a página.")],
        )
    except ValidationError as exc:
        from skeleton.web.forms import validation_messages

        errors = validation_messages(exc)
        return _render_logo_page(request, organization_id, status=400, logo_errors=errors)
    messages.success(request, gettext("Logo removido.") if action == "remove" else gettext("Logo atualizado."))
    return redirect("web:organization-settings", organization_id=organization_id)


@tenant_page()
@require_safe
def organization_logo(request, organization_id):
    from skeleton.files.storage import open_object

    found = open_logo()
    if found is None:
        raise Http404
    record, kind = found
    etag = '"' + record.logo_key.rsplit("/", 1)[1] + '"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"}
    if request.headers.get("If-None-Match") == etag:
        response = HttpResponseNotModified()
    else:
        # At most 512 KB: read inside the tenant context (streaming is refused there).
        with open_object(record.logo_key) as stream:
            response = HttpResponse(stream.read(), content_type=kind)
        response["Content-Disposition"] = "inline"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    for name, value in headers.items():
        response[name] = value
    return response


def public_site_image(request, found):
    """Bytes of a published brand image on the organization host: public cache, ``nosniff``, sandbox CSP."""
    if found is None:
        raise Http404
    content, kind = found
    response = HttpResponse(content, content_type=kind)
    response["Content-Disposition"] = "inline"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "public, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_safe
def site_logo(request):
    """``/site/logo/`` (#484): the logo of the organization host, public by the administrator's choice.

    Only on an organization host and only the key of the site index; 404 on the main domain.
    """
    from skeleton.tenancy.branding import open_site_logo

    site = getattr(request, "organization_site", None)
    if site is None or not site.logo_key:
        raise Http404
    return public_site_image(request, open_site_logo(site))


def _default_favicon():
    from django.templatetags.static import static

    return static("skeleton/web/favicon.svg")


def site_icon_url(site) -> str:
    return reverse("web:site-icon") + f"?v={site.icon_key[-12:]}"


@require_safe
def site_icon(request):
    """``/site/icon/`` (#485): the public PNG icon of the organization host; without one, the core favicon."""
    from django.shortcuts import redirect as go

    from skeleton.tenancy.branding import open_site_icon

    site = getattr(request, "organization_site", None)
    if site is None:
        raise Http404
    if not site.icon_key:
        return go(_default_favicon())
    return public_site_image(request, open_site_icon(site))


@require_safe
def site_manifest(request):
    """``/site/manifest.webmanifest`` (#485): only the name, colour and icon already public."""
    from django.http import JsonResponse

    site = getattr(request, "organization_site", None)
    if site is None:
        raise Http404
    manifest = {"name": site.name, "short_name": site.name[:12], "start_url": "/", "display": "standalone"}
    if site.brand_color:
        manifest["theme_color"] = site.brand_color
    if site.icon_key:
        manifest["icons"] = [{"src": reverse("web:site-icon"), "sizes": "512x512", "type": "image/png"}]
    response = JsonResponse(manifest, content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=300"
    return response


@require_safe
def favicon(request):
    """``/favicon.ico``: the organization's icon on its host, the instance icon on the main domain, else the core SVG."""
    from django.shortcuts import redirect as go

    site = getattr(request, "organization_site", None)
    if site is not None and site.icon_key:
        return go(site_icon_url(site))
    if site is None:
        from skeleton.appearance.snapshot import current_appearance

        version = current_appearance().icon_version
        if version:  # The icon of the instance (uploaded or from the active theme package, #639).
            return go(f"/brand/icon/?v={version}")
    return go(_default_favicon())


@tenant_page()
@require_safe
def organization_icon(request, organization_id):
    """The icon of the organization for its members on the main domain (#485)."""
    from skeleton.tenancy.branding import open_icon

    found = open_icon()
    if found is None:
        raise Http404
    record, content = found
    etag = '"' + record.icon_key.rsplit("/", 1)[1] + '"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"}
    if request.headers.get("If-None-Match") == etag:
        response = HttpResponseNotModified()
    else:
        response = HttpResponse(content, content_type="image/png")
        response["Content-Disposition"] = "inline"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    for name, value in headers.items():
        response[name] = value
    return response


def _render_icon_page(request, organization_id, *, status=200, icon_errors=()):
    record = current_settings()
    locked = _locked()
    settings_url, breadcrumbs = _subpage_breadcrumbs(organization_id, gettext("Ícone"))
    return render(
        request,
        "skeleton/web/organization_icon.html",
        {
            "organization_id": organization_id,
            "revision": revision_of(record),
            "has_icon": bool(record is not None and record.icon_key),
            "icon_locked": "icon" in locked,
            "icon_errors": list(icon_errors),
            "settings_url": settings_url,
            "breadcrumbs": breadcrumbs,
        },
        status=status,
    )


@tenant_page(admin=True)
@never_cache
@confirmation_step(_describe_image_removal("icon"))
@require_http_methods(["GET", "POST"])
def organization_icon_update(request, organization_id):
    from skeleton.tenancy.branding import remove_icon, replace_icon

    if request.method == "GET":
        return _render_icon_page(request, organization_id)
    action = request.POST.get("action")
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1
    try:
        with transaction.atomic():
            if action == "upload" and "icon" in request.FILES:
                replace_icon(actor=request.user, upload=request.FILES["icon"], expected_revision=revision)
            elif action == "remove":
                remove_icon(actor=request.user, expected_revision=revision)
            else:
                raise ValidationError({"icon": gettext("Escolha um arquivo PNG.")})
    except ConcurrentUpdate:
        return _render_icon_page(
            request,
            organization_id,
            status=409,
            icon_errors=[gettext("As configurações mudaram. Atualize a página.")],
        )
    except ValidationError as exc:
        from skeleton.web.forms import validation_messages

        errors = validation_messages(exc)
        return _render_icon_page(request, organization_id, status=400, icon_errors=errors)
    messages.success(request, gettext("Ícone removido.") if action == "remove" else gettext("Ícone atualizado."))
    return redirect("web:organization-settings", organization_id=organization_id)


class MFAPolicyForm(forms.Form):
    """Who must enrol MFA in the organization (#740); only tightens the platform's rules."""

    mfa_policy = forms.ChoiceField(
        label=gettext_lazy("Dois fatores obrigatórios para"),
        required=False,
        help_text=gettext_lazy("Quem ainda não configurou faz isso na próxima entrada, antes de usar a organização."),
        widget=ChoiceCards(
            descriptions={
                "": gettext_lazy("Cada pessoa decide."),
                "admins": gettext_lazy("Quem administra pessoas, aplicativos ou a organização."),
                "all": gettext_lazy("Todas as pessoas desta organização."),
            },
            icons={"": "globe", "admins": "shield", "all": "users"},
        ),
    )
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, counts=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mfa_policy"].choices = [
            ("", gettext("Ninguém além do que a plataforma exige")),
            ("admins", gettext("Quem administra")),
            ("all", gettext("Todas as pessoas")),
        ]
        widget = self.fields["mfa_policy"].widget
        widget.descriptions = {
            **widget.descriptions,
            **{code: _enrollment_text(count) for code, count in (counts or {}).items()},
        }


def _enrollment_text(count):
    """How many people the rule reaches and how many of them still have to set the code up (#1485)."""
    people = gettext("1 pessoa") if count.people == 1 else gettext("%(count)s pessoas") % {"count": count.people}
    if not count.missing:
        return gettext("%(people)s; ninguém falta configurar") % {"people": people}
    if count.missing == 1:
        return gettext("%(people)s; 1 ainda não configurou") % {"people": people}
    return gettext("%(people)s; %(missing)s ainda não configuraram") % {"people": people, "missing": count.missing}


def _platform_mfa_rules() -> list[str]:
    """What the platform already demands, shown so the administrator knows the floor."""
    rules = []
    if getattr(settings, "SKELETON_REQUIRE_PLATFORM_ADMIN_MFA", False):
        rules.append(gettext("Quem administra a plataforma sempre usa dois fatores."))
    if getattr(settings, "SKELETON_REQUIRE_MFA", False):
        rules.append(gettext("A plataforma exige dois fatores de todas as pessoas."))
    elif getattr(settings, "SKELETON_REQUIRE_ADMIN_MFA", False):
        rules.append(gettext("A plataforma exige dois fatores de quem administra uma organização."))
    return rules


@tenant_page(admin=True)
@never_cache
@require_http_methods(["GET", "POST"])
def organization_security(request, organization_id):
    from skeleton.accounts.mfa import enrollment_counts, has_totp
    from skeleton.tenancy.organization_settings import update_mfa_policy

    record = current_settings()
    initial = {"mfa_policy": getattr(record, "mfa_policy", ""), "revision": revision_of(record)}
    form = MFAPolicyForm(
        request.POST if request.method == "POST" else None, initial=initial, counts=enrollment_counts()
    )
    status = 200
    if request.method == "POST":
        if set(request.POST) - {"mfa_policy", "revision", "csrfmiddlewaretoken"}:
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            try:
                with transaction.atomic():
                    update_mfa_policy(
                        actor=request.user,
                        policy=form.cleaned_data["mfa_policy"],
                        expected_revision=form.cleaned_data["revision"],
                    )
            except ConcurrentUpdate:
                form.add_error(None, gettext("As configurações mudaram. Atualize a página antes de tentar novamente."))
                status = 409
            except ValidationError as exc:
                _apply_error(form, exc)
                status = 400
            else:
                messages.success(request, gettext("Regra de dois fatores salva."))
                return redirect("web:organization-security", organization_id=organization_id)
        else:
            status = 400
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    return render(
        request,
        "skeleton/web/organization_security.html",
        {
            "form": form,
            "organization_id": organization_id,
            "platform_rules": _platform_mfa_rules(),
            "actor_has_totp": has_totp(request.user),
            "cancel_url": dashboard,
            "breadcrumbs": [{"label": gettext("Início"), "url": dashboard}, {"label": gettext("Dois fatores")}],
        },
        status=status,
    )
