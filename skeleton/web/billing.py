"""The organization's billing pages (/o/<org>/billing/), over ``BillingService`` (#404, #1040).

The overview opens with what is owed and until when (#1489) or with "Tudo pago"; then come the
invoices, the base package, the add-ons (contracted and on offer in one table), the estimate of the
next invoice, who pays and the voucher. What the organization uses is on the consumption page.
Choosing another base package has its own page (``billing/package/``); contracting and removing an
add-on are confirmed first, saying when it takes effect and what the next invoice charges.

Reading needs ``billing.view``; every change needs ``billing.manage``. The pages stay
reachable while the organization's access is limited (the ``billing`` segment is exempt in
the tenant middleware), because they are how the account is settled. Paying an invoice
redirects to the provider's hosted page; it runs without the organization lock, so no row is
locked while the provider is called.
"""

from __future__ import annotations

import re

from django import forms
from django.contrib import messages
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_POST, require_safe

from skeleton.access.capabilities import APPS_MANAGE, BILLING_MANAGE, BILLING_VIEW, has_capability
from skeleton.billing.engine import TERMS_VERSION
from skeleton.service_api import errors as service_errors
from skeleton.service_api.billing import BillingService
from skeleton.web.confirm import Confirmation, confirmation_page, confirmation_step
from skeleton.web.views import tenant_page

ACTIONS = frozenset(
    {"add-addon", "remove-addon", "keep-package", "keep-addon", "cancel", "resume", "voucher", "account"}
)


def _overview_url(organization_id):
    return reverse("billing-overview", kwargs={"organization_id": organization_id})


def _back_url(request, organization_id):
    """Where a change returns: the consumption page when it came from there (#1087), else the overview.

    Only that exact address of this organization is accepted, never an address from the request.
    """
    consumption = reverse("billing-consumption", kwargs={"organization_id": organization_id})
    wanted = request.POST.get("next") or request.GET.get("next") or ""
    return consumption if wanted == consumption else _overview_url(organization_id)


def _back_hidden(request, organization_id):
    back = _back_url(request, organization_id)
    return {"next": back} if back != _overview_url(organization_id) else {}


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
        help_text=gettext_lazy("Fora do Brasil, o número fiscal do país."),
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


def _app_names():
    from skeleton.system.app_registry import all_apps

    return {manifest.app_label: str(manifest.label or manifest.app_label) for manifest in all_apps()}


def _names(labels, names):
    return [names.get(label, label) for label in labels]


def _discounts(subscription):
    """The vouchers still discounting the subscription's invoices (#1038), with the months left."""
    from skeleton.billing.models import VoucherRedemption
    from skeleton.billing.vouchers import describe

    if subscription is None:
        return []
    rows = (
        VoucherRedemption.objects.filter(subscription_id=subscription.sysid)
        .exclude(remaining_cycles=0)
        .select_related("voucher")
        .order_by("redeemed_at", "sysid")
    )
    found = []
    for redemption in rows:
        terms = describe(redemption.voucher)
        left = redemption.remaining_cycles
        if left is None:
            remaining = gettext("tempo indeterminado")
        else:
            remaining = ngettext("falta %(n)d mês", "faltam %(n)d meses", left) % {"n": left}
        found.append({"code": redemption.voucher.code, "discount": terms.discount, "remaining": remaining})
    return found


def _free_until(subscription):
    """The end of the free period while the subscription is in it."""
    if subscription is not None and subscription.status == "trialing" and subscription.trial_end:
        return subscription.trial_end
    return None


def _difference(offer, current):
    """``+R$ 30,00 por mês`` / ``−R$ 20,00 por mês`` / ``mesmo preço`` against the current base package."""
    from skeleton.web.templatetags.billing import price

    if current is None or offer.unit_amount is None or current.unit_amount is None:
        return ""
    if offer.currency != current.currency:
        return ""
    delta = offer.unit_amount - current.unit_amount
    if delta == 0:
        return gettext("mesmo preço")
    text = price(abs(delta), offer.currency)
    return (gettext("+%(amount)s por mês") if delta > 0 else gettext("−%(amount)s por mês")) % {"amount": text}


def _change_effect(offer, subscription):
    """When choosing ``offer`` as the base package takes effect, in words."""
    if offer.effective_at is not None:
        return gettext("Vale em %(date)s, no fim do período já pago.") % {"date": _day(offer.effective_at)}
    free = _free_until(subscription)
    if free is not None:
        return gettext("Vale agora, sem custo até %(date)s.") % {"date": _day(free)}
    if subscription is None:
        return gettext("Vale agora.")
    return gettext("Vale agora; a diferença proporcional vem na próxima fatura.")


