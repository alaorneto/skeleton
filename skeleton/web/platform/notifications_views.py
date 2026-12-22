"""Notifications of the instance in the platform administration (#784).

The catalog of every notification type, grouped by context, and the page of one type: whether it
is sent, by which channels it reaches whoever has not chosen otherwise, and its text in each
language. Only the full platform administrator; every POST has CSRF, recent authentication, a
closed list of fields and the revision of the row it changes (409 when stale).
"""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import translation
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.web.form_widgets import ChoiceCards, SearchSelectMultiple, show_when
from skeleton.web.forms import form_error

from .guards import platform_page

SECTION = "notifications"


def _kind_or_404(type_code):
    from skeleton.notifications.registry import get_notification_type

    try:
        return get_notification_type(type_code)
    except KeyError:
        raise Http404 from None


def _unknown(request, allowed) -> bool:
    return bool(set(request.POST) - set(allowed) - {"csrfmiddlewaretoken"})


def _revision(request):
    raw = request.POST.get("revision", "")
    if raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return -1


def tabs(request, current):
    """The tabs of the notifications area of the platform; each only for who may open it."""
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.notifications.platform import unread_count

    items = [
        {
            "label": gettext("Caixa"),
            "url": reverse("platform:notifications"),
            "key": "inbox",
            "count": unread_count(request.user),
        }
    ]
    if is_platform_admin(request.user):
        items.append(
            {"label": gettext("Tipos de aviso"), "url": reverse("platform:notification-types"), "key": "types"}
        )
        items.append(
            {"label": gettext("Comunicados"), "url": reverse("platform:announcements"), "key": "announcements"}
        )
    return [{**item, "current": item["key"] == current} for item in items]


VIEWS = {"unread": "", "all": "all", "archived": "archived"}


@platform_page(any_role=True)
@require_safe
def notifications_home(request):
    """The person's own platform inbox (#787): unread by default, all or archived."""
    from skeleton.notifications.platform import inbox_queryset
    from skeleton.web.views import pagination

    view = request.GET.get("view", "unread")
    if view not in VIEWS:
        view = "unread"
    filters = {"view": view} if view != "unread" else {}
    page = pagination(request, inbox_queryset(request.user, view=view), validated_filters=filters)
    base = reverse("platform:notifications")
    areas = tabs(request, "inbox")
    return render(
        request,
        "skeleton/web/platform/notifications/inbox.html",
        {
            "platform_section": SECTION,
            "tabs": areas,
            "unread": areas[0]["count"],
            "rows": page,
            "view": view,
            "views": [
                {"label": gettext("Não lidos"), "url": base, "current": view == "unread"},
                {"label": gettext("Todos"), "url": f"{base}?view=all", "current": view == "all"},
                {"label": gettext("Arquivados"), "url": f"{base}?view=archived", "current": view == "archived"},
            ],
        },
    )


@platform_page(any_role=True)
@require_POST
def notification_change(request, sysid, action):
    from skeleton.notifications.platform import change

    if action not in ("read", "unread", "archive"):
        raise Http404
    if not change(request.user, sysid, action):
        raise Http404
    return redirect(
        request.POST.get("next") if request.POST.get("next") in _back_targets() else "platform:notifications"
    )


def _back_targets():
    base = reverse("platform:notifications")
    return {base, f"{base}?view=all", f"{base}?view=archived"}


@platform_page(any_role=True)
@require_POST
def notification_read_all(request):
    from skeleton.notifications.platform import read_all

    read_all(request.user)
    messages.success(request, gettext("Todos os avisos foram marcados como lidos."))
    return redirect("platform:notifications")


@platform_page(any_role=True)
@require_safe
def notification_item(request, notification_id):
    """The ``{link}`` of a notice's text (#806): the person's own row of it, shown before what it points to.

    Who comes from an email reads the notice first, with a button to its target (#1491); the inbox
    goes straight there, because the text was already on the line.
    """
    from skeleton.notifications.platform import own_row_of_notification

    row = own_row_of_notification(request.user, notification_id)
    if row is None:
        raise Http404
    if row.in_app:
        return redirect(reverse("platform:notification-open", args=(row.pk,)) + "?view=notice")
    from skeleton.notifications.platform import destination

    target = destination(request.user, row)
    return redirect(target or "platform:notifications")


