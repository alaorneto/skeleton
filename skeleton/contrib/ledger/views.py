"""Settings screens of the ledger (#1112): every read and write goes through ``LedgerService``.

The ledger is a library: it has no member pages and no menu entry. Posting, titles, recurrences
and reports are offered by the apps built on it, through ``LedgerService``. What stays here is the
organization's configuration, reached from Settings → Apps (``administration.screens``,
``organization_admin_only``: the core checks ``apps.manage`` before the view runs): the default
book, the period lock, the members' access and the chart of accounts. Every change carries the
revision it was based on, and a conflict comes back as a readable message.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID as UUIDValue

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.web.form_widgets import ChoiceCards, SearchSelect
from skeleton.web.views import tenant_page

from .service_api import LedgerService

if TYPE_CHECKING:
    from uuid import UUID

KINDS = (
    ("asset", gettext_lazy("Ativo")),
    ("liability", gettext_lazy("Passivo")),
    ("equity", gettext_lazy("Patrimônio líquido")),
    ("revenue", gettext_lazy("Receita")),
    ("expense", gettext_lazy("Despesa")),
)
KIND_CARDS = ChoiceCards(
    descriptions={
        "asset": gettext_lazy("Bens e direitos: caixa, bancos, valores a receber."),
        "liability": gettext_lazy("Obrigações: fornecedores, impostos, empréstimos."),
        "equity": gettext_lazy("Capital e resultados acumulados."),
        "revenue": gettext_lazy("Entradas do resultado: vendas e serviços."),
        "expense": gettext_lazy("Saídas do resultado: custos e despesas."),
    },
    icons={"asset": "building", "liability": "credit-card", "equity": "shield", "revenue": "arrow-down-tray"},
)


class BadParameter(Exception):
    """A value of the request that cannot be used: the reason and what the person does next."""

    def __init__(self, reason: str, advice: str) -> None:
        super().__init__(reason)
        self.reason, self.advice = reason, advice


def _service() -> LedgerService:
    return LedgerService()


def _conflict_text(error: Conflict) -> str:
    texts = {
        "stale_revision": gettext("O registro mudou desde que a página abriu. Atualize a página e tente de novo."),
        "period_locked": gettext("A data está num período travado do livro."),
        "account_not_bound": gettext("Vincule a chave da conta no plano de contas antes de continuar."),
        "already_reversed": gettext("Já estornado."),
        "managed_by_title": gettext(
            "Lançamentos de título só podem ser estornados pela baixa ou cancelamento do título."
        ),
        "title_settled": gettext("O título já está baixado."),
        "title_has_settlements": gettext("Estorne as baixas antes de cancelar o título."),
        "integrity_conflict": gettext("Já existe um registro com esses dados."),
        "live_references": gettext("O registro ainda é usado e não pode ser excluído."),
    }
    return texts.get(error.code, gettext("A operação conflita com o estado atual."))


def _default_book(request: HttpRequest) -> Any:
    try:
        books = _service().books(actor=request.user)
    except (Forbidden, NotFound):
        raise Http404 from None
    return next((book for book in books if book.is_default), None)


def _bad_request(request: HttpRequest, organization_id: UUID, error: BadParameter) -> HttpResponse:
    """What was wrong and what to do; nothing was written."""
    return render(
        request,
        "skeleton_ledger/bad_request.html",
        {"organization_id": organization_id, "reason": error.reason, "advice": error.advice},
        status=400,
    )


def _date(value: str | None, default: dt.date | None = None) -> dt.date | None:
    if value is None or value == "":
        return default
    try:
        parsed = dt.date.fromisoformat(value)
    except ValueError:
        raise BadParameter(
            gettext("A data da trava não existe ou está incompleta"),
            gettext("Escolha o dia no calendário do campo, ou deixe em branco para destravar."),
        ) from None
    if not 1900 <= parsed.year <= 2999:
        raise BadParameter(
            gettext("O ano %(year)s não é aceito na trava") % {"year": parsed.year},
            gettext("Escolha uma data entre 1900 e 2999."),
        )
    return parsed


def _set_choices(form: forms.Form, name: str, choices: list[tuple[str, str]]) -> None:
    field = form.fields[name]
    if not isinstance(field, forms.ChoiceField):
        raise TypeError(name)
    field.choices = choices


def _account_choices(accounts: list[Any], *, keep: Any = None) -> list[tuple[str, str]]:
    return [(str(item.sysid), f"{item.code} {item.name}") for item in accounts if keep is None or keep(item)]


def _apply_errors(form: forms.Form, error: InvalidInput) -> None:
    for field, texts in error.errors.items():
        name = field if field in form.fields else None
        for text in texts:
            form.add_error(name, text)


def _revision(request: HttpRequest) -> int:
    try:
        return int(request.POST.get("revision", ""))
    except ValueError:
        raise Http404 from None


# --------------------------------------------------------------------------- books and lock


@require_safe
@tenant_page()
def settings(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    try:
        books = _service().books(actor=request.user)
    except Forbidden:
        raise Http404 from None
    from skeleton.service_api.access import AccessService
    from skeleton.system.applications import application_state

    access, person = AccessService(), cast(Any, request.user)
    default = next((book for book in books if book.is_default), None)
    return render(
        request,
        "skeleton_ledger/settings.html",
        {
            "organization_id": organization_id,
            "books": books,
            "has_default": default is not None,
            "book": default,
            "members_read": "read" in access.member_table_access(actor=person, table_key="skeleton_ledger.book"),
            "can_grant": "access.manage" in access.capabilities(actor=person),
            "used_by": [application_state(label)["label"] for label in application_state("skeleton_ledger")["used_by"]],
        },
    )


@require_POST
@tenant_page()
@transaction.atomic
def default_book(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    basis = request.POST.get("basis", "")
    try:
        _service().create_default_book(actor=request.user, basis=basis)
    except (Forbidden, NotFound):
        raise Http404 from None
    except InvalidInput:
        messages.error(request, gettext("Escolha o regime do livro: caixa ou competência."))
    return redirect("skeleton_ledger:settings", organization_id=organization_id)


@require_POST
@tenant_page()
@transaction.atomic
def lock(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    try:
        locked_until = _date(request.POST.get("locked_until"))
    except BadParameter as error:
        return _bad_request(request, organization_id, error)
    try:
        _service().set_lock(actor=request.user, locked_until=locked_until, expected_revision=_revision(request))
    except (Forbidden, NotFound):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict_text(error))
    except InvalidInput:
        messages.error(request, gettext("A trava não mudou: escolha outra data."))
    else:
        messages.success(
            request,
            gettext("Período travado até %(day)s.") % {"day": date_format(locked_until, "d/m/Y")}
            if locked_until
            else gettext("Período destravado."),
        )
    return redirect("skeleton_ledger:settings", organization_id=organization_id)


@require_POST
@tenant_page()
@transaction.atomic
def member_access(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    from .services import grant_member_access

    try:
        added = grant_member_access(actor=request.user)
    except Forbidden:
        raise Http404 from None
    messages.success(
        request,
        gettext("Livros liberados para leitura dos membros.") if added else gettext("Os membros já tinham acesso."),
    )
    return redirect("skeleton_ledger:settings", organization_id=organization_id)


# --------------------------------------------------------------------------- chart of accounts


def _all_accounts(request: HttpRequest, *, book_id: UUID | None = None) -> list[Any]:
    found: list[Any] = []
    cursor = None
    while True:
        page = _service().accounts(actor=request.user, book_id=book_id, cursor=cursor, page_size=100)
        found.extend(page.items)
        cursor = page.next_cursor
        if cursor is None or len(found) >= 2000:
            return found


class AccountForm(forms.Form):
    sections = (
        (gettext_lazy("Conta"), (("code", 3), ("name", 9))),
        (gettext_lazy("Classificação"), ("kind", "parent", "is_group")),
    )

    code = forms.CharField(
        label=gettext_lazy("Código"),
        max_length=32,
        widget=forms.TextInput(attrs={"placeholder": "5.9"}),
        help_text=gettext_lazy("Ordena o plano."),
    )
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=150)
    kind = forms.ChoiceField(label=gettext_lazy("Tipo"), choices=KINDS, widget=KIND_CARDS)
    parent = forms.ChoiceField(
        label=gettext_lazy("Conta-grupo"),
        required=False,
        widget=SearchSelect,
        help_text=gettext_lazy("A conta que soma esta nos relatórios."),
    )
    is_group = forms.BooleanField(
        label=gettext_lazy("Conta-grupo"),
        required=False,
        help_text=gettext_lazy("Só agrupa outras contas e não recebe lançamentos."),
    )

    def __init__(self, *args: Any, accounts: list[Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        _set_choices(self, "parent", [("", "—"), *_account_choices(accounts, keep=lambda item: item.is_group)])


class CostCenterForm(forms.Form):
    sections = ((None, (("code", 3), ("name", 9))),)

    code = forms.CharField(label=gettext_lazy("Código"), max_length=32)
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=150)


@require_http_methods(["GET", "POST"])
@tenant_page()
def accounts(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    book = _default_book(request)
    if book is None:
        return redirect("skeleton_ledger:settings", organization_id=organization_id)
    found = _all_accounts(request)
    account_form = AccountForm(request.POST or None, accounts=found, prefix="account")
    center_form = CostCenterForm(request.POST or None, prefix="center")
    status = 200
    target = request.POST.get("form") if request.method == "POST" else None
    if request.method == "POST":
        try:
            with transaction.atomic():
                if target == "account" and account_form.is_valid():
                    data = account_form.cleaned_data
                    _service().create_account(
                        actor=request.user,
                        code=data["code"],
                        name=data["name"],
                        kind=data["kind"],
                        parent_id=data["parent"] or None,
                        is_group=data["is_group"],
                    )
                    messages.success(request, gettext("Conta criada."))
                    return redirect("skeleton_ledger:accounts", organization_id=organization_id)
                if target == "center" and center_form.is_valid():
                    _service().create_cost_center(
                        actor=request.user, code=center_form.cleaned_data["code"], name=center_form.cleaned_data["name"]
                    )
                    messages.success(request, gettext("Centro de custo criado."))
                    return redirect("skeleton_ledger:accounts", organization_id=organization_id)
        except (Forbidden, NotFound):
            raise Http404 from None
        except InvalidInput as error:
            _apply_errors(account_form if target == "account" else center_form, error)
        except Conflict as error:
            (account_form if target == "account" else center_form).add_error(None, _conflict_text(error))
        status = 400
    return render(
        request,
        "skeleton_ledger/accounts.html",
        {
            "organization_id": organization_id,
            "book": book,
            "accounts": found,
            "keys": _service().account_keys(actor=request.user),
            "centers": _service().cost_centers(actor=request.user),
            "account_form": account_form if target == "account" else AccountForm(accounts=found, prefix="account"),
            "center_form": center_form if target == "center" else CostCenterForm(prefix="center"),
        },
        status=status,
    )


@require_POST
@tenant_page()
@transaction.atomic
def apply_chart(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    try:
        created = _service().apply_chart(actor=request.user)
    except (Forbidden, NotFound):
        raise Http404 from None
    except InvalidInput:
        messages.error(request, gettext("Modelo de plano de contas desconhecido."))
    else:
        messages.success(request, gettext("Plano de contas aplicado: %(count)s contas criadas.") % {"count": created})
    return redirect("skeleton_ledger:accounts", organization_id=organization_id)


@require_POST
@tenant_page()
@transaction.atomic
def account_active(request: HttpRequest, organization_id: UUID, sysid: UUID) -> HttpResponse:
    active = request.POST.get("is_active") == "true"
    try:
        _service().update_account(
            actor=request.user, account_id=sysid, expected_revision=_revision(request), is_active=active
        )
    except (Forbidden, NotFound):
        raise Http404 from None
    except Conflict as error:
        messages.error(request, _conflict_text(error))
    except InvalidInput as error:
        messages.error(request, " ".join(text for texts in error.errors.values() for text in texts))
    else:
        messages.success(request, gettext("Conta ativada.") if active else gettext("Conta desativada."))
    return redirect("skeleton_ledger:accounts", organization_id=organization_id)


@require_POST
@tenant_page()
@transaction.atomic
def bind_key(request: HttpRequest, organization_id: UUID) -> HttpResponse:
    try:
        account_id = UUIDValue(request.POST.get("account", ""))
    except ValueError:
        messages.error(request, gettext("Escolha a conta."))
        return redirect("skeleton_ledger:accounts", organization_id=organization_id)
    try:
        _service().bind_key(actor=request.user, key=request.POST.get("key", ""), account_id=account_id)
    except (Forbidden, NotFound):
        raise Http404 from None
    except InvalidInput as error:
        messages.error(request, " ".join(text for texts in error.errors.values() for text in texts))
    else:
        messages.success(request, gettext("Chave vinculada."))
    return redirect("skeleton_ledger:accounts", organization_id=organization_id)
