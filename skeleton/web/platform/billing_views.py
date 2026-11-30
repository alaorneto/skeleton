"""Platform billing (/platform/billing/, #405): prices, vouchers, provider accounts and accounts.

Explicit views over ``skeleton.billing.platform``. The packages' prices are listed here and set
on the packages page (#1035), never by a product or price form. The catalog pages accept the platform
administrator and the limited ``billing`` role (``billing.operate``); provider secrets need a
recent authentication and are never shown back. One organization's billing page and its
actions (offline payment, void, access extension, courtesy, billing day) are for the
administrator, and every action on an account takes a reason.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_POST, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.billing import platform as operations
from skeleton.common import money
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_page, confirmation_step
from skeleton.web.forms import validation_messages

from .billing_forms import (
    BillingDayForm,
    CourtesyForm,
    ExtendAccessForm,
    ProviderAccountForm,
    VoucherForm,
    day_start,
    service_error,
)
from .guards import platform_page

CAPABILITY = operations.BILLING_OPERATE
ORGANIZATION_ACTIONS = frozenset({"paid", "void", "extend", "courtesy", "day"})


def _webhook_url(request, account):
    path = reverse("billing_webhooks:receive", kwargs={"provider": account.provider, "account_id": account.pk})
    origin = str(getattr(settings, "SKELETON_PUBLIC_URL", "") or "").rstrip("/")
    return f"{origin}{path}" if origin else request.build_absolute_uri(path)


def _products():
    from skeleton.billing.models import Product

    return list(Product.objects.order_by("kind", "code"))


def _voucher_value(voucher):
    """The discount of a voucher as a person reads it: ``25 %``, ``10,00 BRL``, ``30 dias``."""
    if voucher.kind == "percent":
        text = f"{Decimal(voucher.value) / 100:f}"
        return (text.rstrip("0").rstrip(".") if "." in text else text).replace(".", ",") + " %"
    if voucher.kind == "fixed":
        return f"{money.format_localized(voucher.value, voucher.currency)} {voucher.currency}"
    if voucher.kind == "trial_extension":
        return ngettext("%(days)d dia", "%(days)d dias", voucher.value) % {"days": voucher.value}
    return "—"


def _catalog_page(request, *, status=200, error=None, forms=None, open_panel=""):
    """The catalog; ``forms`` replaces the blank form of the panel that came back with errors."""
    from skeleton.billing.models import Price, ProviderAccount, Voucher
    from skeleton.billing.providers.base import all_providers

    products = _products()
    forms = forms or {}
    accounts = list(ProviderAccount.objects.order_by("provider", "label"))
    account_forms = forms.get("accounts", {})
    return render(
        request,
        "skeleton/web/platform/billing.html",
        {
            "platform_section": "billing",
            # The packages' prices, read only: they are set on the packages page (#1035).
            "prices": list(
                Price.objects.select_related("product", "product__bundle")
                .filter(product__bundle__isnull=False)
                .order_by("product__code", "currency", "-is_active", "-created_at")
            ),
            "vouchers": [
                (voucher, _voucher_value(voucher)) for voucher in Voucher.objects.order_by("-created_at")[:100]
            ],
            "accounts": [
                (
                    account,
                    _webhook_url(request, account),
                    account_forms.get(str(account.pk)) or ProviderAccountForm(account=account),
                )
                for account in accounts
            ],
            "error": error,
            "open_panel": open_panel,
            "voucher_form": forms.get("voucher") or VoucherForm(products=products),
            "provider_form": forms.get("provider") or ProviderAccountForm(providers=all_providers()),
        },
        status=status,
    )


@platform_page(capability=CAPABILITY)
@require_safe
def billing(request):
    return _catalog_page(request)


def _flag(data, name):
    return data.get(name) in ("on", "true", "1")


def _revision(data):
    try:
        return int(str(data.get("revision", "")).strip())
    except ValueError:
        return -1  # A missing or malformed revision is a stale one.


def _save(request, form, panel, action, *, field_map=None, key=None):
    """Validate ``form`` and run ``action(form)``; any refusal comes back on the form, with 400."""
    if form.is_valid():
        try:
            with transaction.atomic():
                action(form)
        except ValidationError as error:
            service_error(form, error, field_map)
        except ConcurrentUpdate:
            form.add_error(None, gettext("Os dados mudaram desde que a página foi aberta. Recarregue e tente de novo."))
        else:
            messages.success(request, gettext("Catálogo de cobrança atualizado."))
            return redirect("platform:billing")
    forms = {"accounts": {key: form}} if key else {panel: form}
    return _catalog_page(request, status=400, forms=forms, open_panel=panel)


@platform_page(capability=CAPABILITY, writes=True)
@require_POST
def billing_voucher(request):
    form = VoucherForm(request.POST, products=_products())

    def create(form):
        operations.create_voucher(request.user, **form.terms())

    return _save(request, form, "voucher", create, field_map=form.field_map())


@platform_page(capability=CAPABILITY, writes=True)
@require_POST
def billing_voucher_toggle(request, sysid):
    from skeleton.billing.models import Voucher

    voucher = get_object_or_404(Voucher.objects, pk=sysid)
    try:
        with transaction.atomic():
            operations.set_voucher_active(
                request.user, voucher, active=_flag(request.POST, "active"), expected_revision=_revision(request.POST)
            )
    except ConcurrentUpdate:
        return _catalog_page(request, status=400, error=gettext("O voucher mudou desde que a página foi aberta."))
    messages.success(request, gettext("Catálogo de cobrança atualizado."))
    return redirect("platform:billing")


@platform_page(capability=CAPABILITY, writes=True)
@recent_authentication_required()
@require_POST
def billing_provider(request, sysid=None):
    from skeleton.billing.models import ProviderAccount
    from skeleton.billing.providers.base import all_providers

    account = get_object_or_404(ProviderAccount.objects, pk=sysid) if sysid else None
    form = ProviderAccountForm(request.POST, account=account, providers=all_providers())

    def save(form):
        operations.save_provider_account(request.user, account, **form.terms())

    return _save(
        request,
        form,
        "provider" if account is None else "account",
        save,
        key=str(account.pk) if account is not None else None,
    )


# One organization -------------------------------------------------------------------------------


def _organization(sysid):
    from skeleton.tenancy.models import Organization

    return get_object_or_404(Organization.objects, pk=sysid)


def _base_bundles():
    from skeleton.system.models import AppBundle

    return list(AppBundle.objects.filter(kind="base", is_active=True).order_by("position", "label", "code"))


def _billing_day_form(subscription, data=None):
    """The billing day form of ``subscription``, or ``None`` without one (#1036)."""
    if subscription is None:
        return None
    return BillingDayForm(
        data, initial={"day": subscription.billing_anchor_day, "revision": subscription.revision, "reason": ""}
    )


def _organization_page(
    request, organization, *, status=200, error=None, extend_form=None, courtesy_form=None, day_form=None
):
    snapshot = operations.account_snapshot(request.user, organization.pk)
    subscription = snapshot.get("subscription")
    return render(
        request,
        "skeleton/web/platform/organization_billing.html",
        {
            "platform_section": "organizations",
            "organization": organization,
            "error": error,
            "extend_form": extend_form or ExtendAccessForm(),
            "courtesy_form": courtesy_form or CourtesyForm(bundles=_base_bundles()),
            "day_form": day_form or _billing_day_form(subscription),
            **snapshot,
        },
        status=status,
    )


@platform_page
@require_safe
def organization_billing(request, sysid):
    return _organization_page(request, _organization(sysid))


def _describe_invoice_action(request, sysid, action):
    """Voiding an invoice or marking it paid by hand is confirmed, with the reason (#769)."""
    if action not in ("void", "paid"):
        return None
    organization = _organization(sysid)
    invoices = operations.account_snapshot(request.user, organization.pk).get("invoices") or ()
    # The invoice of the link (GET), or the one the confirmation sends back (POST).
    chosen = request.GET.get("invoice") or request.POST.get("invoice", "")
    invoice = next((row for row in invoices if str(row.pk) == chosen), None)
    if invoice is None:
        raise Http404
    void = action == "void"
    return Confirmation(
        title=gettext("Anular fatura") if void else gettext("Dar baixa manual"),
        subject=f"{organization.name} · {invoice.number}",
        message=gettext("A fatura deixa de ser cobrada e não pode voltar a ficar em aberto.")
        if void
        else gettext("A fatura passa a constar como paga, sem pagamento pelo provedor. Não há como desfazer."),
        submit_label=gettext("Anular fatura") if void else gettext("Dar baixa"),
        cancel_url=reverse("platform:organization-billing", kwargs={"sysid": organization.pk}),
        eyebrow=gettext("Cobrança da organização"),
        hidden={"invoice": invoice.pk},
        reason_label=gettext("Motivo"),
        reason_required=True,
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "organizations"},
    )