TARGET_LABELS = {
    "jobs": gettext_lazy("Abrir os jobs"),
    "updates": gettext_lazy("Abrir as atualizações"),
    "updates-operation": gettext_lazy("Abrir a operação"),
    "privacy": gettext_lazy("Abrir os pedidos de eliminação"),
    "organization-billing": gettext_lazy("Abrir a cobrança"),
}


def _target_label(target):
    """What the button of the notice opens, by the route of the target (an app's page: the general text)."""
    if not target:
        return ""
    try:
        match = resolve(target.split("?", 1)[0].split("#", 1)[0])
    except Resolver404:
        match = None
    if match is not None and match.namespace == "platform" and match.url_name in TARGET_LABELS:
        return TARGET_LABELS[match.url_name]
    if match is not None and match.namespace == "skeleton_support":
        return gettext("Abrir o chamado")
    return gettext("Abrir o assunto do aviso")


def _is_prefetch(request):
    return (
        request.headers.get("Sec-Purpose", "").lower() == "prefetch"
        or request.headers.get("Purpose", "").lower() == "prefetch"
    )


@platform_page(any_role=True)
@require_safe
def notification_open(request, sysid):
    """Mark the notice read and go where its type leads, re-authorized.

    ``?view=notice`` shows the notice with a button to that page; without a target the person may
    open, the notice is shown without it.
    """
    from skeleton.notifications.platform import change, destination, own_row

    row = own_row(request.user, sysid)
    if row is None:
        raise Http404
    if request.method == "GET" and not _is_prefetch(request):
        change(request.user, sysid, "read")
    target = destination(request.user, row)
    if target and request.GET.get("view") != "notice":
        return redirect(target)
    return render(
        request,
        "skeleton/web/platform/notifications/notice.html",
        {
            "platform_section": SECTION,
            "row": row,
            "target": target,
            "target_label": _target_label(target),
            "breadcrumbs": [
                {"label": gettext("Caixa"), "url": reverse("platform:notifications")},
                {"label": row.title, "url": ""},
            ],
        },
    )


@platform_page
@require_safe
def notification_types(request):
    from skeleton.notifications.catalog import AUDIENCE_LABELS, channel_list, group_types
    from skeleton.notifications.instance_settings import DEFAULT_STATE, enabled_in_instance, instance_state
    from skeleton.notifications.registry import all_notification_types

    from .helpers import memory_filter

    query = (request.GET.get("q") or "").strip()[:100]
    matches = memory_filter(query)
    state = instance_state()
    rows = []
    for kind in all_notification_types():
        if not matches(kind.label, kind.description, kind.code):
            continue
        chosen = state.get(kind.code, DEFAULT_STATE)
        channels = chosen.default_channels if chosen.default_channels is not None else kind.default_channels
        rows.append(
            {
                "kind": kind,
                "enabled": enabled_in_instance(kind, chosen),
                "channels": channel_list(channels),
                "audience": AUDIENCE_LABELS.get(kind.audience, kind.audience),
            }
        )
    return render(
        request,
        "skeleton/web/platform/notifications/types.html",
        {
            "platform_section": SECTION,
            "tabs": tabs(request, "types"),
            "groups": group_types(rows, kind_of=lambda row: row["kind"]),
            "query": query,
        },
    )


def _texts(kind):
    """Per language: the platform's row, the text that applies now and a preview with sample values."""
    from skeleton.notifications.instance_settings import languages, text_rows
    from skeleton.notifications.texts import fixed_samples, render, sample_values

    rows = text_rows(kind.code)
    result = []
    names = dict(settings.LANGUAGES)
    for code in languages():
        row = rows.get(code)
        with translation.override(code):
            factory_title, factory_body = str(kind.title or ""), str(kind.body or "")
            values = {
                **sample_values(kind.fields),
                **fixed_samples(organization=gettext("Organização Exemplo")),
                "aviso": str(kind.label),
            }
            title = row.title if row else (factory_title or str(kind.label))
            body = row.body if row else factory_body
            result.append(
                {
                    "language": code,
                    "language_label": names.get(code, code),
                    "row": row,
                    "title": title,
                    "body": body,
                    "source": "instance" if row else ("type" if factory_title else "label"),
                    "preview_title": render(title, values) if title else str(kind.label),
                    "preview_body": render(body, values) if body else "",
                }
            )
    return result


