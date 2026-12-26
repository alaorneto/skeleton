"""Instance configuration at /platform/instance/ (#147): explicit views over the catalog.

Lists every catalog key with its effective origin (environment, instance SQLite, default) and
lets the platform administrator change the keys that the environment does not override.
Secrets are never rendered: the page shows only whether one is set. Every change needs a
recent authentication and is recorded in the store's change log and as a security event,
always without the value. Changes take effect after a restart. In cluster mode (#673) the page
is read-only: the configuration comes from the environment of every node, and both writes answer
409 ``instance_cluster_mode``. With several nodes in ``replicated`` (#1528) the values belong to the
instance: a write is a new revision in the agent, from the one the page showed, and the card at the top
applies it node by node or discards it.
"""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.logging import security_event
from skeleton.instance.resolve import ORIGIN_ENV, is_cluster, is_replicated, resolve_instance_settings
from skeleton.instance.schema import CATALOG, SETTING_GROUPS
from skeleton.instance.writer import KeyringExists, can_clear, clear_setting, generate_keyring, write_setting
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import deferred_region_html, render_fragment

from .guards import platform_page
from .instance_changes import agent_error, applied_everywhere, replicated_state

MASK = "••••••••"


class SettingForm(forms.Form):
    key = forms.ChoiceField(choices=[(key, key) for key in CATALOG])
    action = forms.ChoiceField(
        choices=(
            ("set", gettext_lazy("Gravar")),
            ("clear", gettext_lazy("Voltar ao padrão")),
            ("generate", gettext_lazy("Gerar chave")),
        )
    )
    value = forms.CharField(required=False, max_length=2000, strip=False)
    # The revision the page showed (#1528); only with several nodes.
    expected_revision = forms.IntegerField(required=False, min_value=1)


ORIGINS = ("env", "instance", "default")
TRUE_TEXT = ("true", "1", "yes", "on")


def _options(spec):
    """Closed options of a key (#958): the catalog's own, the languages and the time zones."""
    if spec.choices:
        return list(spec.choices)
    if spec.key == "default_language":
        return [(code, str(name)) for code, name in settings.LANGUAGES]
    if spec.key == "default_timezone":
        from skeleton.common.timezones import time_zone_choices

        return time_zone_choices()
    return []


def _control(spec, options):
    """How a key is typed on the page: by its kind and by the shape of its value."""
    if spec.secret:
        return "secret"
    if spec.kind == "bool":
        return "bool"
    if options:
        return "radio" if len(options) <= 5 else "select"
    if spec.kind == "int":
        return "int"
    if spec.kind == "url":
        return "url"
    if spec.key.endswith("_email"):
        return "email"
    return "list" if spec.kind == "list" else "text"


def _rows(locked: bool, form=None, state=None):
    """One row per catalog key; the key of a refused POST carries its error and stays open (#779).

    ``state`` is the instance's latest revision (#1528): a key it changed shows the saved value, marked,
    while the nodes still run with the applied one.
    """
    pending = set(state["pending"]) if state else set()
    failed = form.data.get("key") if form is not None and form.errors else None
    rows = []
    for item in resolve_instance_settings(settings.BASE_DIR):
        spec = CATALOG[item.key]
        origin, value = item.origin, item.value
        if item.key in pending and origin != ORIGIN_ENV:
            origin = "instance" if item.key in state["settings"] else "default"
            value = state["settings"].get(item.key)
        if origin == "default":
            shown = ""
        elif item.secret:
            shown = MASK
        else:
            shown = value or ""
        options = _options(spec)
        rows.append(
            {
                "key": item.key,
                "env": item.env,
                "description": spec.description,
                "kind": spec.kind,
                "control": _control(spec, options),
                "options": options,
                "checked": str(value or "").strip().lower() in TRUE_TEXT,
                "secret": spec.secret,
                "origin": origin,
                "value": shown,
                "pending": item.key in pending,
                "editable": not locked and origin != ORIGIN_ENV,
                # A keyring that has no key yet (#1544): the only case in which one can be generated.
                "generable": not locked and spec.keyring and origin == "default",
                "clearable": not locked and origin == "instance" and can_clear(spec),
                "group": spec.group,
                "error": " ".join(str(e) for errors in form.errors.values() for e in errors)
                if failed == item.key
                else "",
            }
        )
    return rows


