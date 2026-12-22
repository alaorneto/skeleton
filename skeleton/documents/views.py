"""Pages of document templates in the organization's settings area (#1185).

``documents.manage`` opens them (``tenant_page`` refuses without it); every write goes through
``skeleton.documents.templates``, which checks the capability again, the platform's lock and the
revision (CAS). Every POST needs CSRF. A template of another organization, or one that does not
exist, is the same 404. The sample PDF is rendered only by the job ``documents.preview``: the page
follows it with ``{% operation_status %}`` and the download leaves as an attachment.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.access.capabilities import DOCUMENTS_MANAGE
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.views import portal_page, tenant_page

from . import templates as service
from .models import DocumentPreview, DocumentTemplate, DocumentTemplateImage
from .rendering import FONT_SIZE_RANGE, LINE_HEIGHT_RANGE, LOGO_HEIGHT_RANGE, MARGIN_RANGE

TEMPLATES = "skeleton/documents/templates/"
CHANGED = gettext_lazy("O modelo mudou. Atualize a página antes de tentar novamente.")


def _range(bounds: tuple[int, int]) -> dict[str, Any]:
    return {"min_value": bounds[0], "max_value": bounds[1]}


def _line_heights() -> list[tuple[int, str]]:
    low, high = LINE_HEIGHT_RANGE
    return [(value, f"{value / 10:.1f}".replace(".", ",")) for value in range(low, high + 1)]


class TemplateForm(forms.Form):
    """The writable fields of a template, grouped as the page shows them."""

    code = forms.SlugField(
        label=gettext_lazy("Código"),
        max_length=60,
        required=False,
        help_text=gettext_lazy(
            "Como aplicativos e integrações encontram este modelo. Em branco, é criado a partir do nome."
        ),
    )
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=service.NAME_MAX)
    description = forms.CharField(label=gettext_lazy("Descrição"), max_length=service.DESCRIPTION_MAX, required=False)
    page_size = forms.ChoiceField(label=gettext_lazy("Papel"), choices=DocumentTemplate.PageSize.choices)
    orientation = forms.ChoiceField(label=gettext_lazy("Orientação"), choices=DocumentTemplate.Orientation.choices)
    margin_top_mm = forms.IntegerField(label=gettext_lazy("Margem superior (mm)"), **_range(MARGIN_RANGE))
    margin_right_mm = forms.IntegerField(label=gettext_lazy("Margem direita (mm)"), **_range(MARGIN_RANGE))
    margin_bottom_mm = forms.IntegerField(label=gettext_lazy("Margem inferior (mm)"), **_range(MARGIN_RANGE))
    margin_left_mm = forms.IntegerField(label=gettext_lazy("Margem esquerda (mm)"), **_range(MARGIN_RANGE))
    font_family = forms.ChoiceField(label=gettext_lazy("Fonte"), choices=DocumentTemplate.FontFamily.choices)
    font_size_pt = forms.IntegerField(label=gettext_lazy("Tamanho da fonte (pt)"), **_range(FONT_SIZE_RANGE))
    line_height = forms.TypedChoiceField(label=gettext_lazy("Entrelinha"), coerce=int, choices=_line_heights)
    page_numbers = forms.ChoiceField(
        label=gettext_lazy("Numeração das páginas"), choices=DocumentTemplate.PageNumbers.choices
    )
    page_number_format = forms.CharField(
        label=gettext_lazy("Texto da numeração"),
        max_length=60,
        help_text=gettext_lazy("Use {pagina} e {paginas}, por exemplo: Página {pagina} de {paginas}."),
    )
    logo_position = forms.ChoiceField(
        label=gettext_lazy("Posição do logo"), choices=DocumentTemplate.LogoPosition.choices
    )
    logo_height_mm = forms.IntegerField(label=gettext_lazy("Altura do logo (mm)"), **_range(LOGO_HEIGHT_RANGE))
    letterhead_pages = forms.ChoiceField(
        label=gettext_lazy("Papel timbrado"), choices=DocumentTemplate.LetterheadPages.choices
    )
    header_markdown = forms.CharField(
        label=gettext_lazy("Cabeçalho"),
        required=False,
        max_length=service.MARGIN_TEXT_MAX,
        help_text=gettext_lazy(
            "Repetido em todas as páginas. Marcadores: {organizacao}, {titulo}, {numero}, {data}, {pagina} e {paginas}."
            " As imagens saem com a altura do logo."
        ),
    )
    footer_markdown = forms.CharField(
        label=gettext_lazy("Rodapé"),
        required=False,
        max_length=service.MARGIN_TEXT_MAX,
        help_text=gettext_lazy(
            "Repetido em todas as páginas, com os mesmos marcadores do cabeçalho. As imagens saem com a altura do logo."
        ),
    )
    body_markdown = forms.CharField(
        label=gettext_lazy("Corpo-padrão"),
        required=False,
        help_text=gettext_lazy(
            "O texto que já vem preenchido ao emitir um documento. Marcadores entre chaves, como {titulo}."
        ),
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False)
    sections = (
        (gettext_lazy("Identificação"), (("name", 5), ("description", 7))),
        (
            gettext_lazy("Página"),
            (
                ("page_size", 4),
                ("orientation", 4),
                ("font_family", 4),
                ("margin_top_mm", 3),
                ("margin_right_mm", 3),
                ("margin_bottom_mm", 3),
                ("margin_left_mm", 3),
                ("font_size_pt", 4),
                ("line_height", 4),
                ("page_numbers", 4),
                "page_number_format",
            ),
        ),
        (gettext_lazy("Timbre"), (("logo_position", 4), ("logo_height_mm", 4), ("letterhead_pages", 4))),
        (gettext_lazy("Cabeçalho e rodapé"), ("header_markdown", "footer_markdown")),
        (gettext_lazy("Corpo-padrão"), ("body_markdown",)),
        (gettext_lazy("Opções avançadas"), ("code",), {"collapsed": True}),
    )

    def __init__(self, *args: Any, disabled: bool = False, template: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from skeleton.web.markdown_widget import MarkdownTextarea

        from .rendering import BODY_FEATURES

        # The texts take images of the template (#1392), sent once the template exists.
        for name in service.TEXT_FIELDS:
            images = _template_upload(template, name) if template is not None and not disabled else None
            self.fields[name].widget = MarkdownTextarea(features=BODY_FEATURES, images=images)
        if disabled:
            for field in self.fields.values():
                field.disabled = True

    def service_data(self) -> dict[str, Any]:
        """The fields for the service; a blank code comes from the name, or stays the one of the template."""
        data = dict(self.cleaned_data)
        data.pop("revision", None)
        if not data["code"]:
            data["code"] = self.initial.get("code") or service.code_for(data["name"])
        return data


def _template_upload(template: DocumentTemplate, field: str) -> Any:
    """Where the editor of a template text sends images: the template's route, with its revision (CAS)."""
    from skeleton.files.inline_images import UploadContext

    url = reverse(
        "documents:template-text-image-upload",
        kwargs={"organization_id": template.organization_id, "template_id": template.pk},
    )
    return UploadContext(
        url=f"{url}?revision={template.revision}",
        organization_id=template.organization_id,
        table_key="sk_documents.documenttemplate",
        field=field,
        record_id=template.pk,
        types=service.TEXT_IMAGE_TYPES,
    )