def _detail(request, kind, *, errors=None, posted=None, status=200):
    from skeleton.notifications.catalog import AUDIENCE_LABELS, CHANNEL_LABELS
    from skeleton.notifications.instance_settings import allowed_channels, enabled_in_instance, state_of
    from skeleton.notifications.texts import placeholder_list

    state = state_of(kind.code)
    channels = state.default_channels if state.default_channels is not None else kind.default_channels
    texts = _texts(kind)
    for item in texts:
        if posted and posted.get("language") == item["language"]:
            item["title"], item["body"] = posted.get("title", ""), posted.get("body", "")
            item["errors"] = errors or {}
    return render(
        request,
        "skeleton/web/platform/notifications/type.html",
        {
            "platform_section": SECTION,
            "tabs": tabs(request, "types"),
            "kind": kind,
            "audience": AUDIENCE_LABELS.get(kind.audience, kind.audience),
            "enabled": enabled_in_instance(kind, state),
            "state": state,
            "channel_choices": [
                {"value": value, "label": CHANNEL_LABELS[value], "checked": value in channels}
                for value in allowed_channels(kind)
            ],
            "channels_from_instance": state.default_channels is not None,
            "texts": texts,
            "fields": placeholder_list(kind),
            "breadcrumbs": [
                {"label": gettext("Tipos de aviso"), "url": reverse("platform:notification-types")},
                {"label": kind.label},
            ],
            "errors": {} if posted else (errors or {}),
            "error_list": [] if posted else [m for items in (errors or {}).values() for m in items],
        },
        status=status,
    )


@platform_page
@require_safe
def notification_type(request, type_code):
    return _detail(request, _kind_or_404(type_code))


def _messages(error: ValidationError) -> dict:
    if hasattr(error, "error_dict"):
        return {
            name: [str(message) for item in items for message in item.messages]
            for name, items in error.error_dict.items()
        }
    return {"__all__": [str(message) for message in error.messages]}