def _day(moment):
    from django.utils import formats, timezone

    return formats.date_format(timezone.localtime(moment), "SHORT_DATE_FORMAT")


def _addon_rows(packages, offers, names):
    """The add-ons in one table (#1489): the contracted ones first, then the ones on offer."""
    ends = dict(packages.addon_ends)
    owned = {addon.code for addon in packages.addons}
    rows = [
        {"offer": addon, "apps": _names(addon.apps, names), "ends_at": ends.get(addon.code), "owned": True}
        for addon in packages.addons
    ]
    rows += [
        {"offer": offer, "apps": _names(offer.apps, names), "ends_at": None, "owned": False}
        for offer in offers
        if offer.kind == "addon" and offer.code not in owned
    ]
    return rows


def _pay_action(organization_id, invoice_id):
    return {
        "label": gettext("Pagar agora"),
        "url": reverse("billing-pay", kwargs={"organization_id": organization_id, "invoice_id": invoice_id}),
        "icon": "credit-card",
        "method": "post",
    }


def _overdue_panel(organization_id, overdue, access, *, can_manage):
    """The next step at the top while an invoice is overdue: how much, until when and what happens after."""
    from skeleton.web.templatetags.billing import price

    invoice = overdue.invoice
    amount = price(overdue.amount_due, invoice.currency)
    detail = gettext("A fatura %(number)s venceu em %(date)s.") % {
        "number": invoice.number,
        "date": _day(invoice.due_at),
    }
    if access.level == "suspended":
        eyebrow = gettext("Organização suspensa")
        title = gettext("Pague %(amount)s para voltar a usar") % {"amount": amount}
        detail += " " + gettext("O acesso volta assim que o pagamento é confirmado. Nenhum dado foi apagado.")
    elif access.level == "restricted":
        eyebrow = gettext("Somente leitura")
        title = gettext("Pague %(amount)s para voltar a editar") % {"amount": amount}
        detail += " " + gettext("Até lá, dá para consultar, mas não para mudar nada.")
    elif overdue.payment_pending:
        eyebrow = gettext("Pagamento em confirmação")
        title = gettext("Aguarde a confirmação de %(amount)s") % {"amount": amount}
        detail += " " + gettext("O acesso não muda enquanto o pagamento é conferido.")
    else:
        eyebrow = gettext("Fatura em atraso")
        if overdue.read_only_at is None:
            title = gettext("Pague %(amount)s") % {"amount": amount}
        else:
            day = _day(overdue.read_only_at)
            title = gettext("Pague %(amount)s até %(date)s") % {"amount": amount, "date": day}
            detail += " " + gettext("Depois de %(date)s, a organização fica em somente leitura.") % {"date": day}
    if not can_manage:
        detail += " " + gettext("Peça a quem cuida da cobrança da organização para pagar.")
    offers_payment = can_manage and not overdue.payment_pending
    return {
        "title": title,
        "eyebrow": eyebrow,
        "detail": detail,
        "primary": _pay_action(organization_id, invoice.sysid) if offers_payment else None,
    }


def _open_panel(organization_id, invoice, *, can_manage):
    """An invoice still in time: the amount and the day, without alarm."""
    from skeleton.web.templatetags.billing import price

    return {
        "title": gettext("Pague %(amount)s até %(date)s")
        % {
            "amount": price(max(invoice.total - invoice.amount_paid, 0), invoice.currency),
            "date": _day(invoice.due_at),
        },
        "eyebrow": gettext("Fatura em aberto"),
        "detail": gettext("A fatura %(number)s ainda está no prazo.") % {"number": invoice.number},
        "primary": _pay_action(organization_id, invoice.sysid) if can_manage else None,
    }


def _invoice_rows(invoices, now):
    """Each invoice with the state a person reads: an open one past its due date is overdue."""
    return [
        {
            "invoice": invoice,
            "state": "overdue" if invoice.status == "open" and invoice.due_at < now else invoice.status,
            "payable": invoice.status in ("open", "uncollectible"),
        }
        for invoice in invoices
    ]