def _initial(template: DocumentTemplate | None) -> dict[str, Any]:
    source = template if template is not None else DocumentTemplate()
    initial = {name: getattr(source, name) for name in service.WRITE_FIELDS}
    initial["revision"] = source.revision if template is not None else None
    return initial


def _template(template_id: Any) -> DocumentTemplate:
    template = DocumentTemplate.objects.filter(pk=template_id).first()
    if template is None:
        raise Http404
    return template


def _apply_error(form: forms.Form, error: Exception) -> int:
    if isinstance(error, ConcurrentUpdate):
        form.add_error(None, str(CHANGED))
        return 409
    from skeleton.web.forms import form_error

    form_error(form, error)
    return 400


def _crumbs(organization_id: Any, *extra: dict[str, str]) -> list[dict[str, str]]:
    return [
        {
            "label": gettext("Configuração"),
            "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
        },
        {
            "label": gettext("Modelos de documento"),
            "url": reverse("documents:templates", kwargs={"organization_id": organization_id}) if extra else "",
        },
        *extra,
    ]


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_safe
def template_list(request, organization_id):
    from .app_templates import available_app_templates

    try:
        rows = service.manageable_templates(actor=request.user)
    except PermissionDenied:
        raise Http404 from None
    rows = list(rows)
    copies = {row.based_on: row for row in rows if row.based_on}
    return render(
        request,
        TEMPLATES + "list.html",
        {
            "organization_id": organization_id,
            "rows": rows,
            # Models shipped by the effective apps (#1189), with the organization's copy when there is one.
            "models": [{"model": model, "copy": copies.get(model.id)} for model in available_app_templates()],
            "locked": service.locked(),
            "breadcrumbs": _crumbs(organization_id),
        },
    )


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_POST
@transaction.atomic
def app_template_copy(request, organization_id, model_id):
    """Usar como base (#1189): a template of the organization from a model of an app."""
    try:
        with transaction.atomic():
            template = service.copy_app_template(actor=request.user, model_id=model_id)
    except DocumentTemplate.DoesNotExist:
        raise Http404 from None
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("documents:templates", organization_id=organization_id)
    messages.success(request, gettext("Modelo criado a partir do pronto. Revise antes de usar."))
    return redirect("documents:template", organization_id=organization_id, template_id=template.pk)


