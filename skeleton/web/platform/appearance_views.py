"""``/platform/appearance/``: the brand and the themes of the instance (#599).

Explicit views over ``skeleton.appearance.services`` and ``skeleton.appearance.images``, not a
generic editor of global records. Only the full platform administrator enters (``platform_page``
without a delegated capability, with MFA); every change also needs CSRF and a recent
authentication, carries the revision it read (an old one answers 409) and accepts only its own
POST fields (anything else is 400). Each write logs a ``security_event`` without values.

These pages load the theme in safe mode (``/brand/theme.css?safe=1``, tokens only): a free CSS
that hides the interface never locks the administrator out. Only the preview of a candidate
theme loads its full CSS, from ``…/preview.css``, never cached publicly.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.appearance.package_format import canonical_font
from skeleton.common.logging import security_event
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.form_widgets import ChoiceCards, show_when
from skeleton.web.views import form_error

from .guards import platform_page

__all__ = [
    "appearance",
    "appearance_activate",
    "appearance_app_preview",
    "appearance_app_preview_css",
    "appearance_app_preview_font",
    "appearance_app_preview_image",
    "appearance_brand",
    "appearance_home",
    "appearance_builtin_export",
    "appearance_builtin_preview",
    "appearance_builtin_preview_css",
    "appearance_image",
    "appearance_landing_preview",
    "appearance_landing_remove",
    "appearance_landings",
    "appearance_package_install",
    "appearance_theme",
    "appearance_theme_create",
    "appearance_theme_delete",
    "appearance_theme_export",
    "appearance_theme_preview",
    "appearance_theme_preview_css",
    "appearance_theme_preview_font",
    "appearance_theme_preview_image",
]

CSRF = "csrfmiddlewaretoken"
RADIUS_CHOICES = (
    ("default", gettext_lazy("Padrão")),
    ("sharp", gettext_lazy("Reto")),
    ("round", gettext_lazy("Arredondado")),
)
FONT_CHOICES = (
    ("default", gettext_lazy("IBM Plex Sans (padrão)")),
    ("system", gettext_lazy("Fonte do sistema")),
    ("serif", gettext_lazy("Serifada do sistema")),
)
IMAGE_KINDS = {
    "logo": gettext_lazy("Logo"),
    "logo_dark": gettext_lazy("Logo para o modo escuro"),
    "icon": gettext_lazy("Ícone"),
}
LOGO_ACCEPT = "image/png,image/jpeg,image/webp"
IMAGE_HELP = {
    "logo": gettext_lazy("PNG, JPEG ou WebP, até 512 KB. Aparece no cabeçalho e nos e-mails sem organização."),
    "logo_dark": gettext_lazy("PNG, JPEG ou WebP, até 512 KB. Usado no modo escuro, junto com o logo."),
    "icon": gettext_lazy("PNG quadrado de 512 × 512 pixels, até 256 KB. Vira o favicon."),
}


class BrandForm(forms.Form):
    product_name = forms.CharField(
        label=gettext_lazy("Nome do produto"),
        required=False,
        max_length=60,
        help_text=gettext_lazy("Aparece no título, no cabeçalho e no rodapé. Vazio mostra “Skeleton”."),
    )
    footer_text = forms.CharField(
        label=gettext_lazy("Texto do rodapé"), required=False, max_length=160, help_text=gettext_lazy("Uma linha.")
    )
    logo = forms.FileField(
        label=IMAGE_KINDS["logo"], required=False, widget=forms.FileInput(attrs={"accept": LOGO_ACCEPT})
    )
    logo_dark = forms.FileField(
        label=IMAGE_KINDS["logo_dark"], required=False, widget=forms.FileInput(attrs={"accept": LOGO_ACCEPT})
    )
    icon = forms.FileField(
        label=IMAGE_KINDS["icon"], required=False, widget=forms.FileInput(attrs={"accept": "image/png"})
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)


DEFAULT_PICKER = "#1d4ed8"  # Where the color picker starts when the theme keeps the core's color.


class ThemeForm(forms.Form):
    """A theme (#958): the color from a picker, corners and font as radio cards, the CSS with a counter.

    A color input always sends a color, so "keep the core's color" is its own choice
    (``custom_color``); without it the theme stores no color, as an empty field did before.
    """

    sections = (
        (gettext_lazy("Tema"), ("name", "custom_color", "brand_color", "radius", "font")),
        (gettext_lazy("CSS personalizado"), ("custom_css",)),
    )

    name = forms.CharField(label=gettext_lazy("Nome"), max_length=80)
    custom_color = forms.BooleanField(
        label=gettext_lazy("Usar uma cor própria"),
        required=False,
        help_text=gettext_lazy("Desmarcado, o tema mantém a cor do núcleo."),
    )
    brand_color = show_when(
        forms.CharField(
            label=gettext_lazy("Cor da marca"),
            required=False,
            max_length=7,
            widget=forms.TextInput(attrs={"type": "color", "autocomplete": "off"}),
            help_text=gettext_lazy("Só com cor própria: contraste de pelo menos 4,5:1 com o branco."),
        ),
        "custom_color",
        "on",
    )
    radius = forms.ChoiceField(
        label=gettext_lazy("Cantos"),
        choices=RADIUS_CHOICES,
        widget=ChoiceCards(
            descriptions={
                "default": gettext_lazy("Levemente arredondados, como o núcleo."),
                "sharp": gettext_lazy("Cantos retos, aspecto mais sóbrio."),
                "round": gettext_lazy("Bem arredondados, aspecto mais leve."),
            },
            icons={"default": "window", "sharp": "rectangle-stack", "round": "cube"},
        ),
    )
    font = forms.ChoiceField(
        label=gettext_lazy("Fonte"),
        choices=FONT_CHOICES,
        widget=ChoiceCards(
            descriptions={
                "default": gettext_lazy("A fonte da interface, servida pela instância."),
                "system": gettext_lazy("A fonte sem serifa do aparelho de cada pessoa."),
                "serif": gettext_lazy("Uma fonte serifada do aparelho, para um tom editorial."),
            },
            icons={"default": "document", "system": "computer", "serif": "book-open"},
        ),
    )
    custom_css = forms.CharField(
        label=gettext_lazy("CSS personalizado"),
        required=False,
        strip=False,
        max_length=32 * 1024,
        widget=forms.Textarea(attrs={"rows": 10, "spellcheck": "false", "autocomplete": "off", "class": "font-mono"}),
        help_text=gettext_lazy(
            "Até 32 KB, aplicado depois dos tokens do tema. Não são aceitos @import, url(), image-set(), "
            "expression(), javascript:, behavior, -moz-binding, nem o caractere <. "
            "As páginas de aparência nunca carregam este CSS."
        ),
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0, required=False)


def _unknown_fields(request, allowed: set[str], files: set[str] = frozenset()) -> bool:
    return bool(set(request.POST) - allowed - {CSRF} or set(request.FILES) - set(files))


def _log(event: str, request, reason: str) -> None:
    security_event(event, reason_code=reason, source=f"platform:{request.user.pk}")


def package_summary(theme):
    """What a package theme brings, for the remove confirmation and the preview (#637)."""
    if theme is None or theme.source != "package":
        return None
    manifest = theme.package_manifest or {}
    files = theme.package_files or {}
    kinds = {"logo": gettext("logo"), "logo_dark": gettext("logo escuro"), "icon": gettext("ícone")}
    return {
        "id": theme.package_id,
        "version": theme.package_version,
        "publisher": manifest.get("publisher", ""),
        "description": manifest.get("description", ""),
        "compatibility": (manifest.get("compatibility") or {}).get("skeleton", ""),
        "images": ", ".join(str(label) for kind, label in kinds.items() if kind in files) or gettext("nenhuma"),
        "fonts": len(files.get("fonts", []) or []),
        "css_bytes": len((theme.custom_css or "").encode()),
        "product_name": theme.product_name,
        "footer_text": theme.footer_text,
        "digest": theme.package_digest[:12],
    }


def _views(current):
    """The two views of Aparência (#1492): the list of themes, and the brand with its images."""
    return [
        {"label": gettext("Temas"), "url": reverse("platform:appearance"), "current": current == "themes"},
        {
            "label": gettext("Marca e imagens"),
            "url": reverse("platform:appearance-brand"),
            "current": current == "brand",
        },
    ]


def _theme_rows(brand):
    """Every theme in one list: the core's, the ready ones, the instance's and the apps'.

    A theme is activated on its preview, after being seen; only the core's, without one, is
    activated here, which is also the way back from a theme that hides the interface.
    """
    from skeleton.appearance.app_themes import app_themes
    from skeleton.appearance.services import list_themes
    from skeleton.appearance.themes import BUILTIN_THEMES

    active_builtin = brand.builtin_theme if brand else ""
    active_theme = brand.active_theme_id if brand else None
    active_app = brand.app_theme if brand else ""
    rows = [
        {
            "name": values.name,
            "color": values.brand_color,
            "origin": gettext("Pronto"),
            "active": slug == active_builtin,
            "preview_url": reverse("platform:appearance-builtin-preview", args=[slug]),
            "export_url": reverse("platform:appearance-builtin-export", args=[slug]),
        }
        for slug, values in BUILTIN_THEMES.items()
        if values.brand_color
    ]
    for theme in list_themes():
        package, active = theme.source == "package", theme.pk == active_theme
        rows.append(
            {
                "name": theme.name,
                "color": theme.brand_color,
                "origin": gettext("Pacote %(version)s") % {"version": theme.package_version}
                if package
                else gettext("Personalizado"),
                "origin_code": theme.package_id if package else "",
                "active": active,
                "preview_url": reverse("platform:appearance-theme-preview", args=[theme.pk]),
                "export_url": reverse("platform:appearance-theme-export", args=[theme.pk]),
                "edit_url": None if package else reverse("platform:appearance-theme", args=[theme.pk]),
                "delete_url": None if active else reverse("platform:appearance-theme-delete", args=[theme.pk]),
                "delete_label": gettext("Remover pacote") if package else gettext("Excluir tema"),
            }
        )
    for key, theme in sorted(app_themes().items(), key=lambda item: (item[1].app_name, item[1].package.name)):
        rows.append(
            {
                "name": theme.package.name,
                "color": theme.package.brand_color,
                "origin": f"{theme.app_name} {theme.app_version}",
                "origin_note": gettext("Sai da lista quando o aplicativo for desinstalado."),
                "active": key == active_app,
                "preview_url": _app_url("preview", theme),
            }
        )
    core_active = not active_builtin and not active_theme and not any(row["active"] for row in rows)
    core = {
        "name": gettext("Cobalto e Ardósia"),
        "origin": gettext("Núcleo"),
        "active": core_active,
        "activate": not core_active,
    }
    return [core, *rows]


def _page(request, *, activate_error="", status=200):
    from skeleton.appearance.app_themes import orphan_app_theme
    from skeleton.appearance.services import current_brand, revision_of

    brand = current_brand()
    return render(
        request,
        "skeleton/web/platform/appearance/index.html",
        {
            "platform_section": "appearance",
            "views": _views("themes"),
            "revision": revision_of(brand),
            "themes": _theme_rows(brand),
            "orphan_app": orphan_app_theme(),
            "activate_error": activate_error,
        },
        status=status,
    )


def _brand_page(request, *, form=None, status=200):
    from skeleton.appearance.landings import get_landing
    from skeleton.appearance.pages import current_home_page
    from skeleton.appearance.services import current_brand, revision_of

    brand = current_brand()
    if form is None:
        form = BrandForm(
            initial={
                "product_name": brand.product_name if brand else "",
                "footer_text": brand.footer_text if brand else "",
                "revision": revision_of(brand),
            }
        )
    images = [
        {
            "kind": kind,
            "label": IMAGE_KINDS[kind],
            "field": form[kind],
            "help": IMAGE_HELP[kind],
            "present": bool(brand and getattr(brand, f"{kind}_key")),
            "url": reverse(f"web:brand-{kind.replace('_', '-')}"),
            "version": (getattr(brand, f"{kind}_key") or "")[-12:] if brand else "",
        }
        for kind in IMAGE_KINDS
    ]
    home = current_home_page()
    landing = get_landing(home.landing["key"], "platform") if home.landing is not None else None
    return render(
        request,
        "skeleton/web/platform/appearance/brand.html",
        {
            "platform_section": "appearance",
            "views": _views("brand"),
            "form": form,
            "images": images,
            "home_page": {
                "published": home.published,
                "blocks": len(home.blocks),
                "landing": landing.name if landing is not None else "",
            },
        },
        status=status,
    )


@platform_page
@require_safe
def appearance(request):
    return _page(request)


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_brand(request):
    """The name, the footer and the images of the instance, saved together (#1492)."""
    from skeleton.appearance.images import save_brand

    if request.method != "POST":
        return _brand_page(request)
    if _unknown_fields(request, {"product_name", "footer_text", "revision"}, set(IMAGE_KINDS)):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = BrandForm(request.POST, request.FILES)
    if not form.is_valid():
        return _brand_page(request, form=form, status=400)
    data = form.cleaned_data
    images = {kind: data[kind] for kind in IMAGE_KINDS if data.get(kind)}
    try:
        save_brand(
            actor=request.user,
            data={"product_name": data["product_name"], "footer_text": data["footer_text"]},
            images=images,
            expected_revision=data["revision"],
        )
    except ValidationError as error:
        return _brand_page(request, form=form, status=form_error(form, error))
    _log("appearance.brand_changed", request, "brand")
    for kind in images:
        _log("appearance.image_changed", request, f"{kind}:upload")
    messages.success(request, gettext("Marca da instância salva."))
    return redirect("platform:appearance-brand")


def _describe_image_remove(request, kind):
    """``?action=remove`` confirms it: the removed image is gone; only a new upload brings one back."""
    from skeleton.appearance.services import current_brand, revision_of

    if kind not in IMAGE_KINDS or request.GET.get("action") != "remove":
        raise Http404
    brand = current_brand()
    if not (brand and getattr(brand, f"{kind}_key")):
        raise Http404
    return Confirmation(
        title=gettext("Remover imagem"),
        subject=IMAGE_KINDS[kind],
        message=gettext(
            "A imagem é apagada e as páginas voltam a mostrar a do tema ou a do núcleo. Para tê-la de novo, envie "
            "o arquivo outra vez."
        ),
        submit_label=gettext("Remover imagem"),
        cancel_url=reverse("platform:appearance-brand"),
        eyebrow=gettext("Aparência"),
        hidden={"action": "remove", "revision": revision_of(brand)},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "appearance"},
    )


@platform_page
@confirmation_step(_describe_image_remove)
@require_POST
@recent_authentication_required
def appearance_image(request, kind):
    from skeleton.appearance.images import remove_image, replace_image

    if kind not in IMAGE_KINDS:
        raise Http404
    if _unknown_fields(request, {"action", "revision"}, {"image"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    action = request.POST.get("action")
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1
    try:
        if action == "upload" and "image" in request.FILES:
            replace_image(actor=request.user, kind=kind, upload=request.FILES["image"], expected_revision=revision)
        elif action == "remove":
            remove_image(actor=request.user, kind=kind, expected_revision=revision)
        else:
            raise ValidationError({kind: gettext("Escolha um arquivo de imagem.")})
    except ValidationError as error:
        from skeleton.appearance.services import current_brand, revision_of
        from skeleton.web.forms import validation_messages

        brand = current_brand()
        form = BrandForm(
            {
                "product_name": brand.product_name if brand else "",
                "footer_text": brand.footer_text if brand else "",
                "revision": revision_of(brand),
            }
        )
        form.is_valid()
        form.add_error(kind, validation_messages(error))
        return _brand_page(request, form=form, status=400)
    _log("appearance.image_changed", request, f"{kind}:{action}")
    messages.success(request, gettext("Imagem removida.") if action == "remove" else gettext("Imagem atualizada."))
    return redirect("platform:appearance-brand")


@platform_page
@require_POST
@recent_authentication_required
def appearance_activate(request):
    from skeleton.appearance.services import activate_theme

    if _unknown_fields(request, {"builtin", "theme", "app_theme", "revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1
    builtin = request.POST.get("builtin", "")
    theme = request.POST.get("theme") or None
    app_theme = request.POST.get("app_theme", "")
    try:
        activate_theme(
            actor=request.user, builtin=builtin, theme_id=theme, app_theme=app_theme, expected_revision=revision
        )
    except ValidationError as error:
        from skeleton.web.forms import validation_messages

        detail = " ".join(validation_messages(error))
        return _page(request, activate_error=detail, status=400)
    kind = "builtin" if builtin else ("theme" if theme else ("app" if app_theme else "core"))
    _log("appearance.theme_activated", request, kind)
    messages.success(request, gettext("Tema ativado. As páginas passam a usá-lo em até 5 segundos."))
    return redirect("platform:appearance")


PACKAGE_MESSAGES = {
    "installed": gettext_lazy("Pacote %(name)s %(version)s instalado. Pré-visualize e ative quando quiser."),
    "updated": gettext_lazy("Pacote %(name)s atualizado de %(previous)s para %(version)s."),
    "unchanged": gettext_lazy("Este pacote já está instalado; nada mudou."),
}


def _package_page(request, error="", *, status=200):
    context = {"platform_section": "appearance", "package_error": error}
    return render(request, "skeleton/web/platform/appearance/package.html", context, status=status)


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_package_install(request):
    """Install, update or recognize a theme package sent as a .zip (#637); never activates it."""
    if request.method != "POST":
        return _package_page(request)
    from skeleton.appearance.package_format import MAX_ARCHIVE_BYTES
    from skeleton.appearance.packages import install_theme_package
    from skeleton.appearance.services import current_brand

    if _unknown_fields(request, set(), {"package"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    upload = request.FILES.get("package")
    if upload is None:
        return _package_page(request, gettext("Escolha um arquivo .zip de pacote de tema."), status=400)
    if upload.size > MAX_ARCHIVE_BYTES:
        _log("appearance.package_rejected", request, "too_large")
        return _package_page(request, gettext("O pacote pode ter até 4 MiB."), status=400)
    try:
        result = install_theme_package(actor=request.user, data=upload.read())
    except ValidationError as error:
        items = error.error_dict.get("package", []) if hasattr(error, "error_dict") else error.error_list
        code = next((item.code for item in items if item.code), "invalid")
        _log("appearance.package_rejected", request, str(code))
        detail = " ".join(message for item in items for message in item.messages)
        return _package_page(request, detail, status=400)
    theme = result.theme
    if result.outcome != "unchanged":
        _log(f"appearance.package_{result.outcome}", request, "package")
    message = str(PACKAGE_MESSAGES[result.outcome]) % {
        "name": theme.name,
        "version": theme.package_version,
        "previous": result.previous_version,
    }
    brand = current_brand()
    if result.outcome == "updated" and brand is not None and brand.active_theme_id == theme.pk:
        message += " " + gettext("É o tema ativo: a mudança já vale para todas as páginas.")
    messages.success(request, message)
    return redirect("platform:appearance")


def _theme_form_page(request, form, *, theme=None, status=200):
    title = gettext("Editar tema") if theme is not None else gettext("Novo tema")
    return render(
        request,
        "skeleton/web/platform/appearance/theme_form.html",
        {
            "platform_section": "appearance",
            "form": form,
            "title": title,
            "theme": theme,
            "cancel_url": reverse("platform:appearance"),
        },
        status=status,
    )


def _theme_data(form) -> dict[str, str]:
    data = form.cleaned_data
    values = {name: data[name] for name in ("name", "brand_color", "radius", "font", "custom_css")}
    if not data.get("custom_color"):
        values["brand_color"] = ""
    return values


def _theme_initial(values):
    color = values.get("brand_color") or ""
    return {**values, "custom_color": bool(color), "brand_color": color or DEFAULT_PICKER}


THEME_POST = {"name", "custom_color", "brand_color", "radius", "font", "custom_css", "revision"}


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_theme_create(request):
    from skeleton.appearance.services import create_theme

    if request.method != "POST":
        return _theme_form_page(request, ThemeForm(initial=_theme_initial({"radius": "default", "font": "default"})))
    if _unknown_fields(request, THEME_POST):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = ThemeForm(request.POST)
    if not form.is_valid():
        return _theme_form_page(request, form, status=400)
    try:
        create_theme(actor=request.user, data=_theme_data(form))
    except ValidationError as error:
        return _theme_form_page(request, form, status=form_error(form, error))
    _log("appearance.theme_changed", request, "create")
    messages.success(request, gettext("Tema criado. Pré-visualize e ative quando quiser."))
    return redirect("platform:appearance")


def _theme_or_404(sysid):
    from skeleton.appearance.services import get_theme

    theme = get_theme(sysid)
    if theme is None:
        raise Http404
    return theme


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_theme(request, sysid):
    from skeleton.appearance.services import update_theme

    theme = _theme_or_404(sysid)
    if theme.source == "package":
        raise Http404  # A package theme is changed by sending a newer version (#637).
    if request.method != "POST":
        initial = {name: getattr(theme, name) for name in ("name", "brand_color", "radius", "font", "custom_css")}
        initial["font"] = canonical_font(initial["font"])  # A theme saved before #690 shows the default.
        form = ThemeForm(initial={**_theme_initial(initial), "revision": theme.revision})
        return _theme_form_page(request, form, theme=theme)
    if _unknown_fields(request, THEME_POST):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = ThemeForm(request.POST)
    if not form.is_valid():
        return _theme_form_page(request, form, theme=theme, status=400)
    revision = form.cleaned_data.get("revision")
    try:
        update_theme(
            actor=request.user,
            theme_id=theme.pk,
            data=_theme_data(form),
            expected_revision=revision if revision is not None else -1,
        )
    except ValidationError as error:
        return _theme_form_page(request, form, theme=theme, status=form_error(form, error))
    _log("appearance.theme_changed", request, "update")
    messages.success(request, gettext("Tema salvo."))
    return redirect("platform:appearance")


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_theme_delete(request, sysid):
    from skeleton.appearance.services import delete_theme

    theme = _theme_or_404(sysid)
    package = package_summary(theme)
    if package:
        message = gettext(
            "O tema sai do catálogo (%(id)s %(version)s). A remoção é lógica e fica na auditoria; os arquivos "
            "do pacote são apagados depois da carência. Para voltar, envie o pacote de novo."
        ) % {"id": package["id"], "version": package["version"]}
    else:
        message = gettext("O tema sai do catálogo. A exclusão é lógica e fica na auditoria.")
    context = {
        "platform_section": "appearance",
        "eyebrow": gettext("Aparência"),
        "title": gettext("Remover pacote de tema") if package else gettext("Excluir tema"),
        "subject_label": theme.name,
        "message": message,
        "submit_label": gettext("Remover pacote") if package else gettext("Excluir tema"),
        "cancel_url": reverse("platform:appearance"),
        "form": _RevisionForm(initial={"revision": theme.revision}),
    }
    if request.method != "POST":
        return render(request, "skeleton/web/platform/confirm.html", context)
    if _unknown_fields(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1
    try:
        delete_theme(actor=request.user, theme_id=theme.pk, expected_revision=revision)
    except ValidationError as error:
        from skeleton.web.forms import validation_messages

        context["error"] = " ".join(validation_messages(error))
        return render(request, "skeleton/web/platform/confirm.html", context, status=400)
    if package:
        _log("appearance.package_removed", request, "package")
        messages.success(request, gettext("Pacote de tema removido."))
        return redirect("platform:appearance")
    _log("appearance.theme_changed", request, "delete")
    messages.success(request, gettext("Tema excluído."))
    return redirect("platform:appearance")


class _RevisionForm(forms.Form):
    revision = forms.IntegerField(widget=forms.HiddenInput)


def _activation(field, value):
    """What the preview sends to activate the theme it shows (#1492), under the same CAS as the list."""
    from skeleton.appearance.services import current_brand, revision_of

    brand = current_brand()
    current = {
        "builtin": brand.builtin_theme if brand else "",
        "theme": str(brand.active_theme_id or "") if brand else "",
        "app_theme": brand.app_theme if brand else "",
    }[field]
    return {"field": field, "value": value, "revision": revision_of(brand), "active": current == value}


def _preview_page(request, *, name, css_url, activation, theme=None):
    context = {"platform_section": "appearance", "theme_name": name, "preview_css_url": css_url}
    context["activation"] = activation
    context["package"] = package_summary(theme)
    if theme is not None:
        from skeleton.appearance.assets import package_assets

        kinds = {ref.name for ref in package_assets(theme)}
        for kind in ("logo", "logo_dark"):
            if kind in kinds and "logo" in kinds:
                url = reverse("platform:appearance-theme-preview-image", kwargs={"sysid": theme.pk, "kind": kind})
                context[f"preview_{kind}_url"] = f"{url}?r={theme.revision}"
    return render(request, "skeleton/web/platform/appearance/preview.html", context)


def _builtin_or_404(slug):
    from skeleton.appearance.themes import BUILTIN_THEMES

    if slug not in BUILTIN_THEMES:
        raise Http404
    return BUILTIN_THEMES[slug]


def _theme_values(theme):
    """The candidate theme with its fonts served by the preview route (never cached publicly)."""
    from skeleton.appearance.assets import package_theme_values

    def font_url(ref):
        url = reverse("platform:appearance-theme-preview-font", kwargs={"sysid": theme.pk, "name": ref.name})
        return f"{url}?v={ref.version}"

    return package_theme_values(theme, font_url=font_url)


@platform_page
@require_safe
def appearance_theme_preview(request, sysid):
    theme = _theme_or_404(sysid)
    url = reverse("platform:appearance-theme-preview-css", kwargs={"sysid": theme.pk}) + f"?r={theme.revision}"
    return _preview_page(
        request, name=theme.name, css_url=url, activation=_activation("theme", str(theme.pk)), theme=theme
    )


@platform_page
@require_safe
def appearance_builtin_preview(request, slug):
    values = _builtin_or_404(slug)
    return _preview_page(
        request,
        name=values.name,
        css_url=reverse("platform:appearance-builtin-preview-css", args=[slug]),
        activation=_activation("builtin", slug),
    )


def _preview_css(request, values):
    from skeleton.appearance.themes import theme_css, theme_digest
    from skeleton.web.brand_views import stylesheet_response

    css = theme_css(values)
    return stylesheet_response(request, css, theme_digest(css), cache_control="private, no-store")


@platform_page
@require_safe
def appearance_theme_preview_css(request, sysid):
    return _preview_css(request, _theme_values(_theme_or_404(sysid)))


@platform_page
@require_safe
def appearance_builtin_preview_css(request, slug):
    return _preview_css(request, _builtin_or_404(slug))


def _preview_asset(request, sysid, name):
    from skeleton.appearance.assets import open_asset, package_assets
    from skeleton.web.brand_views import asset_response

    theme = _theme_or_404(sysid)
    ref = next((item for item in package_assets(theme) if item.name == name), None)
    if ref is None:
        raise Http404
    return asset_response(request, open_asset(ref), ref.mime, ref.version, cache_control="private, no-store")


@platform_page
@require_safe
def appearance_theme_preview_font(request, sysid, name):
    """A font of a candidate package theme, only for the administrator (#636)."""
    from skeleton.web.brand_views import FONT_NAME

    if not FONT_NAME.fullmatch(name):
        raise Http404
    return _preview_asset(request, sysid, name)


@platform_page
@require_safe
def appearance_theme_preview_image(request, sysid, kind):
    """The logo or the dark logo of a candidate package theme, only for the administrator (#636)."""
    if kind not in ("logo", "logo_dark"):
        raise Http404
    return _preview_asset(request, sysid, kind)


# --------------------------------------------------------------------------- public home page (#622)


class _HomePageStore:
    """The editor's store over ``skeleton.appearance.pages``: always the current row, never the cache."""

    def __init__(self, actor):
        self.actor = actor

    def load(self):
        from skeleton.appearance.pages import current_home_page

        return current_home_page()

    def save(self, *, document, published, expected_revision):
        from skeleton.appearance.pages import save_home_page

        return save_home_page(
            actor=self.actor, document=document, published=published, expected_revision=expected_revision
        )


def _home_preview(request, state):
    from skeleton.web.public_page import public_page

    return public_page(request, state, scope="platform", preview=(state.published, reverse("platform:appearance-home")))


def home_page_editor(request):
    from skeleton.common.page_blocks import PLATFORM_HOME
    from skeleton.web.page_editor import PageEditor

    return PageEditor(
        kind=PLATFORM_HOME,
        store=_HomePageStore(request.user),
        url_name="platform:appearance-home",
        base_template="skeleton/web/platform/base.html",
        title=gettext("Página inicial pública"),
        eyebrow=gettext("Aparência"),
        description=gettext(
            "O que quem não entrou vê na raiz da plataforma. Sem página publicada, a raiz leva ao login, "
            "como antes. Use uma landing page de um app ou enviada por você, ou monte a página com blocos."
        ),
        scope="platform",
        preview=_home_preview,
        crumbs=({"label": gettext("Aparência"), "url": reverse("platform:appearance")},),
        extra_context={"platform_section": "appearance"},
    )


@platform_page
@recent_authentication_required(allow_get=True)
def appearance_home(request, operation, index=None):
    """``/platform/appearance/home/``: the shared block editor (#619) over the instance home page."""
    from skeleton.web.page_editor import dispatch

    # Each write logs appearance.home_page_changed (without the content) in save_home_page.
    return dispatch(request, home_page_editor(request), operation, index=index)


# --------------------------------------------------------------------------- landing pages (#1471)

LANDING_MESSAGES = {
    "installed": gettext_lazy("Landing page %(name)s %(version)s instalada. Pré-visualize e escolha-a na página."),
    "updated": gettext_lazy("Landing page %(name)s atualizada de %(previous)s para %(version)s."),
    "unchanged": gettext_lazy("A landing page %(name)s %(version)s já estava instalada."),
}
LANDING_SCOPES = {"platform": gettext_lazy("Plataforma"), "organization": gettext_lazy("Organizações")}


def _landings_page(request, *, error="", status=200):
    from skeleton.appearance.landings import landings
    from skeleton.appearance.models import LandingPackage

    records = {record.package_id: record for record in LandingPackage.objects.only("package_id", "revision")}
    rows = []
    for item in landings():
        several = len(item.scopes) > 1
        previews = [
            {
                "url": f"{reverse('platform:appearance-landing-preview', args=[scope])}?{urlencode({'key': item.key})}",
                "label": gettext("Ver: %(scope)s") % {"scope": LANDING_SCOPES[scope]}
                if several
                else gettext("Pré-visualizar"),
            }
            for scope in item.scopes
        ]
        scopes = ", ".join(str(LANDING_SCOPES[scope]) for scope in item.scopes)
        rows.append({"landing": item, "scopes": scopes, "previews": previews, "record": records.get(item.package_id)})
    context = {"platform_section": "appearance", "rows": rows, "package_error": error}
    return render(request, "skeleton/web/platform/appearance/landings.html", context, status=status)


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_landings(request):
    """The landing pages of the instance; ``POST`` installs or updates one from a .zip, never publishing it."""
    from skeleton.appearance.landing_format import MAX_ARCHIVE_BYTES
    from skeleton.appearance.landing_packages import install_landing

    if request.method != "POST":
        return _landings_page(request)
    if _unknown_fields(request, set(), {"package"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    upload = request.FILES.get("package")
    if upload is None:
        return _landings_page(request, error=gettext("Escolha um arquivo .zip de landing page."), status=400)
    if upload.size > MAX_ARCHIVE_BYTES:
        _log("appearance.landing_rejected", request, "too_large")
        return _landings_page(request, error=gettext("O pacote pode ter até 12 MiB."), status=400)
    try:
        result = install_landing(actor=request.user, data=upload.read())
    except ValidationError as error:
        items = error.error_dict.get("package", []) if hasattr(error, "error_dict") else error.error_list
        code = next((item.code for item in items if item.code), "invalid")
        _log("appearance.landing_rejected", request, str(code))
        return _landings_page(
            request, error=" ".join(message for item in items for message in item.messages), status=400
        )
    if result.outcome != "unchanged":
        _log(f"appearance.landing_{result.outcome}", request, "package")
    record = result.record
    values = {"name": record.name, "version": record.package_version, "previous": result.previous_version}
    messages.success(request, str(LANDING_MESSAGES[result.outcome]) % values)
    return redirect("platform:appearance-landings")


@platform_page
@require_safe
def appearance_landing_preview(request, scope):
    """The page with the default content of its fields, before anybody chooses it."""
    from skeleton.appearance.landings import get_landing
    from skeleton.web.landing import landing_response

    landing = get_landing(request.GET.get("key"), scope) if scope in LANDING_SCOPES else None
    if landing is None:
        raise Http404
    example = gettext("Organização de exemplo") if scope == "organization" else ""
    back = reverse("platform:appearance-landings")
    response = landing_response(request, landing, {}, scope=scope, organization_name=example, preview=(False, back))
    response["Cache-Control"] = "private, no-store"
    return response


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_landing_remove(request, sysid):
    from skeleton.appearance.landing_packages import remove_landing
    from skeleton.appearance.models import LandingPackage

    record = LandingPackage.objects.filter(pk=sysid).first()
    if record is None:
        raise Http404
    context = {
        "platform_section": "appearance",
        "eyebrow": gettext("Landing pages"),
        "title": gettext("Remover landing page"),
        "subject_label": record.name,
        "message": gettext(
            "A landing page %(id)s %(version)s sai da lista. A remoção é lógica e fica na auditoria; os arquivos "
            "são apagados depois da carência. Para voltar, envie o pacote de novo."
        )
        % {"id": record.package_id, "version": record.package_version},
        "submit_label": gettext("Remover landing page"),
        "cancel_url": reverse("platform:appearance-landings"),
        "form": _RevisionForm(initial={"revision": record.revision}),
    }
    if request.method != "POST":
        return render(request, "skeleton/web/platform/confirm.html", context)
    if _unknown_fields(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = _RevisionForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        remove_landing(actor=request.user, record_id=record.pk, expected_revision=form.cleaned_data["revision"])
    except ValidationError as error:
        from skeleton.web.forms import validation_messages

        context["error"] = " ".join(validation_messages(error))
        return render(request, "skeleton/web/platform/confirm.html", context, status=409)
    _log("appearance.landing_removed", request, "package")
    messages.success(request, gettext("Landing page removida."))
    return redirect("platform:appearance-landings")


# --------------------------------------------------------------------------- export (#638)


def _export(request, *, name, builtin="", theme_id=None):
    """GET shows the choice; POST answers the zip (POST so a third-party link never downloads the brand)."""
    from django.http import HttpResponse

    from skeleton.appearance.export import export_theme_package

    context = {"platform_section": "appearance", "theme_name": name, "cancel_url": reverse("platform:appearance")}
    if request.method != "POST":
        return render(request, "skeleton/web/platform/appearance/export.html", context)
    if _unknown_fields(request, {"include_brand"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        filename, data = export_theme_package(
            actor=request.user,
            builtin=builtin,
            theme_id=theme_id,
            include_brand=request.POST.get("include_brand") == "on",
        )
    except ValidationError as error:
        context["error"] = " ".join(error.messages)
        return render(request, "skeleton/web/platform/appearance/export.html", context, status=400)
    _log("appearance.theme_exported", request, "builtin" if builtin else "theme")
    response = HttpResponse(data, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_theme_export(request, sysid):
    theme = _theme_or_404(sysid)
    return _export(request, name=theme.name, theme_id=theme.pk)


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
def appearance_builtin_export(request, slug):
    values = _builtin_or_404(slug)
    return _export(request, name=values.name, builtin=slug)


# --------------------------------------------------------------------------- app themes (#644)


def _app_theme_or_404(app_label, slug):
    from skeleton.appearance.app_themes import get_app_theme

    theme = get_app_theme(f"{app_label}:{slug}")
    if theme is None:
        raise Http404
    return theme


def _app_url(route, theme, **extra):
    return reverse(
        f"platform:appearance-app-{route}", kwargs={"app_label": theme.app_label, "slug": theme.slug, **extra}
    )


def _app_values(theme):
    from skeleton.appearance.app_themes import app_theme_values

    return app_theme_values(
        theme, font_url=lambda ref: f"{_app_url('preview-font', theme, name=ref.name)}?v={ref.version}"
    )


def _app_package(theme):
    package = theme.package
    kinds = {"logo": gettext("logo"), "logo_dark": gettext("logo escuro"), "icon": gettext("ícone")}
    present = {image.kind for image in package.images}
    return {
        "id": package.id,
        "version": package.version,
        "publisher": package.publisher,
        "description": package.description,
        "compatibility": package.compatibility,
        "images": ", ".join(str(label) for kind, label in kinds.items() if kind in present) or gettext("nenhuma"),
        "fonts": len(package.fonts),
        "css_bytes": len(package.custom_css.encode()),
        "product_name": package.product_name,
        "footer_text": package.footer_text,
        "digest": package.content_digest[:12],
        "app_name": theme.app_name,
        "app_version": theme.app_version,
    }


@platform_page
@require_safe
def appearance_app_preview(request, app_label, slug):
    theme = _app_theme_or_404(app_label, slug)
    context = {
        "platform_section": "appearance",
        "theme_name": theme.package.name,
        "preview_css_url": _app_url("preview-css", theme),
        "package": _app_package(theme),
        "activation": _activation("app_theme", f"{theme.app_label}:{theme.slug}"),
    }
    kinds = {image.kind for image in theme.package.images}
    for kind in ("logo", "logo_dark"):
        if kind in kinds and "logo" in kinds:
            context[f"preview_{kind}_url"] = _app_url("preview-image", theme, kind=kind)
    return render(request, "skeleton/web/platform/appearance/preview.html", context)


@platform_page
@require_safe
def appearance_app_preview_css(request, app_label, slug):
    return _preview_css(request, _app_values(_app_theme_or_404(app_label, slug)))


def _app_asset(request, app_label, slug, name):
    from skeleton.appearance.app_themes import app_theme_assets
    from skeleton.appearance.assets import open_asset
    from skeleton.web.brand_views import asset_response

    theme = _app_theme_or_404(app_label, slug)
    ref = next((item for item in app_theme_assets(theme) if item.name == name), None)
    if ref is None:
        raise Http404
    return asset_response(request, open_asset(ref), ref.mime, ref.version, cache_control="private, no-store")


@platform_page
@require_safe
def appearance_app_preview_font(request, app_label, slug, name):
    from skeleton.web.brand_views import FONT_NAME

    if not FONT_NAME.fullmatch(name):
        raise Http404
    return _app_asset(request, app_label, slug, name)


@platform_page
@require_safe
def appearance_app_preview_image(request, app_label, slug, kind):
    if kind not in ("logo", "logo_dark"):
        raise Http404
    return _app_asset(request, app_label, slug, kind)
