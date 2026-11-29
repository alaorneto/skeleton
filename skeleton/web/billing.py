"""The organization's billing pages (/o/<org>/billing/), over ``BillingService`` (#404).

Reading needs ``billing.view``; every change needs ``billing.manage``. The pages stay
reachable while the organization's access is limited (the ``billing`` segment is exempt in
the tenant middleware), because they are how the account is settled. Paying an invoice
redirects to the provider's hosted page; it runs without the organization lock, so no row is
locked while the provider is called.
"""

from __future__ import annotations

import re
from uuid import UUID

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST, require_safe

from skeleton.access.capabilities import BILLING_MANAGE, BILLING_VIEW, has_capability
from skeleton.service_api import errors as service_errors
from skeleton.service_api.billing import BillingService
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.views import tenant_page

TERMS_VERSION = "1"
ACTIONS = frozenset({"contract", "remove", "cancel", "resume", "voucher", "account"})


def _overview_url(organization_id):
    return reverse("billing-overview", kwargs={"organization_id": organization_id})


def _meter_rows(statuses):
    """The contracted meters of the period with the share of the limit used (#525); unlimited ones are left out."""
    rows = []
    for status in statuses:
        if status.overage == "unlimited":
            continue
        bound = status.limit if status.limit else status.included
        percent = min(100, status.used * 100 // bound) if bound else 0
        rows.append({"status": status, "percent": percent, "bound": bound})
    return rows


def _usage_by_app():
    from skeleton.billing.models import UsageSnapshot

    snapshot = UsageSnapshot.objects.order_by("-day").first()
    return sorted((snapshot.by_app or {}).items()) if snapshot else []


_TAX_ID_CHARS = re.compile(r"[.\-/\s]")
_CNPJ = re.compile(r"[0-9A-Z]{12}[0-9]{2}")
CPF_WEIGHTS = (range(10, 1, -1), range(11, 1, -1))
CNPJ_WEIGHTS = ((5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2), (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2))


def _check_digit(values, weights):
    rest = sum(value * weight for value, weight in zip(values, weights, strict=True)) % 11
    return 0 if rest < 2 else 11 - rest


def tax_id_problem(value):
    """The message for a Brazilian CPF or CNPJ that does not check, or ``""`` when it is valid.

    Module 11 check digits; the CNPJ may be alphanumeric (each character counts as its code
    minus 48, the rule of the Receita Federal from July 2026).
    """
    compact = _TAX_ID_CHARS.sub("", value).upper()
    if compact.isdigit() and len(compact) == 11:
        digits = [int(char) for char in compact]
        if len(set(compact)) == 1:
            return gettext("CPF com todos os dígitos iguais não existe. Confira o número.")
        first = _check_digit(digits[:9], CPF_WEIGHTS[0])
        second = _check_digit([*digits[:9], first], CPF_WEIGHTS[1])
        if digits[9:] != [first, second]:
            return gettext("Os dígitos verificadores do CPF não batem. Confira o número.")
        return ""
    if len(compact) == 14 and _CNPJ.fullmatch(compact):
        values = [ord(char) - 48 for char in compact]
        if len(set(compact)) == 1:
            return gettext("CNPJ com todos os caracteres iguais não existe. Confira o número.")
        first = _check_digit(values[:12], CNPJ_WEIGHTS[0])
        second = _check_digit([*values[:12], first], CNPJ_WEIGHTS[1])
        if values[12:] != [first, second]:
            return gettext("Os dígitos verificadores do CNPJ não batem. Confira o número.")
        return ""
    return gettext(
        "Informe um CPF (11 dígitos) ou um CNPJ (14 caracteres); sem a pontuação, foram %(count)s caracteres."
    ) % {"count": len(compact)}


class BillingAccountForm(forms.Form):
    """Who pays (#947): validated here, before the service, and shown again with the errors."""

    legal_name = forms.CharField(
        label=gettext_lazy("Razão social ou nome"),
        max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "organization"}),
    )
    country = forms.CharField(
        label=gettext_lazy("País"),
        max_length=2,
        min_length=2,
        initial="BR",
        help_text=gettext_lazy("Código de duas letras, como BR."),
        widget=forms.TextInput(
            attrs={
                "autocomplete": "country",
                "placeholder": "BR",
                "pattern": "[A-Za-z]{2}",
                "autocapitalize": "characters",
            }
        ),
    )
    billing_email = forms.EmailField(
        label=gettext_lazy("E-mail de cobrança"),
        max_length=254,
        help_text=gettext_lazy("Recebe as faturas e os avisos de pagamento."),
        widget=forms.EmailInput(attrs={"autocomplete": "email", "placeholder": "financeiro@empresa.com.br"}),
    )
    tax_id = forms.CharField(
        label=gettext_lazy("CPF ou CNPJ"),
        max_length=32,
        required=False,
        help_text=gettext_lazy(
            "Com ou sem pontuação. Fora do Brasil, o número fiscal do país. Alguns meios de pagamento exigem."
        ),
        widget=forms.TextInput(
            attrs={"autocomplete": "off", "placeholder": "00.000.000/0000-00", "spellcheck": "false"}
        ),
    )
    sections = ((None, (("legal_name", 8), ("country", 4), ("billing_email", 6), ("tax_id", 6))),)

    def clean_country(self):
        country = self.cleaned_data["country"].strip().upper()
        if not country.isalpha() or not country.isascii():
            raise forms.ValidationError(gettext("Use as duas letras do código do país, como BR."))
        return country

    def clean(self):
        cleaned = super().clean()
        tax_id = (cleaned.get("tax_id") or "").strip()
        if tax_id and cleaned.get("country", "BR") == "BR":
            problem = tax_id_problem(tax_id)
            if problem:
                self.add_error("tax_id", problem)
        return cleaned