IMAGES = {
    "logo": (
        gettext_lazy("Logo"),
        gettext_lazy("Aparece no cabeçalho de cada página, na posição e altura escolhidas."),
    ),
    "letterhead": (
        gettext_lazy("Papel timbrado"),
        gettext_lazy("Uma imagem do tamanho da página, impressa atrás do texto."),
    ),
}


def _image(template: DocumentTemplate, name: str) -> dict[str, Any]:
    from .storage import IMAGE_FIELDS

    title, help_text = IMAGES[name]
    return {
        "name": name,
        "title": title,
        "help": help_text,
        "present": bool(getattr(template, IMAGE_FIELDS[name][0])),
    }


def _image_rows(organization_id: Any, template: DocumentTemplate, *, locked: bool) -> list[dict[str, Any]]:
    """The two images as rows of ``action-list.html``: what is in use and the action that changes it."""
    rows = []
    for name in IMAGES:
        image = _image(template, name)
        url = reverse(
            "documents:template-image",
            kwargs={"organization_id": organization_id, "template_id": template.pk, "image": name},
        )
        rows.append(
            {
                "title": image["title"],
                "detail": gettext("Imagem enviada.") if image["present"] else gettext("Nenhuma imagem."),
                "action": None
                if locked
                else {
                    "label": gettext("Trocar") if image["present"] else gettext("Enviar"),
                    "url": url,
                    "icon": "arrow-up-tray",
                    "subject": image["title"],
                },
            }
        )
    return rows


def _preview_rows(request, organization_id: Any, template: DocumentTemplate) -> list[dict[str, Any]]:
    from skeleton.web.templatetags.skeleton_format import moment

    found = DocumentPreview.objects.filter(template=template, requester=request.user).order_by("-created_at")[:3]
    return [
        {
            "title": moment(preview.created_at),
            "detail": gettext("Fica disponível por um dia."),
            "badge": preview.state,
            "action": {
                "label": gettext("Abrir"),
                "url": reverse(
                    "documents:preview", kwargs={"organization_id": organization_id, "preview_id": preview.pk}
                ),
                "subject": gettext("a prévia"),
            },
        }
        for preview in found
    ]


def _form_page(request, organization_id, form, template, status=200):
    label = template.name if template is not None else gettext("Novo modelo")
    locked = service.locked()
    return render(
        request,
        TEMPLATES + "form.html",
        {
            "organization_id": organization_id,
            "form": form,
            "template": template,
            "locked": locked,
            "images": _image_rows(organization_id, template, locked=locked) if template is not None else (),
            "previews": _preview_rows(request, organization_id, template) if template is not None else (),
            "breadcrumbs": _crumbs(organization_id, {"label": label, "url": ""}),
        },
        status=status,
    )


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def template_create(request, organization_id):
    locked = service.locked()
    form = TemplateForm(request.POST or None, initial=_initial(None), disabled=locked)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    template = service.create_template(actor=request.user, data=form.service_data())
            except (ValidationError, ConcurrentUpdate) as error:
                status = _apply_error(form, error)
            else:
                messages.success(request, gettext("Modelo criado."))
                return redirect("documents:template", organization_id=organization_id, template_id=template.pk)
        else:
            status = 400
    return _form_page(request, organization_id, form, None, status)


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def template_detail(request, organization_id, template_id):
    template = _template(template_id)
    form = TemplateForm(request.POST or None, initial=_initial(template), disabled=service.locked(), template=template)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    service.update_template(
                        actor=request.user,
                        template_id=template.pk,
                        data=form.service_data(),
                        expected_revision=form.cleaned_data["revision"]
                        if form.cleaned_data["revision"] is not None
                        else -1,
                    )
            except DocumentTemplate.DoesNotExist:
                raise Http404 from None
            except (ValidationError, ConcurrentUpdate) as error:
                status = _apply_error(form, error)
            else:
                messages.success(request, gettext("Modelo salvo."))
                return redirect("documents:template", organization_id=organization_id, template_id=template.pk)
        else:
            status = 400
    return _form_page(request, organization_id, form, template, status)


