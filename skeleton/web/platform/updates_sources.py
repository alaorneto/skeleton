"""Update sources and app publishers of the update screens (#1243)."""

import re

from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.system.releases import (
    PUBLISHER_ID,
    UPSTREAM_REPOSITORY,
    add_update_publisher,
    probe_update_source,
    remove_update_publisher,
    remove_update_source,
    restore_update_publishers,
    restore_update_sources,
    save_update_source,
    update_publishers,
    update_sources,
)
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import deferred_region_html

from .guards import platform_page
from .updates_common import DIGEST, PLATFORM, _context, _error, _panel, error_text
from .updates_forms import (
    PublisherConfirmForm,
    PublisherForm,
    SourceForm,
)
from .updates_text import (
    ERROR_TEXT,
    _text,
)


def _managed_source(listing, source_id):
    """The row of a source registered on the page, or None (the agent file's are read-only)."""
    for row in listing.get("sources") or ():
        if isinstance(row, dict) and row.get("origin") == "managed" and row.get("id") == source_id:
            return row
    return None


def _own_token(row):
    token = row.get("token") if isinstance(row, dict) else None
    return isinstance(token, dict) and token.get("own") is True


def _code_text(code):
    return ERROR_TEXT.get(code) if isinstance(code, str) else None


def _source_row(row, names):
    """What the page shows of a source: never a token, only whether it has one and when it changed (#1043)."""
    token = row.get("token") if isinstance(row.get("token"), dict) else None
    check = row.get("last_check") if isinstance(row.get("last_check"), dict) else None
    return {
        **row,
        "problem_text": _code_text(row.get("problem")),
        "token_state": None
        if token is None
        else {
            "uses": token.get("uses") if token.get("uses") in ("source", "default") else None,
            "changed_at": _text(token.get("changed_at"), 64),
            "changed_by": _actor_label(names, token.get("changed_by")),
        },
        "check": None
        if check is None
        else {
            "available": check.get("state") == "available",
            "error": _code_text(check.get("error_code")) or _text(check.get("error_code"), 64),
            "checked_at": _text(check.get("checked_at"), 64),
        },
    }


def _listing_url(request, tab):
    edit = request.GET.get("edit") if tab == "sources" else None
    query = {"edit": edit} if edit and re.fullmatch(r"[a-z][a-z0-9-]{0,31}", edit) else None
    return reverse(f"platform:updates-{tab}-panel", query=query)


def _listing_page(request, tab, title):
    region = deferred_region_html(_listing_url(request, tab), title=title)
    return render(request, f"skeleton/web/platform/updates/{tab}.html", _context(PLATFORM, tab, region=region))