def _overview_page(request, organization_id, *, account_form=None, status=200):
    from skeleton.billing import engine

    service = BillingService()
    actor = request.user
    can_manage = has_capability(actor, BILLING_MANAGE)
    subscription = service.subscription(actor=actor)
    account = engine.account()
    packages = service.current_packages(actor=actor)
    offers = service.packages(actor=actor)
    names = _app_names()
    current_code = packages.base.code if packages.base is not None else None
    try:
        invoices = service.list_invoices(actor=actor, page_size=12, cursor=request.GET.get("cursor") or None)
    except service_errors.InvalidInput:
        raise Http404 from None
    access = service.access_state(actor=actor)
    overdue = service.overdue_invoice(actor=actor)
    unpaid = [invoice for invoice in invoices.items if invoice.status == "open"]
    panel = None
    if overdue is not None:
        panel = _overdue_panel(organization_id, overdue, access, can_manage=can_manage)
    elif unpaid:
        panel = _open_panel(organization_id, min(unpaid, key=lambda item: item.due_at), can_manage=can_manage)
    return render(
        request,
        "skeleton/web/billing.html",
        {
            "organization_id": organization_id,
            "access": access,
            "panel": panel,
            "all_paid": panel is None and access.level == "active" and any(i.status == "paid" for i in invoices.items),
            "subscription": subscription,
            "free_until": _free_until(subscription),
            "invoice_rows": _invoice_rows(invoices.items, engine.clock()),
            "older_invoices": invoices.next_cursor,
            "packages": packages,
            "base_apps": _names(packages.base.apps, names) if packages.base is not None else [],
            "other_bases": [offer for offer in offers if offer.kind == "base" and offer.code != current_code],
            "addon_rows": _addon_rows(packages, offers, names),
            "next_invoice": service.next_invoice(actor=actor),
            "discounts": _discounts(subscription),
            "account": account,
            "account_form": account_form or _account_form(account),
            "can_manage": can_manage,
            "terms_version": TERMS_VERSION,
        },
        status=status,
    )


@tenant_page(capability=BILLING_VIEW)
@require_safe
def billing_overview(request, organization_id):
    return _overview_page(request, organization_id)


def _first_error(error):
    return next(iter(next(iter(error.errors.values()), ())), gettext("Verifique os campos informados."))


def _conflict_message(error):
    if error.code == "organization_restricted":
        return gettext("Regularize a cobrança antes de mudar os pacotes.")
    return gettext("A operação conflita com o estado atual.")


def _members_now(organization_id):
    from skeleton.system.limits import count_members

    return count_members(organization_id)


def billing_crumbs(organization_id, here):
    """Configuração › Cobrança › ``here``: the path of the pages and confirmations of the billing (#1489)."""
    return [
        {
            "label": gettext("Configuração"),
            "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
        },
        {"label": gettext("Cobrança"), "url": _overview_url(organization_id)},
        {"label": here, "url": ""},
    ]


def _package_changes(offer, current, names):
    """What the apps gain and lose with ``offer`` instead of the current base package, in words."""
    if current is None:
        return []
    gained = _names([label for label in offer.apps if label not in current.apps], names)
    lost = _names([label for label in current.apps if label not in offer.apps], names)
    changes = []
    if gained:
        changes.append(gettext("Entram: %(apps)s.") % {"apps": ", ".join(gained)})
    if lost:
        changes.append(gettext("Saem: %(apps)s.") % {"apps": ", ".join(lost)})
    if not changes and offer.apps:
        changes.append(gettext("Os mesmos aplicativos de hoje."))
    return changes


def _package_options(service, actor, subscription, members):
    packages = service.current_packages(actor=actor)
    names = _app_names()
    current = packages.base
    added = sum(addon.included_members or 0 for addon in packages.addons)
    options = []
    for offer in service.packages(actor=actor):
        if offer.kind != "base":
            continue
        is_current = current is not None and offer.code == current.code
        room = None if offer.included_members is None else offer.included_members + added
        options.append(
            {
                "offer": offer,
                "apps": _names(offer.apps, names),
                "current": is_current,
                "scheduled": packages.scheduled_base is not None and packages.scheduled_base.code == offer.code,
                "difference": "" if is_current else _difference(offer, current),
                "effect": "" if is_current else _change_effect(offer, subscription),
                "changes": [] if is_current else _package_changes(offer, current, names),
                "short": members if not is_current and room is not None and members > room else None,
            }
        )
    return packages, options