TEXT_IMAGE_FIELDS = {"csrfmiddlewaretoken", "table", "field", "record"}


def _json_error(message: str, *, status: int, code: str) -> Any:
    from django.http import JsonResponse

    return JsonResponse({"error": {"code": code, "message": message}}, status=status)


@tenant_page()
@require_POST
@transaction.atomic
def template_text_image_upload(request, organization_id, template_id):
    """Store one image for the texts of a template (#1392) and answer ``{url, width, height, state}``.

    ``documents.manage`` (else 403), the lock open and ``?revision=`` equal to the template's (else
    409): the revision is compared, not changed, so the form the image came from still saves.
    """
    from django.http import JsonResponse

    from skeleton.common.links import template_image_path

    uploaded = request.FILES.get("file")
    if uploaded is None or set(request.FILES) != {"file"} or set(request.POST) - TEXT_IMAGE_FIELDS:
        return _json_error(gettext("Selecione uma imagem."), status=400, code="invalid")
    try:
        revision = int(request.GET.get("revision", ""))
    except ValueError:
        revision = None
    try:
        with transaction.atomic():
            image = service.upload_text_image(
                actor=request.user, template_id=template_id, stream=uploaded, expected_revision=revision
            )
    except (DocumentTemplate.DoesNotExist, Http404):
        return _json_error(gettext("Não encontrado."), status=404, code="not_found")
    except PermissionDenied:
        return _json_error(gettext("Você não pode alterar modelos de documento."), status=403, code="forbidden")
    except ConcurrentUpdate:
        return _json_error(
            gettext("O modelo mudou desde que você abriu esta página. Atualize a página e insira a imagem de novo."),
            status=409,
            code="conflict",
        )
    except ValidationError as error:
        return _json_error(" ".join(error.messages), status=400, code=getattr(error, "code", None) or "invalid")
    return JsonResponse(
        {
            "url": template_image_path(image.organization_id, image.pk),
            "width": image.width,
            "height": image.height,
            "state": "available",
        },
        status=201,
    )


@tenant_page()
@require_safe
def template_text_image(request, organization_id, image_id):
    """Show an image of a template text to the members, checked on every request (also for the ``304``)."""
    from skeleton.files.responses import DetachedInlineImage

    try:
        image = service.readable_text_image(image_id, user=request.user)
    except DocumentTemplateImage.DoesNotExist:
        raise Http404 from None
    etag = f'"{image.sha256}"'
    tags = {tag.strip() for tag in request.headers.get("If-None-Match", "").split(",")}
    return DetachedInlineImage(
        storage_key=image.storage_key,
        content_type=image.content_type,
        sha256=image.sha256,
        not_modified=etag in tags or f"W/{etag}" in tags,
    )


@tenant_page()
@require_safe
def model_text_image(request, organization_id, model_id, name):
    """An image of the texts of an app's model (#1393), for the members where the app is effective.

    The app is checked on every request (also for the ``304``): once it stops being effective, its
    images stop being served. The bytes are read from the package and checked again.
    """
    from skeleton.files.responses import DetachedInlineBytes

    from .app_templates import available_app_template, text_image_bytes

    model = available_app_template(model_id)
    found = text_image_bytes(model, name) if model is not None else None
    if model is None or found is None:
        raise Http404
    digest = next(item[4] for item in model.text_images if item[0] == name)
    etag = f'"{digest}"'
    tags = {tag.strip() for tag in request.headers.get("If-None-Match", "").split(",")}
    return DetachedInlineBytes(
        found[0], content_type=found[1], sha256=digest, not_modified=etag in tags or f"W/{etag}" in tags
    )


class DuplicateForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome da cópia"), max_length=service.NAME_MAX)


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def template_duplicate(request, organization_id, template_id):
    template = _template(template_id)
    initial = {"name": gettext("%(name)s (cópia)") % {"name": template.name}}
    form = DuplicateForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    copy = service.duplicate_template(
                        actor=request.user,
                        template_id=template.pk,
                        code=service.code_for(form.cleaned_data["name"]),
                        name=form.cleaned_data["name"],
                    )
            except (ValidationError, ConcurrentUpdate) as error:
                status = _apply_error(form, error)
            else:
                messages.success(request, gettext("Cópia criada."))
                return redirect("documents:template", organization_id=organization_id, template_id=copy.pk)
        else:
            status = 400
    return render(
        request,
        TEMPLATES + "duplicate.html",
        {
            "organization_id": organization_id,
            "form": form,
            "template": template,
            "breadcrumbs": _crumbs(
                organization_id,
                {
                    "label": template.name,
                    "url": reverse(
                        "documents:template", kwargs={"organization_id": organization_id, "template_id": template.pk}
                    ),
                },
                {"label": gettext("Duplicar"), "url": ""},
            ),
        },
        status=status,
    )


def _revision(request) -> int:
    try:
        return int(request.POST.get("revision", ""))
    except ValueError:
        return -1


ACTIONS = ("activate", "deactivate", "default", "delete")


def _describe_action(request, organization_id, template_id, action):
    if action != "delete":
        return None
    template = _template(template_id)
    detail = reverse("documents:template", kwargs={"organization_id": organization_id, "template_id": template.pk})
    return Confirmation(
        subject=template.name,
        title=gettext("Excluir modelo"),
        message=gettext("O modelo deixa de aparecer para emitir documentos. Os documentos já emitidos não mudam."),
        submit_label=gettext("Excluir modelo"),
        cancel_url=detail,
        hidden={"revision": template.revision},
        context={
            "organization_id": organization_id,
            "breadcrumbs": _crumbs(
                organization_id, {"label": template.name, "url": detail}, {"label": gettext("Excluir"), "url": ""}
            ),
        },
    )


@tenant_page(capability=DOCUMENTS_MANAGE)
@confirmation_step(_describe_action)
@require_POST
@transaction.atomic
def template_action(request, organization_id, template_id, action):
    if action not in ACTIONS:
        raise Http404
    template = _template(template_id)
    revision = _revision(request)
    done = {
        "activate": gettext("Modelo ativado."),
        "deactivate": gettext("Modelo desativado."),
        "default": gettext("Modelo definido como padrão."),
        "delete": gettext("Modelo excluído."),
    }[action]
    try:
        with transaction.atomic():
            if action in ("activate", "deactivate"):
                service.set_active(
                    actor=request.user, template_id=template.pk, active=action == "activate", expected_revision=revision
                )
            elif action == "default":
                service.set_default(actor=request.user, template_id=template.pk, expected_revision=revision)
            else:
                service.delete_template(actor=request.user, template_id=template.pk, expected_revision=revision)
    except DocumentTemplate.DoesNotExist:
        raise Http404 from None
    except ConcurrentUpdate:
        messages.error(request, str(CHANGED))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, done)
        if action == "delete":
            return redirect("documents:templates", organization_id=organization_id)
    return redirect("documents:template", organization_id=organization_id, template_id=template.pk)


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def template_image(request, organization_id, template_id, image):
    """The page of the logo or the letterhead: send one (multipart ``file``) or remove it (``remove``)."""
    if image not in IMAGES:
        raise Http404
    template = _template(template_id)
    error = ""
    status = 200
    if request.method == "POST":
        revision = _revision(request)
        try:
            with transaction.atomic():
                if "remove" in request.POST:
                    service.remove_image(
                        actor=request.user, template_id=template.pk, image=image, expected_revision=revision
                    )
                    done = gettext("Imagem removida.")
                else:
                    upload = request.FILES.get("file")
                    if upload is None:
                        raise ValidationError({image: gettext("Escolha uma imagem.")})
                    service.replace_image(
                        actor=request.user,
                        template_id=template.pk,
                        image=image,
                        upload=upload,
                        expected_revision=revision,
                    )
                    done = gettext("Imagem enviada.")
        except ConcurrentUpdate:
            error, status = str(CHANGED), 409
        except ValidationError as exc:
            error, status = " ".join(exc.messages), 400
        else:
            messages.success(request, done)
            return redirect("documents:template", organization_id=organization_id, template_id=template.pk)
    detail = reverse("documents:template", kwargs={"organization_id": organization_id, "template_id": template.pk})
    current = _image(template, image)
    return render(
        request,
        TEMPLATES + "image.html",
        {
            "organization_id": organization_id,
            "template": template,
            "image": current,
            "error": error,
            "breadcrumbs": _crumbs(
                organization_id, {"label": template.name, "url": detail}, {"label": str(current["title"]), "url": ""}
            ),
        },
        status=status,
    )


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_POST
@transaction.atomic
def template_preview(request, organization_id, template_id):
    from .jobs import request_preview

    template = _template(template_id)
    try:
        preview = request_preview(actor=request.user, template_id=template.pk)
    except DocumentTemplate.DoesNotExist:
        raise Http404 from None
    return redirect("documents:preview", organization_id=organization_id, preview_id=preview.pk)