def _listing_response(request, tab, context, *, status):
    if request.method == "POST":
        return render(request, f"skeleton/web/platform/updates/{tab}.html", context, status=status)
    return _panel(
        request,
        f"skeleton/web/platform/updates/{tab}-panel.html",
        context,
        title=gettext("Fontes") if tab == "sources" else gettext("Publicadores"),
        back=f"platform:updates-{tab}",
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET"])
@recent_authentication_required(allow_get=True)
def sources_panel(request):
    try:
        listing = update_sources(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        return _listing_error(request, "sources", exc)
    return _sources_page(request, listing=listing)


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET"])
@recent_authentication_required(allow_get=True)
def publishers_panel(request):
    try:
        listing = update_publishers(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        return _listing_error(request, "publishers", exc)
    return _publishers_page(request, listing=listing)


def _listing_error(request, tab, exc):
    return _panel(
        request,
        "skeleton/web/platform/updates/listing-error.html",
        {"error": error_text(exc)[0], "retry_url": _listing_url(request, tab)},
        title=gettext("Fontes") if tab == "sources" else gettext("Publicadores"),
        back=f"platform:updates-{tab}",
    )


def _sources_page(request, form=None, *, listing=None, status=200):
    listing = listing or {}
    rows = [row for row in listing.get("sources") or () if isinstance(row, dict)]
    publishers = [value for value in listing.get("publishers", []) if isinstance(value, str)]
    private_available = bool(listing.get("private_available"))
    editing = _managed_source(listing, request.GET.get("edit")) if request.method == "GET" else None
    if form is None and publishers:
        initial = {"channel": "stable"}
        if editing is not None:
            initial.update(
                source_id=editing["id"],
                repository=editing.get("github"),
                publisher=editing.get("publisher"),
                private=bool(editing.get("private")),
            )
        elif not any(row.get("type") == "github" for row in rows):
            initial.update(source_id="skeleton", repository=UPSTREAM_REPOSITORY)
        form = SourceForm(
            initial=initial,
            publishers=publishers,
            private_available=private_available,
            has_token=_own_token(editing),
        )
    names = _emails(row.get("token", {}).get("changed_by") for row in rows if isinstance(row.get("token"), dict))
    return _listing_response(
        request,
        "sources",
        _context(
            PLATFORM,
            "sources",
            sources=[_source_row(row, names) for row in rows],
            source_form=form if publishers else None,
            editing=editing,
            publishers=publishers,
            default_token=listing.get("default_token") is True,
            listing_loaded=bool(listing),
            listing_error=ERROR_TEXT.get(listing.get("error")) if isinstance(listing.get("error"), str) else None,
            restorable=listing.get("error") == "invalid_managed_sources",
        ),
        status=status,
    )


def _probe_message(request, source_id):
    """Read the source just saved, with its token, and say how it answered (#1043); never the token."""
    try:
        result = probe_update_source(user=request.user, source_id=source_id)
    except (ValueError, RuntimeError, OSError):
        messages.success(request, gettext("Fonte salva. Ela passa a ser consultada em Verificar agora."))
        return
    if isinstance(result, dict) and result.get("state") == "available":
        messages.success(request, gettext("Fonte salva. O agente leu o repositório com o token desta fonte."))
        return
    code = result.get("error_code") if isinstance(result, dict) else None
    messages.warning(
        request,
        gettext("Fonte salva, mas a leitura do repositório falhou: %(reason)s")
        % {"reason": _code_text(code) or _text(code, 64) or gettext("motivo desconhecido.")},
    )


@platform_page(capability="updates.operate", writes=True)
@sensitive_post_parameters("token")
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def sources(request):
    """The release sources the agent consults; registering one changes only where it looks (#499).

    A private source may get its own read token (#1043): a write-only field, handed to the agent
    once and never shown again; saving it reads the repository at once to say whether it works.
    """
    if request.method != "POST":
        return _listing_page(request, "sources", gettext("Ver as fontes"))
    try:
        listing = update_sources(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _sources_page(request)
    form = SourceForm(
        request.POST,
        publishers=[value for value in listing.get("publishers", []) if isinstance(value, str)],
        private_available=bool(listing.get("private_available")),
        has_token=_own_token(_managed_source(listing, request.POST.get("source_id"))),
    )
    if not form.is_valid():
        return _sources_page(request, form, listing=listing, status=400)
    private = form.cleaned_data.get("private", False)
    try:
        save_update_source(
            user=request.user,
            source_id=form.cleaned_data["source_id"],
            repository=form.cleaned_data["repository"],
            publisher=form.cleaned_data["publisher"],
            channel=form.cleaned_data["channel"],
            private=private,
            token=form.cleaned_data.get("token") or None,
            remove_token=form.cleaned_data.get("remove_token", False),
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _sources_page(request, form, listing=listing, status=400)
    if private:
        _probe_message(request, form.cleaned_data["source_id"])
    else:
        messages.success(request, gettext("Fonte salva. Ela passa a ser consultada em Verificar agora."))
    return redirect("platform:updates-sources")


def _describe_remove_source(request):
    """Removing a release source is confirmed: the agent stops reading it, and so do the checks (#955)."""
    source_id = request.GET.get("source_id", "")
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", source_id):
        raise Http404
    return Confirmation(
        title=gettext("Remover fonte de releases"),
        subject=source_id,
        message=gettext(
            "O agente deixa de consultar esta fonte, e as versões dela somem de Verificar agora. Para voltar, "
            "cadastre a fonte de novo com o repositório e o publicador."
        ),
        submit_label=gettext("Remover fonte"),
        cancel_url=reverse("platform:updates-sources"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"source_id": source_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_remove_source)
@require_http_methods(["POST"])
@recent_authentication_required
def remove_source(request):
    source_id = request.POST.get("source_id", "")
    if not re.fullmatch("[a-z][a-z0-9-]{0,31}", source_id):
        return HttpResponse(gettext("Identificador de fonte inválido."), status=400)
    try:
        remove_update_source(user=request.user, source_id=source_id)
        messages.success(request, gettext("Fonte removida."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-sources")


def _describe_restore(kind):
    """Bringing back the last valid list (#1235) is confirmed: it replaces what the agent can no longer read."""
    sources = kind == "sources"
    page = "platform:updates-sources" if sources else "platform:updates-publishers"

    def describe(request):
        return Confirmation(
            title=gettext("Restaurar a última versão válida"),
            subject=gettext("Fontes de releases") if sources else gettext("Publicadores confiáveis"),
            message=(
                gettext(
                    "O agente volta à última lista de fontes que ele mesmo gravou e conferiu. O arquivo ilegível "
                    "fica guardado em quarentena, sem ser apagado. Se não houver cópia válida, a lista recomeça "
                    "vazia e as fontes cadastradas aqui precisam ser cadastradas de novo."
                )
                if sources
                else gettext(
                    "O agente volta à última lista de publicadores de aplicativos que ele mesmo gravou e conferiu. "
                    "O arquivo ilegível fica guardado em quarentena, sem ser apagado. Se não houver cópia válida, "
                    "a lista recomeça vazia e os publicadores precisam ser cadastrados de novo."
                )
            ),
            submit_label=gettext("Restaurar"),
            cancel_url=reverse(page),
            eyebrow=gettext("Atualizações da plataforma"),
            template=PLATFORM_TEMPLATE,
            context={"platform_section": "updates"},
        )

    return describe


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_restore("sources"))
@require_http_methods(["POST"])
@recent_authentication_required
def restore_sources(request):
    try:
        restore_update_sources(user=request.user)
        messages.success(request, gettext("Lista de fontes restaurada."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-sources")


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_restore("publishers"))
@require_http_methods(["POST"])
@recent_authentication_required
def restore_publishers(request):
    try:
        restore_update_publishers(user=request.user)
        messages.success(request, gettext("Lista de publicadores restaurada."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-publishers")


def _uuid_key(value):
    from uuid import UUID

    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


def _emails(values):
    """The e-mail of each identifier that is still an account; the others stay out."""
    from .helpers import _model

    ids = {key for key in map(_uuid_key, values) if key is not None}
    if not ids:
        return {}
    return dict(_model("sk_accounts.User").objects.filter(pk__in=ids).values_list("pk", "email"))


def _actor_names(listing):
    """The e-mail of each actor of the list and the history that is still an account (#1042)."""
    values = [entry.get("actor_id") for entry in listing.get("history") or () if isinstance(entry, dict)]
    values += [row.get("added_by") for row in listing.get("publishers") or () if isinstance(row, dict)]
    return _emails(values)


def _actor_label(names, value):
    key = _uuid_key(value)
    return names.get(key) or (str(key) if key else None)


def _fingerprint(value):
    return value if isinstance(value, str) and DIGEST.fullmatch(value) else None


def _publisher_rows(listing, names):
    rows = []
    for row in listing.get("publishers") or ():
        if not isinstance(row, dict) or not _text(row.get("id"), 64):
            continue
        rows.append(
            {
                "id": row["id"],
                "origin": "managed" if row.get("origin") == "managed" else "config",
                "fingerprint": _fingerprint(row.get("fingerprint")),
                "added_by": _actor_label(names, row.get("added_by")),
                "added_at": _text(row.get("added_at"), 64),
                "sources": [value for value in row.get("sources") or () if _text(value, 32)],
            }
        )
    return rows


def _history_rows(listing, names):
    rows = []
    for entry in (listing.get("history") or ())[:50]:
        if not isinstance(entry, dict) or entry.get("action") not in ("add", "remove"):
            continue
        rows.append(
            {
                "at": _text(entry.get("at"), 64),
                "action": entry["action"],
                "id": _text(entry.get("id"), 64) or "—",
                "fingerprint": _fingerprint(entry.get("fingerprint")),
                "actor": _actor_label(names, entry.get("actor_id")) or "—",
            }
        )
    return rows


def _reserved_publishers(listing):
    """The publishers of the agent file: never registered, replaced or withdrawn here."""
    return [
        row.get("id")
        for row in listing.get("publishers") or ()
        if isinstance(row, dict) and row.get("origin") == "config"
    ]


def _publishers_page(request, form=None, *, listing=None, review=None, status=200):
    listing = listing if isinstance(listing, dict) else {}
    names = _actor_names(listing)
    enabled = listing.get("enabled") is True
    if form is None and enabled and review is None:
        form = PublisherForm(reserved=_reserved_publishers(listing))
    error = listing.get("error")
    return _listing_response(
        request,
        "publishers",
        _context(
            PLATFORM,
            "publishers",
            publishers=_publisher_rows(listing, names),
            history=_history_rows(listing, names),
            publisher_form=form if enabled and review is None else None,
            review=review,
            enabled=enabled,
            listing_loaded=bool(listing),
            listing_error=ERROR_TEXT.get(error) if isinstance(error, str) else None,
            restorable=enabled and error == "invalid_managed_publishers",
        ),
        status=status,
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def publishers(request):
    """Trusted publishers (#1042): the agent file's, read-only, and the app publishers registered here.

    Registering takes two POSTs: the key, then the explicit check of its SHA-256 fingerprint. The key
    goes to the agent and nothing of it stays in the web; a private key is refused before that.
    """
    if request.method != "POST":
        return _listing_page(request, "publishers", gettext("Ver os publicadores"))
    try:
        listing = update_publishers(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _publishers_page(request)
    if listing.get("enabled") is not True:
        # The page already says the operator turned it off (#1119): no second message.
        return _publishers_page(request, listing=listing, status=400)
    if request.POST.get("step") != "confirm":
        form = PublisherForm(request.POST, reserved=_reserved_publishers(listing))
        if not form.is_valid():
            return _publishers_page(request, form, listing=listing, status=400)
        confirm = PublisherConfirmForm(
            initial={
                "publisher_id": form.cleaned_data["publisher_id"],
                "public_key": form.cleaned_data["public_key"],
                "fingerprint": form.fingerprint,
            }
        )
        review = {"id": form.cleaned_data["publisher_id"], "fingerprint": form.fingerprint, "form": confirm}
        return _publishers_page(request, listing=listing, review=review)
    confirm = PublisherConfirmForm(request.POST)
    if not confirm.is_valid():
        if confirm.non_field_errors() or not {"publisher_id", "fingerprint"} <= set(confirm.cleaned_data):
            messages.error(request, " ".join(confirm.non_field_errors()) or gettext("Pedido inválido."))
            return _publishers_page(request, listing=listing, status=400)
        review = {
            "id": confirm.cleaned_data["publisher_id"],
            "fingerprint": confirm.cleaned_data["fingerprint"],
            "form": confirm,
        }
        return _publishers_page(request, listing=listing, review=review, status=400)
    if confirm.cleaned_data["publisher_id"] in _reserved_publishers(listing):
        messages.error(
            request, gettext("Este publicador já está aprovado no arquivo do agente e não pode ser cadastrado aqui.")
        )
        return _publishers_page(request, listing=listing, status=400)
    try:
        add_update_publisher(
            user=request.user,
            publisher_id=confirm.cleaned_data["publisher_id"],
            public_key=confirm.cleaned_data["public_key"],
            fingerprint=confirm.cleaned_data["fingerprint"],
        )
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return _publishers_page(request, listing=listing, status=400)
    messages.success(
        request, gettext("Publicador cadastrado. Ele já pode ser escolhido numa fonte e assinar aplicativos.")
    )
    return redirect("platform:updates-publishers")


def _describe_remove_publisher(request):
    """Withdrawing a publisher is confirmed: its sources stop, installed apps stop receiving updates (#1042)."""
    publisher_id = request.GET.get("publisher_id", "")
    if not PUBLISHER_ID.fullmatch(publisher_id):
        raise Http404
    return Confirmation(
        title=gettext("Retirar publicador"),
        subject=publisher_id,
        message=gettext(
            "O agente deixa de aceitar pacotes e índices assinados por este publicador. As fontes que usam o "
            "publicador ficam indisponíveis, com o motivo. Os aplicativos já instalados continuam rodando, mas não "
            "recebem atualização dele até que seja cadastrado de novo."
        ),
        submit_label=gettext("Retirar publicador"),
        cancel_url=reverse("platform:updates-publishers"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"publisher_id": publisher_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_remove_publisher)
@require_http_methods(["POST"])
@recent_authentication_required
def remove_publisher(request):
    publisher_id = request.POST.get("publisher_id", "")
    if not PUBLISHER_ID.fullmatch(publisher_id):
        return HttpResponse(gettext("Identificador de publicador inválido."), status=400)
    try:
        remove_update_publisher(user=request.user, publisher_id=publisher_id)
        messages.success(request, gettext("Publicador retirado."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates-publishers")