def _account_form(account, data=None):
    initial = {}
    if account is not None:
        initial = {
            "legal_name": account.legal_name,
            "billing_email": account.billing_email,
            "tax_id": account.tax_id,
            "country": account.country or "BR",
        }
    return BillingAccountForm(data, initial=initial)


def _overview_page(request, organization_id, *, account_form=None, status=200):
    from skeleton.billing import engine

    service = BillingService()
    actor = request.user
    subscription = service.subscription(actor=actor)
    account = engine.account()
    return render(
        request,
        "skeleton/web/billing.html",
        {
            "organization_id": organization_id,
            "access": service.access_state(actor=actor),
            "subscription": subscription,
            "invoices": service.list_invoices(actor=actor).items,
            "offers": service.offers(actor=actor),
            "storage": service.storage_allowance(actor=actor),
            "usage_by_app": _usage_by_app(),
            "meters": _meter_rows(service.usage(actor=actor)),
            "account": account,
            "account_form": account_form or _account_form(account),
            "can_manage": has_capability(actor, BILLING_MANAGE),
            "terms_version": TERMS_VERSION,
        },
        status=status,
    )


@tenant_page(capability=BILLING_VIEW)
@require_safe
def billing_overview(request, organization_id):
    return _overview_page(request, organization_id)


def _uuid(value):
    try:
        return UUID(str(value))
    except ValueError:
        raise Http404 from None


def _describe_billing_action(request, organization_id, action):
    """Cancelling the subscription (#769) and removing an item (#955) are confirmed; the rest posts directly."""
    if action == "remove":
        return _describe_item_removal(request, organization_id)
    if action != "cancel":
        return None
    return Confirmation(
        title=gettext("Cancelar a assinatura"),
        message=gettext(
            "A assinatura termina no fim do período já pago. Depois disso, a organização fica sem os planos e as "
            "apps contratadas. Até lá, você pode desfazer o cancelamento."
        ),
        submit_label=gettext("Cancelar a assinatura"),
        cancel_url=_overview_url(organization_id),
        context={"organization_id": organization_id},
    )