def _preview(request, preview_id) -> DocumentPreview:
    preview = DocumentPreview.objects.select_related("template").filter(pk=preview_id, requester=request.user).first()
    if preview is None:
        raise Http404
    return preview


FAILURES = {
    "renderer_unavailable": gettext_lazy("O gerador de PDF não está instalado neste servidor."),
    "too_many_pages": gettext_lazy("O documento passou do limite de páginas."),
    "too_large": gettext_lazy("O PDF passou do tamanho máximo."),
    "image_unavailable": gettext_lazy(
        "Uma imagem do texto não está mais disponível neste registro. Insira a imagem de novo e emita outro documento."
    ),
    "too_many_images": gettext_lazy("O texto passou do limite de imagens de um documento."),
    "images_too_large": gettext_lazy("As imagens do texto passaram do tamanho máximo de um documento."),
    "forbidden": gettext_lazy("Você não pode mais ver este modelo."),
}


def failure_message(code: str) -> str:
    return str(FAILURES.get(code) or gettext("Não foi possível gerar o PDF (%(code)s).") % {"code": code})


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_safe
def preview_page(request, organization_id, preview_id):
    preview = _preview(request, preview_id)
    return render(
        request,
        TEMPLATES + "preview.html",
        {
            "organization_id": organization_id,
            "preview": preview,
            "failure": failure_message(preview.error_code) if preview.state == preview.State.FAILED else "",
            "breadcrumbs": _crumbs(
                organization_id,
                {
                    "label": preview.template.name,
                    "url": reverse(
                        "documents:template",
                        kwargs={"organization_id": organization_id, "template_id": preview.template_id},
                    ),
                },
                {"label": gettext("Prévia"), "url": ""},
            ),
        },
    )


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_safe
def preview_status(request, organization_id, preview_id):
    from skeleton.web.fragments import operation_status_response

    preview = _preview(request, preview_id)
    page = reverse("documents:preview", kwargs={"organization_id": organization_id, "preview_id": preview.pk})
    if preview.state == preview.State.AVAILABLE:
        return operation_status_response("done", gettext("Prévia pronta."), page)
    if preview.state == preview.State.FAILED:
        return operation_status_response("failed", failure_message(preview.error_code), page)
    return operation_status_response("pending", gettext("Gerando a prévia…"))


@tenant_page(capability=DOCUMENTS_MANAGE)
@require_safe
def preview_download(request, organization_id, preview_id):
    from skeleton.files.responses import DetachedFileResponse

    preview = _preview(request, preview_id)
    if preview.state != preview.State.AVAILABLE or not preview.file_key:
        raise Http404
    return DetachedFileResponse(
        storage_key=preview.file_key, filename=f"previa-{preview.template.code}.pdf", content_type="application/pdf"
    )


# Issued documents (#1186): authorization derives from the target on every request.

DOCUMENT_FAILURES = {
    **FAILURES,
    "forbidden": gettext_lazy("Você não tem mais acesso ao registro deste documento."),
    "quota_exceeded": gettext_lazy("O espaço de armazenamento da organização acabou."),
    "storage": gettext_lazy("Não foi possível guardar o PDF."),
    "internal": gettext_lazy("Ocorreu um erro ao gerar o PDF."),
}


