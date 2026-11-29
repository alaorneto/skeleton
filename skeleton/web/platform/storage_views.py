"""The platform's storage locations (#704) and the location of one organization (#705).

Only the platform administrator, with recent authentication. The secret key is a password
field that is never rendered back; the detail says only whether it is set.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.files.locations import deactivate_location, save_location, test_location
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.form_widgets import ChoiceCards, SecretInput, show_when
from skeleton.web.views import form_error

from .guards import platform_page

S3_ONLY = gettext_lazy("Só no tipo S3.")


class StorageLocationForm(forms.Form):
    """A location: the type comes first and decides which connection fields count (#958).

    On an existing location the code and the type are read only (``disabled``: the posted values
    are ignored and the stored ones go back to the service, which refuses any change anyway).
    """

    sections = (
        (gettext_lazy("Tipo"), ("backend",)),
        (gettext_lazy("Identificação"), ("label", "code", "is_default")),
        (
            gettext_lazy("Conexão"),
            (
                "directory",
                "bucket_name",
                "region_name",
                "endpoint_url",
                "addressing_style",
                "key_prefix",
                "access_key_id",
                "secret_access_key",
            ),
        ),
    )

    backend = forms.ChoiceField(
        label=gettext_lazy("Tipo"),
        choices=(("s3", "S3"), ("filesystem", gettext_lazy("Diretório local"))),
        initial="s3",
        widget=ChoiceCards(
            descriptions={
                "s3": gettext_lazy("Um bucket na AWS ou num serviço compatível com S3."),
                "filesystem": gettext_lazy("Um diretório do servidor. Só em desenvolvimento e testes."),
            },
            icons={"s3": "server", "filesystem": "database"},
        ),
        help_text=gettext_lazy("Não muda depois."),
    )
    label = forms.CharField(label=gettext_lazy("Nome"), max_length=200)
    code = forms.SlugField(
        label=gettext_lazy("Código"),
        max_length=64,
        help_text=gettext_lazy("Letras minúsculas, dígitos e hífen. Não muda depois."),
        widget=forms.TextInput(attrs={"autocapitalize": "none", "spellcheck": "false", "autocomplete": "off"}),
    )
    is_default = forms.BooleanField(label=gettext_lazy("Padrão das organizações novas"), required=False)
    directory = show_when(
        forms.CharField(
            label=gettext_lazy("Diretório"),
            max_length=300,
            required=False,
            help_text=gettext_lazy("Só no tipo diretório: subdiretório de SKELETON_FILES_LOCATIONS_ROOT."),
        ),
        "backend",
        "filesystem",
    )
    bucket_name = show_when(
        forms.CharField(label=gettext_lazy("Bucket"), max_length=63, required=False, help_text=S3_ONLY),
        "backend",
        "s3",
    )
    region_name = show_when(
        forms.CharField(
            label=gettext_lazy("Região"),
            max_length=64,
            required=False,
            help_text=S3_ONLY,
            widget=forms.TextInput(attrs={"placeholder": "us-east-1", "autocomplete": "off"}),
        ),
        "backend",
        "s3",
    )
    endpoint_url = show_when(
        forms.CharField(
            label=gettext_lazy("Endpoint"),
            max_length=300,
            required=False,
            help_text=gettext_lazy("Só no tipo S3: o endereço https:// de um S3 compatível; vazio para a AWS."),
            widget=forms.URLInput(attrs={"placeholder": "https://s3.exemplo.com.br", "autocomplete": "off"}),
        ),
        "backend",
        "s3",
    )
    addressing_style = show_when(
        forms.ChoiceField(
            label=gettext_lazy("Endereçamento"),
            choices=(
                ("auto", gettext_lazy("Automático")),
                ("path", gettext_lazy("No caminho")),
                ("virtual", gettext_lazy("No host")),
            ),
            initial="auto",
            required=False,
            widget=ChoiceCards(
                descriptions={
                    "auto": gettext_lazy("O cliente escolhe; serve para a AWS."),
                    "path": gettext_lazy("endpoint/bucket: comum em S3 compatíveis."),
                    "virtual": gettext_lazy("bucket.endpoint: o padrão da AWS."),
                },
                icons={"auto": "bolt", "path": "link", "virtual": "globe"},
            ),
            help_text=S3_ONLY,
        ),
        "backend",
        "s3",
    )
    key_prefix = show_when(
        forms.CharField(
            label=gettext_lazy("Prefixo das chaves"),
            max_length=100,
            required=False,
            help_text=gettext_lazy("Só no tipo S3: minúsculas, dígitos, hífen e /. Vazio usa a raiz do bucket."),
        ),
        "backend",
        "s3",
    )
    access_key_id = show_when(
        forms.CharField(
            label=gettext_lazy("Access key ID"),
            max_length=128,
            required=False,
            help_text=S3_ONLY,
            widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "autocapitalize": "none"}),
        ),
        "backend",
        "s3",
    )
    secret_access_key = show_when(
        forms.CharField(
            label=gettext_lazy("Secret access key"),
            required=False,
            strip=False,
            widget=SecretInput(purpose="service"),
            help_text=gettext_lazy("Só no tipo S3. Cifrada e nunca exibida."),
        ),
        "backend",
        "s3",
    )
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, location=None, **kwargs):
        super().__init__(*args, **kwargs)
        if location is not None:
            for name in ("code", "backend"):
                self.fields[name].disabled = True
            self.fields["secret_access_key"].help_text = gettext_lazy("Só no tipo S3. Vazio mantém a chave gravada.")

    def data_for_service(self):
        data = dict(self.cleaned_data)
        data.pop("expected_revision")
        data["addressing_style"] = data.get("addressing_style") or "auto"
        return data


def _initial(location):
    if location is None:
        return {"expected_revision": 0, "addressing_style": "auto"}
    names = (
        "code",
        "label",
        "backend",
        "bucket_name",
        "region_name",
        "endpoint_url",
        "addressing_style",
        "key_prefix",
        "access_key_id",
        "directory",
        "is_default",
    )
    return {**{name: getattr(location, name) for name in names}, "expected_revision": location.revision}


def _location_page(request, location, form, *, status=200, result=None):
    return render(
        request,
        "skeleton/web/platform/storage_location.html",
        {
            "platform_section": "storage",
            "location": location,
            "form": form,
            "secret_set": bool(location is not None and getattr(location.secret_access_key, "token", "")),
            "result": result,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET"])
@recent_authentication_required(allow_get=True)
def storage_locations(request):
    from skeleton.files.models import OrganizationStorage, StorageLocation

    counts = {}
    for location_id in OrganizationStorage.objects.values_list("location_id", flat=True):
        counts[location_id] = counts.get(location_id, 0) + 1
    rows = [
        {"location": row, "organizations": counts.get(row.pk, 0)} for row in StorageLocation.objects.order_by("label")
    ]
    return render(
        request, "skeleton/web/platform/storage_locations.html", {"platform_section": "storage", "rows": rows}
    )


def _save(request, location):
    form = StorageLocationForm(request.POST, initial=_initial(location), location=location)
    if not form.is_valid():
        return _location_page(request, location, form, status=400)
    try:
        with transaction.atomic():
            saved = save_location(
                actor=request.user,
                data=form.data_for_service(),
                sysid=location.pk if location is not None else None,
                expected_revision=form.cleaned_data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _location_page(request, location, form, status=status)
    messages.success(request, gettext("Local de armazenamento salvo."))
    return redirect("platform:storage-location", sysid=saved.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def storage_location_create(request):
    if request.method == "POST":
        return _save(request, None)
    return _location_page(request, None, StorageLocationForm(initial=_initial(None)))


def _describe_deactivate(request, sysid):
    """``?action=deactivate`` confirms it: a location cannot be reactivated (#955)."""
    from skeleton.files.models import StorageLocation

    if request.GET.get("action") != "deactivate":
        return None
    location = get_object_or_404(StorageLocation.objects, pk=sysid, is_active=True)
    return Confirmation(
        title=gettext("Desativar local de armazenamento"),
        subject=location.label,
        message=gettext(
            "O local deixa de ser oferecido às organizações e deixa de ser o padrão, e não há como reativá-lo: "
            "para voltar, cadastre outro local. Só é possível quando nenhuma organização o usa."
        ),
        submit_label=gettext("Desativar local"),
        cancel_url=reverse("platform:storage-location", kwargs={"sysid": location.pk}),
        eyebrow=gettext("Locais de armazenamento"),
        hidden={"action": "deactivate", "revision": location.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "storage"},
    )


@platform_page
@confirmation_step(_describe_deactivate)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def storage_location(request, sysid):
    from skeleton.files.models import StorageLocation

    location = get_object_or_404(StorageLocation.objects, pk=sysid)
    if request.method == "POST":
        if request.POST.get("action") == "deactivate":
            try:
                with transaction.atomic():
                    deactivate_location(
                        actor=request.user, sysid=location.pk, expected_revision=int(request.POST.get("revision", -1))
                    )
            except (ValidationError, ConcurrentUpdate, ValueError) as exc:
                form = StorageLocationForm(initial=_initial(location), location=location)
                detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else gettext("O local mudou.")
                form.add_error(None, detail)
                return _location_page(request, location, form, status=409)
            messages.success(request, gettext("Local desativado."))
            return redirect("platform:storage")
        return _save(request, location)
    return _location_page(request, location, StorageLocationForm(initial=_initial(location), location=location))


@platform_page
@require_POST
@recent_authentication_required
def storage_location_test(request, sysid):
    from skeleton.files.models import StorageLocation

    location = get_object_or_404(StorageLocation.objects, pk=sysid)
    result = test_location(actor=request.user, sysid=location.pk)
    form = StorageLocationForm(initial=_initial(location), location=location)
    return _location_page(request, location, form, result=result)


@platform_page
@require_POST
@recent_authentication_required
@transaction.atomic
def organization_storage_location(request, sysid):
    """Point one organization at a location; refused while it has files (``storage_in_use``)."""
    from skeleton.files.locations import assign_storage
    from skeleton.files.models import StorageLocation
    from skeleton.tenancy.models import Organization

    organization = get_object_or_404(Organization.objects, pk=sysid)
    chosen = request.POST.get("location") or None
    location = None
    if chosen is not None:
        location = StorageLocation.objects.filter(pk=chosen, is_active=True).first()
        if location is None:
            messages.error(request, gettext("Escolha um local ativo."))
            return redirect("platform:organization", sysid=organization.pk)
    try:
        with transaction.atomic():
            assign_storage(actor=request.user, organization=organization, location=location)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("platform:organization", sysid=organization.pk)
    messages.success(request, gettext("Local de armazenamento da organização atualizado."))
    return redirect("platform:organization", sysid=organization.pk)