@tenant_page(capability=BILLING_MANAGE)
def billing_package(request, organization_id):
    """Choose another base package (#1040): the cards say the price, the difference and when it takes effect."""
    service = BillingService()
    actor = request.user
    subscription = service.subscription(actor=actor)
    error, status, chosen = "", 200, ""
    if request.method == "POST":
        chosen = str(request.POST.get("code", ""))
        if request.POST.get("accept_terms") != "on":
            error, status = gettext("Aceite os termos de uso para trocar de pacote."), 400
        else:
            try:
                result = service.change_base_package(actor=actor, code=chosen, terms_version=TERMS_VERSION)
            except service_errors.NotFound:
                error, status = gettext("Escolha um dos pacotes da lista."), 400
            except service_errors.InvalidInput as problem:
                error, status = _first_error(problem), 400
            except service_errors.Conflict as problem:
                error, status = _conflict_message(problem), 409
            else:
                if result.scheduled_base is not None and result.scheduled_base.code == chosen:
                    messages.success(
                        request,
                        gettext("A troca para %(name)s vale em %(date)s.")
                        % {"name": result.scheduled_base.name, "date": _day(result.scheduled_for)},
                    )
                else:
                    messages.success(request, gettext("Pacote trocado."))
                return redirect(_back_url(request, organization_id))
    elif request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD", "POST"])
    packages, options = _package_options(service, actor, subscription, _members_now(organization_id))
    here = gettext("Trocar de pacote") if packages.base is not None else gettext("Escolher um pacote")
    return render(
        request,
        "skeleton/web/billing_package.html",
        {
            "organization_id": organization_id,
            "packages": packages,
            "base_apps": _names(packages.base.apps, _app_names()) if packages.base is not None else [],
            "options": options,
            "page_title": here,
            "breadcrumbs": billing_crumbs(organization_id, here),
            "chosen": chosen,
            "error": error,
            "free_until": _free_until(subscription),
            "back_url": _back_url(request, organization_id),
            "back_hidden": _back_hidden(request, organization_id).get("next", ""),
        },
        status=status,
    )


def _addon_offer(request, *, owned):
    """The add-on of ``code`` (query or form): one the organization has (``owned``) or one it may contract."""
    service = BillingService()
    code = str(request.POST.get("code") or request.GET.get("code") or "")
    packages = service.current_packages(actor=request.user)
    has = {addon.code: addon for addon in packages.addons}
    if owned:
        offer = has.get(code)
    else:
        offer = next(
            (
                item
                for item in service.packages(actor=request.user)
                if item.kind == "addon" and item.code == code and code not in has
            ),
            None,
        )
    if offer is None:
        raise Http404
    return offer, packages


def _describe_addon(request, organization_id):
    from skeleton.web.templatetags.billing import price

    offer, _ = _addon_offer(request, owned=False)
    subscription = BillingService().subscription(actor=request.user)
    apps = _names(offer.apps, _app_names())
    free = _free_until(subscription)
    amount = price(offer.unit_amount, offer.currency) if offer.unit_amount is not None else ""
    consequences = []
    if apps:
        consequences.append(
            ngettext(
                "O aplicativo %(apps)s é liberado na hora; você o ativa em seguida, em Aplicativos.",
                "Os aplicativos %(apps)s são liberados na hora; você os ativa em seguida, em Aplicativos.",
                len(apps),
            )
            % {"apps": ", ".join(apps)}
        )
    else:
        consequences.append(gettext("O add-on vale na hora."))
    if amount and free is not None:
        consequences.append(
            gettext("Grátis até %(date)s; depois, %(price)s por mês.") % {"date": _day(free), "price": amount}
        )
    elif amount and subscription is not None:
        consequences.append(
            gettext("A próxima fatura, em %(date)s, inclui os dias usados até lá.")
            % {"date": _day(subscription.current_period_end)}
        )
    consequences.append(gettext("Você pode remover quando quiser; a saída vale no fim do período pago."))
    title = gettext("Contratar %(name)s") % {"name": offer.name}
    return Confirmation(
        title=title,
        subject=gettext("%(price)s por mês, junto da sua fatura.") % {"price": amount} if amount else offer.description,
        message="",
        consequences=tuple(consequences),
        submit_label=gettext("Contratar por %(price)s por mês") % {"price": amount} if amount else gettext("Contratar"),
        cancel_url=_back_url(request, organization_id),
        hidden={"code": offer.code, **_back_hidden(request, organization_id)},
        template="skeleton/web/billing_confirm.html",
        context={
            "organization_id": organization_id,
            "terms": True,
            "breadcrumbs": billing_crumbs(organization_id, title),
        },
    )