def document_failure(code: str) -> str:
    return str(DOCUMENT_FAILURES.get(code) or gettext("Não foi possível gerar o PDF (%(code)s).") % {"code": code})


def _document(request, document_id):
    from .services import readable_document

    return readable_document(document_id, user=request.user)


@tenant_page()
@require_safe
def document_page(request, organization_id, document_id):
    from .services import document_spec, readable_target

    document = _document(request, document_id)
    spec = document_spec(document.target_table.model_label)
    if spec.access_parent is None:
        # An exposed table: the way back is the record's page.
        record = readable_target(spec, document.target_sysid, user=request.user)
        breadcrumbs = _record_crumbs(organization_id, spec, record, document.title)
    else:
        # A derived table has no page of the core: the app shows its rows.
        breadcrumbs = [{"label": gettext("Documentos"), "url": ""}, {"label": document.title, "url": ""}]
    return render(
        request,
        "skeleton/documents/document.html",
        {
            "organization_id": organization_id,
            "document": document,
            "failure": document_failure(document.error_code) if document.state == document.State.FAILED else "",
            "breadcrumbs": breadcrumbs,
            "origin": _origin(document, user=request.user),
        },
    )


def _origin(document, *, user) -> str:
    """Which model the document came from and who issued it, in one line."""
    from skeleton.web.people import people_labels

    from .app_templates import app_document_templates

    model = document.template or app_document_templates().get(document.template_code)
    parts = [str(model.name)] if model is not None else []
    person = people_labels([document.requested_by_id], actor=user).get(str(document.requested_by_id))
    if person:
        parts.append(gettext("emitido por %(person)s") % {"person": person})
    return " · ".join(parts)


@tenant_page()
@require_safe
def document_status(request, organization_id, document_id):
    from skeleton.web.fragments import operation_status_response

    document = _document(request, document_id)
    page = reverse("documents:document", kwargs={"organization_id": organization_id, "document_id": document.pk})
    if document.state == document.State.AVAILABLE:
        return operation_status_response("done", gettext("Documento pronto."), page)
    if document.state == document.State.FAILED:
        return operation_status_response("failed", document_failure(document.error_code), page)
    if document.state == document.State.RENDERING:
        return operation_status_response("running", gettext("Gerando o PDF…"))
    return operation_status_response("pending", gettext("Preparando o PDF…"))


@tenant_page()
@require_safe
def document_download(request, organization_id, document_id):
    from skeleton.files.responses import DetachedFileResponse

    from .services import download_filename

    document = _document(request, document_id)
    if document.state != document.State.AVAILABLE or not document.storage_key:
        raise Http404
    return DetachedFileResponse(
        storage_key=document.storage_key, filename=download_filename(document), content_type="application/pdf"
    )


@portal_page
@require_safe
def portal_download(request, organization_id, document_id):
    """A document for an external person (#1445): the table's external reader decides, on every request.

    The download is recorded in the security log with the document's ``sysid`` only (the person and
    the organization come from the context): never its title, number, values or bytes.
    """
    from skeleton.common.logging import security_event
    from skeleton.files.responses import DetachedFileResponse

    from .services import download_filename, external_document

    document = external_document(document_id, user=request.user)
    security_event("documents.portal_download", target_sysid=str(document.pk), outcome="success")
    return DetachedFileResponse(
        storage_key=document.storage_key, filename=download_filename(document), content_type="application/pdf"
    )


# Documents of a record (#1188): the panel of the record's page and the page to issue one.
PANEL_ROWS = 10


def _record_url(organization_id: Any, spec: Any, record: Any) -> str:
    return reverse(
        "web:record",
        kwargs={"organization_id": organization_id, "table_key": spec.model._meta.label_lower, "sysid": record.pk},
    )


def _record_crumbs(organization_id: Any, spec: Any, record: Any, label: str = "") -> list[dict[str, str]]:
    from skeleton.web.presentation import safe_record_label
    from skeleton.web.views import record_breadcrumbs

    return [
        *record_breadcrumbs(spec, organization_id),
        {"label": safe_record_label(record, spec), "url": _record_url(organization_id, spec, record)},
        *([{"label": label, "url": ""}] if label else []),
    ]