def _invoice_id(data):
    try:
        return UUID(str(data.get("invoice")))
    except ValueError:
        raise ValidationError(gettext("A fatura não existe mais.")) from None


@platform_page
@confirmation_step(_describe_invoice_action)
@require_POST
def organization_billing_action(request, sysid, action):
    if action not in ORGANIZATION_ACTIONS:
        raise Http404
    organization = _organization(sysid)
    data = request.POST
    if action in ("paid", "void"):
        reason = str(data.get("reason", ""))
        try:
            with transaction.atomic():
                if action == "paid":
                    operations.mark_paid_offline(request.user, organization.pk, _invoice_id(data), reason=reason)
                else:
                    operations.void(request.user, organization.pk, _invoice_id(data), reason=reason)
        except ValidationError as error:
            # Back to the confirmation with what was typed: the reason is never lost (#966).
            return confirmation_page(
                request,
                _describe_invoice_action(request, sysid, action),
                status=400,
                error=" ".join(validation_messages(error)),
                reason=reason,
            )
        messages.success(request, gettext("Cobrança da organização atualizada."))
        return redirect("platform:organization-billing", sysid=organization.pk)
    if action == "day":
        return _billing_day(request, organization)
    bundles = _base_bundles()
    form = ExtendAccessForm(data) if action == "extend" else CourtesyForm(data, bundles=bundles)
    if form.is_valid():
        values = form.cleaned_data
        try:
            with transaction.atomic():
                if action == "extend":
                    operations.extend_access(
                        request.user, organization.pk, until=day_start(values["until"]), reason=values["reason"]
                    )
                else:
                    bundle = next(bundle for bundle in bundles if str(bundle.pk) == values["bundle"])
                    operations.grant_courtesy(request.user, organization.pk, bundle, reason=values["reason"])
        except ValidationError as error:
            service_error(form, error, {"until": "until", "bundle": "bundle", "price": "bundle", "reason": "reason"})
        else:
            messages.success(request, gettext("Cobrança da organização atualizada."))
            return redirect("platform:organization-billing", sysid=organization.pk)
    forms = {"extend_form": form} if action == "extend" else {"courtesy_form": form}
    return _organization_page(request, organization, status=400, **forms)


def _billing_day(request, organization):
    """The platform changes the billing day with a reason, under the subscription's revision (#1036)."""
    form = BillingDayForm(request.POST)
    if form.is_valid():
        values = form.cleaned_data
        try:
            with transaction.atomic():
                operations.set_billing_day(
                    request.user,
                    organization.pk,
                    day=values["day"],
                    reason=values["reason"],
                    expected_revision=values["revision"],
                )
        except ValidationError as error:
            service_error(form, error, {"day": "day", "reason": "reason"})
        except ConcurrentUpdate:
            form.add_error(
                None, gettext("A assinatura mudou desde que a página foi aberta. Recarregue e tente de novo.")
            )
        else:
            messages.success(request, gettext("Dia da fatura alterado."))
            return redirect("platform:organization-billing", sysid=organization.pk)
    return _organization_page(request, organization, status=400, day_form=form)