def _describe_item_removal(request, organization_id):
    """The item ends at the period end (at once while unpaid) and is not brought back from this page."""
    subscription = BillingService().subscription(actor=request.user)
    item_id = _uuid(request.GET.get("item", ""))
    item = next(
        (item for item in (subscription.items if subscription else ()) if item.sysid == item_id),
        None,
    )
    if item is None or item.kind == "base_plan" or item.ends_at:
        raise Http404
    return Confirmation(
        title=gettext("Remover item da assinatura"),
        subject=item.product,
        message=gettext(
            "O item termina no fim do período já pago (na hora, se ainda não foi pago), e o acesso que ele dá acaba "
            "junto. Para voltar a tê-lo, contrate de novo."
        ),
        submit_label=gettext("Remover item"),
        cancel_url=_overview_url(organization_id),
        hidden={"item": str(item.sysid)},
        context={"organization_id": organization_id},
    )


def _account_action(request, organization_id, service, actor):
    from skeleton.billing import engine

    form = _account_form(engine.account(), request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            service.update_account(
                actor=actor,
                legal_name=data["legal_name"],
                billing_email=data["billing_email"],
                tax_id=data["tax_id"],
                country=data["country"],
            )
        except service_errors.InvalidInput as error:
            for field, problems in error.errors.items():
                form.add_error(field if field in form.fields else None, list(problems))
        else:
            messages.success(request, gettext("Dados de cobrança salvos."))
            return redirect(_overview_url(organization_id))
    # Shown again with what was typed and the error on its field (#947), never a redirect.
    return _overview_page(request, organization_id, account_form=form, status=400)


@tenant_page(capability=BILLING_MANAGE)
@confirmation_step(_describe_billing_action)
@require_POST
def billing_action(request, organization_id, action):
    if action not in ACTIONS:
        raise Http404
    service = BillingService()
    actor = request.user
    data = request.POST
    if action == "account":
        return _account_action(request, organization_id, service, actor)
    try:
        if action == "contract":
            if data.get("accept_terms") != "on":
                messages.error(request, gettext("Aceite os termos de uso para contratar."))
                return redirect(_overview_url(organization_id))
            service.contract(actor=actor, price_id=_uuid(data.get("price")), terms_version=TERMS_VERSION)
            messages.success(request, gettext("Contratação registrada. O acesso é liberado com o pagamento."))
        elif action == "remove":
            service.remove_item(actor=actor, item_id=_uuid(data.get("item")))
            messages.success(request, gettext("O item termina no fim do período."))
        elif action == "cancel":
            service.cancel(actor=actor)
            messages.success(request, gettext("A assinatura será cancelada no fim do período."))
        elif action == "resume":
            service.resume(actor=actor)
            messages.success(request, gettext("O cancelamento foi desfeito."))
        else:
            service.redeem_voucher(actor=actor, code=str(data.get("code", "")))
            messages.success(request, gettext("Voucher aplicado."))
    except service_errors.InvalidInput as error:
        detail = next(iter(next(iter(error.errors.values()), ())), gettext("Verifique os campos informados."))
        messages.error(request, detail)
    except service_errors.Conflict as error:
        if error.code == "organization_restricted":
            messages.error(request, gettext("Regularize a cobrança antes de contratar."))
        else:
            messages.error(request, gettext("A operação conflita com o estado atual."))
    return redirect(_overview_url(organization_id))


@tenant_page()
@require_POST
def billing_pay(request, organization_id, invoice_id):
    """Redirect to the provider's hosted page; no organization lock is held during the call."""
    from django.conf import settings

    path = _overview_url(organization_id) + "?returned=1"
    origin = str(getattr(settings, "SKELETON_PUBLIC_URL", "") or "").rstrip("/")
    return_url = f"{origin}{path}" if origin else request.build_absolute_uri(path)
    try:
        link = BillingService().checkout(actor=request.user, invoice_id=invoice_id, return_url=return_url)
    except service_errors.InvalidInput:
        messages.error(request, gettext("O pagamento não está disponível agora. Tente de novo mais tarde."))
        return redirect(_overview_url(organization_id))
    return HttpResponseRedirect(link.url)
