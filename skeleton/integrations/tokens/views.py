"""Token pages (#47): ``/profile/tokens/`` and ``/o/<org>/integrations/service-accounts/``.

Only a session reaches them (HTML ignores Bearer headers). Every POST needs CSRF and a
recent authentication. The token text is rendered once, on a page that is never cached;
lists show prefix, name, scopes, validity and last use, never the secret.
"""

from __future__ import annotations

from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import add_never_cache_headers, never_cache
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.integrations.webhooks.views import integrations_page
from skeleton.tenancy.context import current_context
from skeleton.web.confirm import Confirmation, confirmation_step

from . import services
from .models import ApiToken
from .scopes import named_scopes, table_scopes

TEMPLATES = "skeleton/integrations/tokens/"


ACTION_LABELS = {
    "read": gettext_lazy("Ler"),
    "create": gettext_lazy("Criar"),
    "update": gettext_lazy("Alterar"),
    "delete": gettext_lazy("Remover"),
    "restore": gettext_lazy("Restaurar"),
}


def scope_choices(*, feed: bool = False):
    """The scopes grouped by table, each action by its name (#957); the value stays the scope code."""
    from skeleton.system.registry import get_spec

    named = [(scope.name, f"{scope.description} ({scope.name})") for scope in named_scopes() if scope.feed == feed]
    if feed:
        return named
    groups: dict[str, list[tuple[str, str]]] = {}
    for scope in table_scopes():
        table, _, action = scope.rpartition(":")
        groups.setdefault(table, []).append((scope, str(ACTION_LABELS.get(action, action))))
    choices: list = []
    for table, options in groups.items():
        spec = get_spec(table)
        label = str(spec.label or spec.model._meta.verbose_name_plural) if spec is not None else table
        choices.append((f"{label} ({table})", options))
    if named:
        choices.append((gettext("Outros escopos"), named))
    return choices


def scope_labels(scopes) -> list[str]:
    """The scopes of a token as the form names them: "Projetos: ler, alterar"; an unknown one keeps its code."""
    from skeleton.system.registry import all_specs

    specs = {spec.model._meta.label_lower: spec for spec in all_specs()}
    named = {scope.name: str(scope.description) for scope in named_scopes()}
    tables: dict[str, list[str]] = {}
    labels = []
    for scope in scopes:
        table, _, action = scope.rpartition(":")
        spec = specs.get(table) if scope not in named else None
        if spec is None or action not in ACTION_LABELS:
            labels.append(named.get(scope, scope))
            continue
        name = str(spec.label or spec.model._meta.verbose_name_plural)
        if name not in tables:
            labels.append(name)
        tables.setdefault(name, []).append(str(ACTION_LABELS[action]).lower())
    return [f"{label}: {', '.join(tables[label])}" if label in tables else label for label in labels]


class TokenForm(forms.Form):
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=150,
        help_text=gettext_lazy("Para reconhecer o token na lista, como “Integração do ERP”."),
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    scopes = forms.MultipleChoiceField(
        label=gettext_lazy("Escopos"),
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("O que o token pode fazer, por tabela. Escolha só o necessário."),
    )
    days = forms.IntegerField(label=gettext_lazy("Validade (dias)"), min_value=1, initial=90)
    sections = ((None, (("name", 9), ("days", 3), "scopes")),)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["scopes"].choices = scope_choices()
        self.fields["days"].widget.attrs["max"] = services.max_days()
        self.fields["days"].help_text = gettext("No máximo %(value1)s dias.") % {"value1": services.max_days()}

    def clean_days(self):
        days = self.cleaned_data["days"]
        if days > services.max_days():
            raise forms.ValidationError(gettext("No máximo %(value1)s dias.") % {"value1": services.max_days()})
        return days

    def expires_at(self):
        return timezone.now() + timedelta(days=self.cleaned_data["days"])


class RevisionForm(forms.Form):
    revision = forms.IntegerField(min_value=1)


def _apply_error(form, error):
    from skeleton.web.forms import form_error

    form_error(form, error, field_map={"expires_at": "days"})
    return 400