def _describe_removal(request, organization_id):
    offer, packages = _addon_offer(request, owned=True)
    if dict(packages.addon_ends).get(offer.code):
        raise Http404  # Already leaving: the page offers to keep it instead.
    names = _app_names()
    others = set(packages.base.apps if packages.base is not None else ())
    for addon in packages.addons:
        if addon.code != offer.code:
            others |= set(addon.apps)
    leaving = _names([label for label in offer.apps if label not in others], names)
    if offer.effective_at is not None:
        message = gettext(
            "O add-on sai em %(date)s, no fim do período já pago, sem reembolso. Até lá, você pode mantê-lo."
        ) % {"date": _day(offer.effective_at)}
    else:
        message = gettext("O add-on sai agora.")
    if leaving:
        message = f"{message} " + gettext("Saem junto os aplicativos que só ele traz: %(apps)s.") % {
            "apps": ", ".join(leaving)
        }
    title = gettext("Remover %(name)s") % {"name": offer.name}
    return Confirmation(
        title=title,
        message=message,
        submit_label=gettext("Remover add-on"),
        cancel_url=_back_url(request, organization_id),
        hidden={"code": offer.code, **_back_hidden(request, organization_id)},
        context={"organization_id": organization_id, "breadcrumbs": billing_crumbs(organization_id, title)},
    )


def _describe_billing_action(request, organization_id, action):
    """Cancelling (#769), contracting and removing an add-on (#1040) are confirmed; the rest posts directly."""
    if action == "add-addon":
        return _describe_addon(request, organization_id)
    if action == "remove-addon":
        return _describe_removal(request, organization_id)
    if action != "cancel":
        return None
    return Confirmation(
        title=gettext("Cancelar a assinatura"),
        message=gettext(
            "A assinatura termina no fim do período já pago. Depois disso, a organização fica sem os pacotes e os "
            "aplicativos contratados. Até lá, você pode desfazer o cancelamento."
        ),
        submit_label=gettext("Cancelar a assinatura"),
        cancel_url=_overview_url(organization_id),
        context={
            "organization_id": organization_id,
            "breadcrumbs": billing_crumbs(organization_id, gettext("Cancelar a assinatura")),
        },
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


def _addon_action(request, organization_id, action):
    """Contract or remove an add-on from its confirmation; a refusal shows the confirmation again (400/409)."""
    service = BillingService()
    actor = request.user
    describe = _describe_addon if action == "add-addon" else _describe_removal
    confirmation = describe(request, organization_id)
    code = str(request.POST.get("code", ""))
    if action == "add-addon" and request.POST.get("accept_terms") != "on":
        return confirmation_page(
            request, confirmation, status=400, error=gettext("Aceite os termos de uso para contratar.")
        )
    try:
        if action == "add-addon":
            result = service.add_addon(actor=actor, code=code, terms_version=TERMS_VERSION)
            contracted = next((addon for addon in result.addons if addon.code == code), None)
            messages.success(
                request,
                gettext("%(name)s contratado.") % {"name": contracted.name}
                if contracted is not None
                else gettext("Add-on contratado."),
            )
            back = _back_url(request, organization_id)
            if (
                contracted is not None
                and contracted.apps
                and back == _overview_url(organization_id)
                and has_capability(actor, APPS_MANAGE)
            ):
                # The next step (#1489): what was contracted still has to be turned on.
                messages.info(request, gettext("Falta ativar: o que o add-on trouxe já está na lista de aplicativos."))
                return redirect("application-list", organization_id=organization_id)
        else:
            result = service.remove_addon(actor=actor, code=code)
            ends = dict(result.addon_ends).get(code)
            if ends is not None:
                messages.success(request, gettext("O add-on sai em %(date)s.") % {"date": _day(ends)})
            else:
                messages.success(request, gettext("Add-on removido."))
    except service_errors.InvalidInput as error:
        return confirmation_page(request, confirmation, status=400, error=_first_error(error))
    except service_errors.Conflict as error:
        return confirmation_page(request, confirmation, status=409, error=_conflict_message(error))
    return redirect(_back_url(request, organization_id))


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
    if action in ("add-addon", "remove-addon"):
        return _addon_action(request, organization_id, action)
    try:
        if action == "keep-package":
            packages = service.current_packages(actor=actor)
            if packages.base is None or packages.scheduled_base is None:
                raise Http404
            service.change_base_package(actor=actor, code=packages.base.code)
            messages.success(request, gettext("A troca de pacote foi desfeita."))
        elif action == "keep-addon":
            service.add_addon(actor=actor, code=str(data.get("code", "")))
            messages.success(request, gettext("O add-on continua contratado."))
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
        messages.error(request, _first_error(error))
    except service_errors.Conflict as error:
        messages.error(request, _conflict_message(error))
    return redirect(_back_url(request, organization_id))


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