def _sections(rows, *, query: str, origin: str):
    """The rows by section of the catalog, filtered by text and origin on the server (#779)."""
    from .helpers import memory_filter

    matches = memory_filter(query)
    shown = [
        row
        for row in rows
        if (not origin or row["origin"] == origin) and matches(row["key"], row["env"], row["description"])
    ]
    return [
        {"id": group, "label": label, "rows": [row for row in shown if row["group"] == group]}
        for group, label, _ in SETTING_GROUPS
        if any(row["group"] == group for row in shown)
    ]


class IdentityForm(forms.Form):
    """Name and purpose of this instance (#708); the identifier itself never changes."""

    name = forms.CharField(label=gettext_lazy("Nome"), max_length=200, required=False)
    purpose = forms.CharField(
        label=gettext_lazy("Finalidade"), max_length=500, required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


def _filters(request):
    origin = request.GET.get("origem", "")
    return request.GET.get("q", "").strip()[:100], origin if origin in ORIGINS else ""


def _settings(request, state, *, form=None):
    """The keys by section, as ``instance-settings.html`` draws them."""
    cluster, replicated = is_cluster(), is_replicated()
    query, origin = _filters(request)
    # Without the agent there is no revision to write from: the page only reads. So it does while the
    # nodes change or the master key rotates.
    busy = state is not None and bool(state["applying"] or state["rotation"])
    rows = _rows(cluster or (replicated and (state is None or busy)), form, state)
    return {"sections": _sections(rows, query=query, origin=origin), "form": form, "state": state}


def _render(request, context, *, identity_form=None, status=200):
    from skeleton.system.instance_identity import instance_identity

    identity = instance_identity()
    identity_form = identity_form or IdentityForm(
        initial={"name": identity.name, "purpose": identity.purpose, "expected_revision": identity.revision}
    )
    query, origin = _filters(request)
    return render(
        request,
        "skeleton/web/platform/instance.html",
        {
            "platform_section": "instance",
            "query": query,
            "origin": origin,
            "origins": ORIGINS,
            "filtered": bool(query or origin),
            "cluster": is_cluster(),
            "replicated": is_replicated(),
            "identity": identity,
            "identity_form": identity_form,
            **context,
        },
        status=status,
    )


def _page(request, *, form=None, identity_form=None, status=200):
    """The whole page again, as the answer of a refused POST: with the keys, and what was wrong in one of them."""
    state = replicated_state() if is_replicated() else None
    return _render(request, _settings(request, state, form=form), identity_form=identity_form, status=status)


def _cluster_refusal() -> HttpResponse:
    return HttpResponse(
        gettext("instance_cluster_mode: no modo cluster a configuração vem do ambiente de cada nó."),
        status=409,
        content_type="text/plain; charset=utf-8",
    )


def _validate(key: str, value: str) -> None:
    """Catalog validation, plus the setup's privilege check for the runtime database."""
    CATALOG[key].clean(value)
    if key == "database_url":
        from skeleton.setup.database import DatabaseCheckError, validate_runtime

        try:
            validate_runtime(value)
        except DatabaseCheckError as error:
            raise ValueError(str(error)) from None


@platform_page
@require_http_methods(["GET", "HEAD"])
def instance(request):
    """With several nodes the keys come from the agent (#1528), so they arrive after the page."""
    if not is_replicated():
        return _render(request, _settings(request, None))
    query, origin = _filters(request)
    url = reverse("platform:instance-settings") + (
        "?" + urlencode({"q": query, "origem": origin}) if query or origin else ""
    )
    label, title = gettext("Consultando o agente de deployment…"), gettext("Ver as chaves")
    return _render(request, {"settings_region": deferred_region_html(url, request=request, label=label, title=title)})


@platform_page
@require_safe
def instance_settings(request):
    """The keys of an instance with several nodes: the latest revision, as the agent of this node has it."""
    state = replicated_state() if is_replicated() else None
    return render_fragment(
        request,
        "skeleton/web/platform/instance-settings.html",
        {"platform_section": "instance", **_settings(request, state)},
        title=gettext("Chaves da instância"),
        base_template="skeleton/web/platform/base.html",
        back_url=reverse("platform:instance"),
    )


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
def instance_setting(request):
    if is_cluster():
        return _cluster_refusal()
    form = SettingForm(request.POST)
    allowed = {"key", "action", "value", "csrfmiddlewaretoken"} | ({"expected_revision"} if is_replicated() else set())
    if set(request.POST) - allowed or not form.is_valid():
        return _page(request, form=form, status=400)
    revision = form.cleaned_data["expected_revision"]
    if is_replicated() and revision is None:
        return _page(request, form=form, status=400)
    key, action, value = form.cleaned_data["key"], form.cleaned_data["action"], form.cleaned_data["value"]
    origin = next(item.origin for item in resolve_instance_settings(settings.BASE_DIR) if item.key == key)
    if origin == ORIGIN_ENV:
        form.add_error("key", gettext("Esta chave vem do ambiente e não pode ser alterada aqui."))
        return _page(request, form=form, status=409)
    if action == "generate" and not CATALOG[key].keyring:
        form.add_error("key", gettext("Só um chaveiro pode ter a chave gerada: informe o valor."))
        return _page(request, form=form, status=400)
    if action == "generate" and value:
        form.add_error("value", gettext("Há um valor digitado: grave-o ou apague-o antes de gerar a chave."))
        return _page(request, form=form, status=400)
    if action == "clear" and not can_clear(CATALOG[key]):
        form.add_error("key", gettext("Esta chave é obrigatória: grave um novo valor em vez de voltar ao padrão."))
        return _page(request, form=form, status=409)
    source = f"platform:{request.user.pk}"
    try:
        if action == "clear":
            changed = clear_setting(settings.BASE_DIR, key, source=source, expected_revision=revision)
        elif action == "generate":
            generate_keyring(settings.BASE_DIR, key, source=source, expected_revision=revision)
            changed = True
        else:
            if CATALOG[key].secret and value == "":
                form.add_error("value", gettext("Informe o novo valor; o atual nunca é exibido."))
                return _page(request, form=form, status=400)
            _validate(key, value)
            write_setting(settings.BASE_DIR, key, value, source=source, expected_revision=revision)
            changed = True
    except KeyringExists as error:
        form.add_error("value", str(error))
        return _page(request, form=form, status=409)
    except ValueError as error:
        refused = agent_error(error)
        form.add_error("value", refused or str(error))
        return _page(request, form=form, status=409 if refused else 400)
    if changed:
        security_event("instance.setting_changed", reason_code=f"{action}:{key}", source=source)
        text = (
            gettext("%(key)s gravada. A mudança vale depois de aplicada nos nós.")
            if is_replicated()
            else gettext("%(key)s atualizada. A mudança vale depois do reinício da instância.")
        )
        messages.success(request, text % {"key": key})
    return redirect("platform:instance")


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
def instance_identity_update(request):
    """Rename the instance or describe its purpose, with CAS (#708)."""
    from django.core.exceptions import ValidationError

    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.system.instance_identity import update_instance_identity

    form = IdentityForm(request.POST)
    if not form.is_valid():
        return _page(request, identity_form=form, status=400)
    try:
        update_instance_identity(
            actor=request.user,
            name=form.cleaned_data["name"],
            purpose=form.cleaned_data["purpose"],
            expected_revision=form.cleaned_data["expected_revision"],
        )
    except ConcurrentUpdate:
        form.add_error(None, gettext("A identidade mudou. Atualize a página."))
        return _page(request, identity_form=form, status=409)
    except ValidationError as exc:
        from skeleton.web.forms import form_error

        form_error(form, exc)
        return _page(request, identity_form=form, status=400)
    messages.success(request, gettext("Identidade da instância atualizada."))
    return redirect("platform:instance")


def _describe_restart(request):
    if is_replicated():
        return applied_everywhere(replicated_state())
    return Confirmation(
        title=gettext("Reiniciar a instância"),
        message=gettext(
            "A instância para por alguns segundos e as mudanças de configuração passam a valer. Quem estiver "
            "usando perde a requisição em andamento e precisa recarregar a página."
        ),
        submit_label=gettext("Reiniciar agora"),
        cancel_url=reverse("platform:instance"),
        eyebrow=gettext("Configuração da instância"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "instance"},
    )


@platform_page
@confirmation_step(_describe_restart)
@require_http_methods(["POST"])
@recent_authentication_required
def instance_restart(request):
    from skeleton.setup.restart import request_restart

    if is_cluster():
        return _cluster_refusal()
    if is_replicated():
        from .instance_changes import apply_changes

        return apply_changes(request)
    how = request_restart()
    security_event("instance.restart_requested", reason_code=how, source=f"platform:{request.user.pk}")
    if how == "manual":
        messages.warning(request, gettext("Sem supervisor conhecido: reinicie o serviço para aplicar as mudanças."))
    else:
        messages.success(request, gettext("Reinício solicitado. A instância volta em alguns segundos."))
    return redirect("platform:instance")