def _token_page(request, issued, *, done_url, origin):
    """The only page that ever shows a token: never cached, with what it is good for beside it."""
    context = {
        "token": issued.token,
        "text": issued.text,
        "scopes": scope_labels(issued.token.scopes),
        "done_url": done_url,
        "breadcrumbs": [{"label": origin, "url": done_url}, {"label": gettext("Token criado"), "url": ""}],
    }
    response = render(request, TEMPLATES + "issued.html", context)
    response.status_code = 201
    add_never_cache_headers(response)
    return response


def _rows(tokens, revoke_url):
    """Tokens for the table: never the digest, plus the revoke URL of each row."""
    from .activity import last_used

    rows = list(tokens)
    used = last_used(token.pk for token in rows)
    now = timezone.now()
    for token in rows:
        token.revoke_url = revoke_url(token)
        token.last_used_at = used.get(token.pk)
        token.scope_labels = scope_labels(token.scopes)
        token.usable = services.is_usable(token, now=now)  # Shown as "Inválido" when it no longer authenticates.
    return rows


# --------------------------------------------------------------------------- personal tokens


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def personal_tokens(request):
    if request.user.account_type != "human":
        raise Http404
    form = TokenForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    issued = services.issue_personal_token(
                        actor=request.user,
                        name=form.cleaned_data["name"],
                        scopes=form.cleaned_data["scopes"],
                        expires_at=form.expires_at(),
                    )
            except ValidationError as exc:
                status = _apply_error(form, exc)
            except PermissionDenied:
                return redirect("mfa_index")
            else:
                from django.urls import reverse

                return _token_page(
                    request, issued, done_url=reverse("integrations:personal-tokens"), origin=gettext("Tokens de API")
                )
        else:
            status = 400
    from django.urls import reverse

    tokens = _rows(
        services.personal_tokens(request.user),
        lambda token: reverse("integrations:personal-token-revoke", args=[token.pk]),
    )
    context = {"form": form, "tokens": tokens, "now": timezone.now()}
    return render(request, TEMPLATES + "personal.html", context, status=status)


def _revoke_confirmation(token, *, cancel_url, organization_id=None):
    """Revoking cannot be undone (#955): a new token has another secret."""
    return Confirmation(
        title=gettext("Revogar token"),
        subject=token.name,
        message=gettext(
            "O token deixa de valer na próxima requisição, e quem o usa recebe erro de autenticação. "
            "Para voltar a integrar, emita outro token."
        ),
        submit_label=gettext("Revogar token"),
        cancel_url=cancel_url,
        hidden={"revision": token.revision},
        context={"organization_id": organization_id} if organization_id else {},
    )


def _describe_personal_revoke(request, sysid):
    from django.urls import reverse

    if request.user.account_type != "human":
        raise Http404
    token = services.personal_tokens(request.user).filter(pk=sysid).first()
    if token is None:
        raise Http404
    return _revoke_confirmation(token, cancel_url=reverse("integrations:personal-tokens"))


@login_required
@never_cache
@confirmation_step(_describe_personal_revoke)
@require_POST
@recent_authentication_required
@transaction.atomic
def personal_token_revoke(request, sysid):
    form = RevisionForm(request.POST)
    if not form.is_valid():
        raise Http404
    try:
        with transaction.atomic():
            services.revoke_token(actor=request.user, token_id=sysid, expected_revision=form.cleaned_data["revision"])
    except ApiToken.DoesNotExist:
        raise Http404 from None
    except ConcurrentUpdate:
        messages.error(request, gettext("O token mudou. Atualize a página antes de tentar novamente."))
        return redirect("integrations:personal-tokens")
    messages.success(request, gettext("Token revogado."))
    return redirect("integrations:personal-tokens")


# --------------------------------------------------------------------------- service accounts


class ServiceAccountForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=150)


def _accounts():
    from skeleton.accounts.models import AccountType, User

    return User.objects.filter(
        account_type=AccountType.SERVICE, service_organization_id=current_context().organization_id
    ).order_by("-is_active", "first_name", "sysid")


def _account(sysid):
    account = _accounts().filter(pk=sysid).first()
    if account is None:
        raise Http404
    return account