@platform_page
@require_POST
@recent_authentication_required
def notification_type_channels(request, type_code):
    from skeleton.notifications.instance_settings import set_instance_setting, state_of

    kind = _kind_or_404(type_code)
    if _unknown(request, {"channels", "revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    state = state_of(kind.code)
    try:
        set_instance_setting(
            actor=request.user,
            type_code=kind.code,
            enabled=state.enabled or kind.mandatory,
            default_channels=request.POST.getlist("channels"),
            expected_revision=_revision(request),
        )
    except ValidationError as error:
        return _detail(request, kind, errors=_messages(error), status=400)
    messages.success(request, gettext("Canais padrão salvos."))
    return redirect("platform:notification-type", type_code=kind.code)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def notification_type_switch(request, type_code, action):
    """Turn a type on (POST) or off (a confirmation, then POST): nobody receives a type turned off."""
    from skeleton.notifications.instance_settings import set_instance_setting, state_of

    kind = _kind_or_404(type_code)
    if action not in ("enable", "disable") or kind.mandatory:
        raise Http404
    state = state_of(kind.code)
    channels = list(state.default_channels if state.default_channels is not None else kind.default_channels)
    context = {
        "platform_section": SECTION,
        "eyebrow": gettext("Tipos de aviso"),
        "title": gettext("Desligar aviso"),
        "subject_label": kind.label,
        "message": gettext(
            "Nenhuma organização recebe este aviso enquanto ele estiver desligado. Quem já recebeu continua com o "
            "aviso na caixa."
        ),
        "submit_label": gettext("Desligar"),
        "cancel_url": reverse("platform:notification-type", kwargs={"type_code": kind.code}),
        "form": None,
        "revision": state.revision,
    }
    if request.method != "POST":
        if action == "enable":
            raise Http404
        return render(request, "skeleton/web/platform/notifications/confirm.html", context)
    if _unknown(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        set_instance_setting(
            actor=request.user,
            type_code=kind.code,
            enabled=action == "enable",
            default_channels=channels,
            expected_revision=_revision(request),
        )
    except ValidationError as error:
        context["error"] = " ".join(message for items in _messages(error).values() for message in items)
        return render(request, "skeleton/web/platform/notifications/confirm.html", context, status=400)
    messages.success(request, gettext("Aviso ligado.") if action == "enable" else gettext("Aviso desligado."))
    return redirect("platform:notification-type", type_code=kind.code)


@platform_page
@require_POST
@recent_authentication_required
def notification_type_text(request, type_code, language):
    from skeleton.notifications.instance_settings import languages, set_instance_text

    kind = _kind_or_404(type_code)
    if language not in languages() or kind.fixed_text:
        raise Http404
    if _unknown(request, {"title", "body", "revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    posted = {"language": language, "title": request.POST.get("title", ""), "body": request.POST.get("body", "")}
    try:
        set_instance_text(
            actor=request.user,
            type_code=kind.code,
            language=language,
            title=posted["title"],
            body=posted["body"],
            expected_revision=_revision(request),
        )
    except ValidationError as error:
        return _detail(request, kind, errors=_messages(error), posted=posted, status=400)
    messages.success(request, gettext("Texto salvo."))
    return redirect("platform:notification-type", type_code=kind.code)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def notification_type_text_restore(request, type_code, language):
    from skeleton.notifications.instance_settings import clear_instance_text, languages, text_rows

    kind = _kind_or_404(type_code)
    row = text_rows(kind.code).get(language)
    if language not in languages() or row is None:
        raise Http404
    context = {
        "platform_section": SECTION,
        "eyebrow": gettext("Tipos de aviso"),
        "title": gettext("Restaurar texto de fábrica"),
        "subject_label": kind.label,
        "message": gettext(
            "O texto da plataforma neste idioma é descartado e volta a valer o texto de fábrica do aviso. "
            "Os avisos já entregues não mudam."
        ),
        "submit_label": gettext("Restaurar"),
        "cancel_url": reverse("platform:notification-type", kwargs={"type_code": kind.code}),
        "revision": row.revision,
    }
    if request.method != "POST":
        return render(request, "skeleton/web/platform/notifications/confirm.html", context)
    if _unknown(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    clear_instance_text(
        actor=request.user, type_code=kind.code, language=language, expected_revision=_revision(request)
    )
    messages.success(request, gettext("Texto de fábrica restaurado."))
    return redirect("platform:notification-type", type_code=kind.code)


# --------------------------------------------------------------------------- announcements (#789)


def _announcement_or_404(sysid):
    from skeleton.notifications.models import PlatformAnnouncement

    record = PlatformAnnouncement.objects.filter(pk=sysid).first()
    if record is None:
        raise Http404
    return record


class AnnouncementForm(forms.Form):
    """A draft announcement (#958): organizations are picked from the active ones, never typed."""

    sections = (
        (gettext_lazy("Mensagem"), ("title", "body")),
        (gettext_lazy("Quem recebe"), ("audience", "scope", "organizations")),
    )

    title = forms.CharField(label=gettext_lazy("Título"), max_length=150)
    body = forms.CharField(
        label=gettext_lazy("Texto"),
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text=gettext_lazy("Texto simples: sem formatação nem links clicáveis."),
    )
    audience = forms.ChoiceField(label=gettext_lazy("Pessoas"), choices=())
    scope = forms.ChoiceField(
        label=gettext_lazy("Organizações"),
        choices=(("all", gettext_lazy("Todas as ativas")), ("list", gettext_lazy("Só algumas"))),
        initial="all",
        widget=ChoiceCards(
            descriptions={
                "all": gettext_lazy("Toda organização ativa no momento do envio."),
                "list": gettext_lazy("Só as organizações escolhidas abaixo."),
            },
            icons={"all": "globe", "list": "building"},
        ),
    )
    organizations = show_when(
        forms.MultipleChoiceField(
            label=gettext_lazy("Organizações escolhidas"),
            required=False,
            widget=SearchSelectMultiple,
            help_text=gettext_lazy("Vale só com “Só algumas”. Até 1000 organizações."),
        ),
        "scope",
        "list",
    )
    revision = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        from skeleton.notifications.models import PlatformAnnouncement
        from skeleton.tenancy.models import Organization

        super().__init__(*args, **kwargs)
        self.fields["audience"].choices = PlatformAnnouncement.Audience.choices
        self.fields["audience"].initial = PlatformAnnouncement.Audience.ADMINS
        self.fields["audience"].widget = ChoiceCards(
            choices=PlatformAnnouncement.Audience.choices,
            descriptions={
                "admins": gettext("Só quem administra cada organização."),
                "members": gettext("Todas as pessoas de cada organização."),
            },
            icons={"admins": "shield", "members": "users"},
        )
        self.fields["organizations"].choices = [
            (str(pk), f"{name} · {slug}")
            for pk, name, slug in Organization.objects.filter(is_active=True)
            .order_by("name")
            .values_list("pk", "name", "slug")
        ]

    def clean(self):
        data = super().clean()
        if data.get("scope") == "list":
            if not data.get("organizations") and "organizations" not in self.errors:
                self.add_error("organizations", gettext("Escolha ao menos uma organização, ou envie a todas."))
        else:
            data["organizations"] = []
        return data


def _announcement_form(request, *, record=None, form=None, status=200):
    from skeleton.notifications.texts import plain_html

    if form is None:
        initial = {"revision": record.revision} if record else {}
        if record:
            initial.update(
                title=record.title,
                body=record.body,
                audience=record.audience,
                scope="list" if record.organizations else "all",
                organizations=[str(pk) for pk in record.organizations or ()],
            )
        form = AnnouncementForm(initial=initial)
    title = form["title"].value() or ""
    body = form["body"].value() or ""
    return render(
        request,
        "skeleton/web/platform/notifications/announcement_form.html",
        {
            "platform_section": SECTION,
            "tabs": tabs(request, "announcements"),
            "record": record,
            "form": form,
            "preview_title": title,
            "preview_body": plain_html(body) if body else "",
            "breadcrumbs": [
                {"label": gettext("Comunicados"), "url": reverse("platform:announcements")},
                {"label": record.title if record else gettext("Novo comunicado"), "url": ""},
            ],
        },
        status=status,
    )


@platform_page
@require_safe
def announcements(request):
    from skeleton.notifications.models import PlatformAnnouncement
    from skeleton.web.views import pagination

    rows = pagination(request, PlatformAnnouncement.objects.order_by("-created_at", "sysid"))
    return render(
        request,
        "skeleton/web/platform/notifications/announcements.html",
        {"platform_section": SECTION, "tabs": tabs(request, "announcements"), "rows": rows},
    )


ANNOUNCEMENT_FIELDS = {"title", "body", "audience", "scope", "organizations", "revision", "action"}


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def announcement_create(request):
    from skeleton.notifications.announcements import create_announcement

    if request.method != "POST":
        return _announcement_form(request)
    if _unknown(request, ANNOUNCEMENT_FIELDS):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = AnnouncementForm(request.POST)
    if not form.is_valid():
        return _announcement_form(request, form=form, status=400)
    data = form.cleaned_data
    try:
        record = create_announcement(
            actor=request.user,
            title=data["title"],
            body=data["body"],
            audience=data["audience"],
            organizations=list(data["organizations"]),
        )
    except ValidationError as error:
        form_error(form, error)
        return _announcement_form(request, form=form, status=400)
    if request.POST.get("action") == "review":
        return redirect("platform:announcement-send", sysid=record.pk)
    messages.success(request, gettext("Rascunho salvo."))
    return redirect("platform:announcement", sysid=record.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def announcement_detail(request, sysid):
    from skeleton.notifications.announcements import update_announcement

    record = _announcement_or_404(sysid)
    if record.state == record.State.SENT:
        if request.method == "POST":
            return HttpResponseBadRequest(gettext("Um comunicado enviado não muda."))
        return render(
            request,
            "skeleton/web/platform/notifications/announcement_sent.html",
            {
                "platform_section": SECTION,
                "tabs": tabs(request, "announcements"),
                "record": record,
                "sender": _sender(record),
                "breadcrumbs": [
                    {"label": gettext("Comunicados"), "url": reverse("platform:announcements")},
                    {"label": record.title, "url": ""},
                ],
            },
        )
    if request.method != "POST":
        return _announcement_form(request, record=record)
    if _unknown(request, ANNOUNCEMENT_FIELDS):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    form = AnnouncementForm(request.POST)
    if not form.is_valid():
        return _announcement_form(request, record=record, form=form, status=400)
    data = form.cleaned_data
    try:
        update_announcement(
            actor=request.user,
            announcement_id=record.pk,
            expected_revision=_revision(request),
            title=data["title"],
            body=data["body"],
            audience=data["audience"],
            organizations=list(data["organizations"]),
        )
    except ValidationError as error:
        form_error(form, error)
        return _announcement_form(request, record=record, form=form, status=400)
    if request.POST.get("action") == "review":
        return redirect("platform:announcement-send", sysid=record.pk)
    messages.success(request, gettext("Rascunho salvo."))
    return redirect("platform:announcement", sysid=record.pk)


def _sender(record):
    from skeleton.accounts.models import User

    user = User.objects.filter(pk=record.sent_by).select_related("profile").first() if record.sent_by else None
    if user is None:
        return ""
    profile = getattr(user, "profile", None)
    return (getattr(profile, "display_name", "") or "").strip() or user.email


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def announcement_send(request, sysid):
    from skeleton.notifications.announcements import send_announcement, targets

    record = _announcement_or_404(sysid)
    if record.state != record.State.DRAFT:
        raise Http404
    count = len(targets(record))
    context = {
        "platform_section": SECTION,
        "breadcrumbs": [
            {"label": gettext("Comunicados"), "url": reverse("platform:announcements")},
            {"label": record.title, "url": reverse("platform:announcement", args=(record.pk,))},
            {"label": gettext("Enviar")},
        ],
        "title": gettext("Enviar comunicado"),
        "subject_label": gettext("Confira o texto e quem recebe."),
        "announcement": record,
        "receivers": [
            (
                gettext("Organizações"),
                gettext("Escolhidas, %(count)s") % {"count": count}
                if record.organizations
                else gettext("Todas as ativas, %(count)s") % {"count": count},
            ),
            (gettext("Pessoas"), record.get_audience_display()),
            (gettext("Por onde"), gettext("Notificações e, para quem não desligou, email")),
        ],
        "consequences": [gettext("Depois de enviado, o comunicado não pode ser alterado nem cancelado")],
        "submit_label": gettext("Enviar"),
        "submit_class": "btn-primary",
        "cancel_url": reverse("platform:announcement", kwargs={"sysid": record.pk}),
        "revision": record.revision,
    }
    if request.method != "POST":
        return render(request, "skeleton/web/platform/notifications/confirm.html", context)
    if _unknown(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    try:
        sent = send_announcement(actor=request.user, announcement_id=record.pk, expected_revision=_revision(request))
    except ValidationError as error:
        context["error"] = " ".join(message for items in _messages(error).values() for message in items)
        return render(request, "skeleton/web/platform/notifications/confirm.html", context, status=400)
    messages.success(
        request, gettext("Comunicado enviado a %(count)s organizações.") % {"count": sent.organization_count}
    )
    return redirect("platform:announcement", sysid=record.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def announcement_delete(request, sysid):
    from skeleton.notifications.announcements import delete_announcement

    record = _announcement_or_404(sysid)
    if record.state != record.State.DRAFT:
        raise Http404
    context = {
        "platform_section": SECTION,
        "eyebrow": gettext("Comunicados"),
        "title": gettext("Excluir rascunho"),
        "subject_label": record.title,
        "message": gettext("O rascunho sai da lista. A exclusão é lógica e fica na auditoria."),
        "submit_label": gettext("Excluir rascunho"),
        "cancel_url": reverse("platform:announcement", kwargs={"sysid": record.pk}),
        "revision": record.revision,
    }
    if request.method != "POST":
        return render(request, "skeleton/web/platform/notifications/confirm.html", context)
    if _unknown(request, {"revision"}):
        return HttpResponseBadRequest(gettext("Campo não permitido."))
    delete_announcement(actor=request.user, announcement_id=record.pk, expected_revision=_revision(request))
    messages.success(request, gettext("Rascunho excluído."))
    return redirect("platform:announcements")