@tenant_page()
@require_safe
def record_panel(request, organization_id, table_key, sysid):
    """The record's documents, for the deferred region of its page (#1188)."""
    from skeleton.web.fragments import render_fragment
    from skeleton.web.presentation import safe_record_label

    from .services import can_issue, document_spec, documents_for, readable_target

    spec = document_spec(table_key)
    record = readable_target(spec, sysid, user=request.user)
    rows = list(documents_for(spec, record.pk, user=request.user)[: PANEL_ROWS + 1])
    return render_fragment(
        request,
        "skeleton/documents/panel.html",
        {
            "organization_id": organization_id,
            "table_key": spec.model._meta.label_lower,
            "record": record,
            "rows": rows[:PANEL_ROWS],
            "more": len(rows) > PANEL_ROWS,
            "can_issue": can_issue(spec, record, user=request.user),
            "breadcrumbs": _record_crumbs(organization_id, spec, record),
        },
        title=gettext("Documentos de %(record)s") % {"record": safe_record_label(record, spec)},
        back_url=_record_url(organization_id, spec, record),
    )


class IssueForm(forms.Form):
    """What a person types to issue a document; the template comes from the choice before."""

    title = forms.CharField(label=gettext_lazy("Título"), max_length=200)
    number = forms.CharField(
        label=gettext_lazy("Número"),
        max_length=60,
        required=False,
        help_text=gettext_lazy("Sai no lugar de {numero}."),
    )
    body_markdown = forms.CharField(
        label=gettext_lazy("Texto"),
        help_text=gettext_lazy("Formate com a barra do editor. Marcadores entre chaves, como {titulo}."),
    )
    template = forms.CharField(widget=forms.HiddenInput, max_length=120)
    sections = ((None, (("title", 8), ("number", 4), "body_markdown")),)

    def __init__(self, *args: Any, images: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        from skeleton.web.markdown_widget import MarkdownTextarea

        from .rendering import BODY_FEATURES

        # The text takes the images of the record (#1391), sent with the record's own upload context.
        self.fields["body_markdown"].widget = MarkdownTextarea(features=BODY_FEATURES, images=images)


def _record_upload(spec: Any, record: Any, user: Any) -> Any:
    """Where the issue's editor sends images: the first formatted text field of the record that takes them."""
    policy = getattr(spec, "attachments", None)
    if policy is None or not policy.image_fields:
        return None
    from skeleton.files.inline_images import upload_context

    return upload_context(spec, policy.image_fields[0], user=user, record=record)


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def issue_page(request, organization_id, table_key, sysid):
    """Choose a template, then write the title and the text; the POST queues the PDF (#1188).

    The template is chosen first, by links (``?template=``), because the text starts as its body.
    """
    from skeleton.web.presentation import safe_record_label

    from .services import document_spec, issuable_target, issue, offered_templates

    spec = document_spec(table_key)
    record = issuable_target(spec, sysid, user=request.user)
    offered = offered_templates(spec)
    code = request.POST.get("template") if request.method == "POST" else request.GET.get("template")
    if code is None and len(offered) == 1:
        code = offered[0].code
    chosen = next((item for item in offered if item.code == code), None)
    context = {
        "organization_id": organization_id,
        "table_key": spec.model._meta.label_lower,
        "record": record,
        "offered": offered,
        "chosen": chosen,
        "record_label": safe_record_label(record, spec),
        "record_url": _record_url(organization_id, spec, record),
        "breadcrumbs": _record_crumbs(organization_id, spec, record, gettext("Emitir documento")),
    }
    if chosen is None:
        return render(request, "skeleton/documents/issue.html", context, status=400 if code else 200)
    form = IssueForm(
        request.POST or None,
        initial={"template": chosen.code, "title": chosen.name, "body_markdown": chosen.body_markdown},
        images=_record_upload(spec, record, request.user),
    )
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    document = issue(
                        actor=request.user,
                        table_key=spec.model._meta.label_lower,
                        record_sysid=record.pk,
                        template=chosen.code,
                        title=data["title"],
                        number=data["number"],
                        body_markdown=data["body_markdown"],
                    )
            except ValidationError as error:
                status = _apply_error(form, error)
            else:
                messages.success(request, gettext("O PDF fica pronto em instantes."))
                return redirect("documents:document", organization_id=organization_id, document_id=document.pk)
        else:
            status = 400
    return render(request, "skeleton/documents/issue.html", {**context, "form": form}, status=status)