@integrations_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def service_accounts(request, organization_id):
    from skeleton.accounts.services import create_service_account

    form = ServiceAccountForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    account = create_service_account(actor=request.user, name=form.cleaned_data["name"])
            except ValidationError as exc:
                status = _apply_error(form, exc)
            else:
                messages.success(request, gettext("Conta de serviço criada."))
                return redirect("integrations:service-account", organization_id=organization_id, sysid=account.pk)
        else:
            status = 400
    from skeleton.web.views import pagination

    rows = pagination(request, _accounts())
    return render(
        request,
        TEMPLATES + "service_accounts.html",
        {"organization_id": organization_id, "accounts": rows, "rows": rows, "form": form},
        status=status,
    )


@integrations_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def service_account(request, organization_id, sysid):
    from django.urls import reverse

    account = _account(sysid)
    form = TokenForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid() and account.is_active:
            try:
                with transaction.atomic():
                    issued = services.issue_service_token(
                        actor=request.user,
                        account=account,
                        name=form.cleaned_data["name"],
                        scopes=form.cleaned_data["scopes"],
                        expires_at=form.expires_at(),
                    )
            except ValidationError as exc:
                status = _apply_error(form, exc)
            except PermissionDenied:
                return redirect("mfa_index")
            else:
                done = reverse(
                    "integrations:service-account", kwargs={"organization_id": organization_id, "sysid": sysid}
                )
                return _token_page(request, issued, done_url=done, origin=account.first_name or account.email)
        else:
            status = 400
    tokens = _rows(
        services.service_tokens(organization_id, account=account),
        lambda token: reverse(
            "integrations:service-token-revoke",
            kwargs={"organization_id": organization_id, "sysid": sysid, "token_id": token.pk},
        ),
    )
    return render(
        request,
        TEMPLATES + "service_account.html",
        {"organization_id": organization_id, "account": account, "tokens": tokens, "form": form, "now": timezone.now()},
        status=status,
    )


def _describe_deactivate(request, organization_id, sysid):
    from django.urls import reverse

    account = _account(sysid)
    return Confirmation(
        title=gettext("Desativar a conta de serviço"),
        subject=account.first_name or account.email,
        message=gettext(
            "A conta perde os papéis, grupos e concessões, e todos os tokens dela deixam de valer na próxima "
            "requisição. As integrações que a usam param de funcionar."
        ),
        submit_label=gettext("Desativar conta"),
        cancel_url=reverse(
            "integrations:service-account", kwargs={"organization_id": organization_id, "sysid": account.pk}
        ),
        context={"organization_id": organization_id},
    )


@integrations_page
@confirmation_step(_describe_deactivate)
@require_POST
@recent_authentication_required
@transaction.atomic
def service_account_deactivate(request, organization_id, sysid):
    from skeleton.accounts.services import deactivate_service_account

    deactivate_service_account(actor=request.user, user=_account(sysid))
    messages.success(request, gettext("Conta de serviço desativada; os tokens dela deixaram de valer."))
    return redirect("integrations:service-account", organization_id=organization_id, sysid=sysid)


def _describe_service_revoke(request, organization_id, sysid, token_id):
    from django.urls import reverse

    token = services.service_tokens(organization_id, account=_account(sysid)).filter(pk=token_id).first()
    if token is None:
        raise Http404
    return _revoke_confirmation(
        token,
        cancel_url=reverse("integrations:service-account", kwargs={"organization_id": organization_id, "sysid": sysid}),
        organization_id=organization_id,
    )


@integrations_page
@confirmation_step(_describe_service_revoke)
@require_POST
@recent_authentication_required
@transaction.atomic
def service_token_revoke(request, organization_id, sysid, token_id):
    account = _account(sysid)
    form = RevisionForm(request.POST)
    if (
        not form.is_valid()
        or not services.service_tokens(organization_id, account=account).filter(pk=token_id).exists()
    ):
        raise Http404
    try:
        with transaction.atomic():
            services.revoke_token(
                actor=request.user, token_id=token_id, expected_revision=form.cleaned_data["revision"]
            )
    except ApiToken.DoesNotExist:
        raise Http404 from None
    except ConcurrentUpdate:
        messages.error(request, gettext("O token mudou. Atualize a página antes de tentar novamente."))
    else:
        messages.success(request, gettext("Token revogado."))
    return redirect("integrations:service-account", organization_id=organization_id, sysid=sysid)
