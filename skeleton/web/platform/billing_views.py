"""Platform billing (/platform/billing/, #405): vouchers, provider accounts and accounts.

Explicit views over ``skeleton.billing.platform``. The packages' prices are set with each package
on /platform/packages/ (#1035); this page only links there. Three tabs (#1491): who owes, for the
administrator only, from the global line of each account (``skeleton.billing.standing``); vouchers
and provider accounts, also for the limited ``billing`` role (``billing.operate``). Provider
secrets need a recent authentication and are never shown back. One organization's billing page and
its actions, each on a page of its own (offline payment, void, access extension, courtesy, billing day) are for the
administrator, and every action on an account takes a reason.
"""

from __future__ import annotations

from datetime import UTC
from uuid import UUID

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.accounts.platform import is_platform_admin
from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.billing import engine, standing
from skeleton.billing import platform as operations
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_page, confirmation_step
from skeleton.web.forms import validation_messages
from skeleton.web.templatetags.billing import money
from skeleton.web.views import pagination

from .billing_forms import (
    BillingDayForm,
    CourtesyForm,
    ExtendAccessForm,
    ProviderAccountForm,
    VoucherForm,
    day_start,
    service_error,
)
from .billing_text import access_dates, amounts, day, next_step
from .guards import platform_page

CAPABILITY = operations.BILLING_OPERATE
ORGANIZATION_ACTIONS = frozenset({"paid", "void", "extend", "courtesy", "day"})


def _webhook_url(request, account):
    path = reverse("billing_webhooks:receive", kwargs={"provider": account.provider, "account_id": account.pk})
    origin = str(getattr(settings, "SKELETON_PUBLIC_URL", "") or "").rstrip("/")
    return f"{origin}{path}" if origin else request.build_absolute_uri(path)


def _voucher_choices():
    """What a voucher form offers (#1038): the packages with a billing product and the active organizations.

    ``applies_to`` holds product codes, which are the package codes (#1034).
    """
    from skeleton.system.models import AppBundle
    from skeleton.tenancy.models import Organization

    packages = list(
        AppBundle.objects.filter(billing_products__isnull=False, billing_products__deleted_at__isnull=True)
        .distinct()
        .order_by("kind", "position", "label", "code")
    )
    organizations = list(Organization.objects.filter(is_active=True).order_by("name", "slug"))
    return {"packages": packages, "organizations": organizations}


TABS = ("overdue", "vouchers", "providers")


def _tab_url(code):
    return f"{reverse('platform:billing')}?tab={code}"


def _tabs(request, current):
    """Contas em atraso (who owes, the administrator's), Vouchers and Contas de provedor (#1491)."""
    labels = {
        "overdue": gettext("Contas em atraso"),
        "vouchers": gettext("Vouchers"),
        "providers": gettext("Contas de provedor"),
    }
    return [
        {"label": label, "url": _tab_url(code), "current": code == current}
        for code, label in labels.items()
        if code != "overdue" or is_platform_admin(request.user)
    ]


def _tab_page(request, tab, *, status=200, error=None):
    return render(
        request,
        "skeleton/web/platform/billing.html",
        {
            "platform_section": "billing",
            "tab": tab,
            "tabs": _tabs(request, tab),
            "error": error,
            "billing_enabled": engine.billing_enabled(),
            **{"overdue": _overdue, "vouchers": _vouchers, "providers": _providers}[tab](request),
        },
        status=status,
    )


def _overdue(request):
    page = pagination(request, standing.overdue(), validated_filters={"tab": "overdue"})
    totals = standing.overdue_totals()
    return {
        "page": page,
        "rows": [{"standing": row, "next": next_step(row)} for row in page],
        "totals": totals,
        "owed": amounts(totals["amounts"]),
    }


def _vouchers(request):
    from skeleton.billing.models import Voucher
    from skeleton.billing.vouchers import describe

    return {
        "vouchers": [
            (voucher, describe(voucher))
            for voucher in Voucher.objects.select_related("restricted_organization").order_by("-created_at")[:100]
        ]
    }


def _providers(request):
    from skeleton.billing.models import ProviderAccount

    return {"accounts": list(ProviderAccount.objects.order_by("provider", "label"))}


@platform_page(capability=CAPABILITY)
@require_safe
def billing(request):
    """Cobrança: who owes first; the billing role opens on the vouchers and never sees who owes."""
    first = "overdue" if is_platform_admin(request.user) else "vouchers"
    tab = request.GET.get("tab", first)
    if tab not in TABS or (tab == "overdue" and first != "overdue"):
        tab = first
    return _tab_page(request, tab)


def _flag(data, name):
    return data.get(name) in ("on", "true", "1")


def _revision(data):
    try:
        return int(str(data.get("revision", "")).strip())
    except ValueError:
        return -1  # A missing or malformed revision is a stale one.


def _form_page(request, form, *, title, submit_label, tab, description="", note="", status=200):
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "billing",
            "breadcrumbs": [{"label": gettext("Cobrança"), "url": _tab_url(tab)}, {"label": title}],
            "title": title,
            "description": description,
            "form": form,
            "note": note,
            "submit_label": submit_label,
            "cancel_url": _tab_url(tab),
        },
        status=status,
    )


def _save(request, form, action, *, tab, done, field_map=None):
    """Validate ``form`` and run ``action(form)``: the redirect, or ``None`` with the refusal on the form."""
    if form.is_valid():
        try:
            with transaction.atomic():
                action(form)
        except ValidationError as error:
            service_error(form, error, field_map)
        except ConcurrentUpdate:
            form.add_error(None, gettext("Os dados mudaram desde que a página foi aberta. Recarregue e tente de novo."))
        else:
            messages.success(request, done)
            return redirect(_tab_url(tab))
    return None


@platform_page(capability=CAPABILITY, writes=True)
@require_http_methods(["GET", "HEAD", "POST"])
def billing_voucher(request):
    posted = request.method == "POST"
    form = VoucherForm(request.POST if posted else None, **_voucher_choices())

    def create(form):
        operations.create_voucher(request.user, **form.terms())

    if posted:
        saved = _save(
            request, form, create, tab="vouchers", done=gettext("Voucher criado."), field_map=form.field_map()
        )
        if saved is not None:
            return saved
    return _form_page(
        request,
        form,
        title=gettext("Criar voucher"),
        description=gettext("Um desconto que a organização usa ao assinar. Depois de criado, os termos não mudam."),
        submit_label=gettext("Criar voucher"),
        tab="vouchers",
        status=400 if posted else 200,
    )


@platform_page(capability=CAPABILITY, writes=True)
@require_POST
def billing_voucher_toggle(request, sysid):
    from skeleton.billing.models import Voucher

    voucher = get_object_or_404(Voucher.objects, pk=sysid)
    active = _flag(request.POST, "active")
    try:
        with transaction.atomic():
            operations.set_voucher_active(
                request.user, voucher, active=active, expected_revision=_revision(request.POST)
            )
    except ConcurrentUpdate:
        return _tab_page(
            request, "vouchers", status=400, error=gettext("O voucher mudou desde que a página foi aberta.")
        )
    messages.success(request, gettext("Voucher ativado.") if active else gettext("Voucher desativado."))
    return redirect(_tab_url("vouchers"))


@platform_page(capability=CAPABILITY, writes=True)
@recent_authentication_required(allow_get=True)
@require_http_methods(["GET", "HEAD", "POST"])
def billing_provider(request, sysid=None):
    from skeleton.billing.models import ProviderAccount
    from skeleton.billing.providers.base import all_providers

    account = get_object_or_404(ProviderAccount.objects, pk=sysid) if sysid else None
    posted = request.method == "POST"
    form = ProviderAccountForm(request.POST if posted else None, account=account, providers=all_providers())

    def save(form):
        operations.save_provider_account(request.user, account, **form.terms())

    if posted:
        saved = _save(request, form, save, tab="providers", done=gettext("Conta de provedor salva."))
        if saved is not None:
            return saved
    creating = account is None
    return _form_page(
        request,
        form,
        title=gettext("Cadastrar conta") if creating else gettext("Editar %(name)s") % {"name": account.label},
        description=gettext("Os segredos nunca são exibidos. Salvar pede que você confirme a sua identidade."),
        note="" if creating else gettext("Endereço do webhook: %(url)s") % {"url": _webhook_url(request, account)},
        submit_label=gettext("Cadastrar conta") if creating else gettext("Salvar conta"),
        tab="providers",
        status=400 if posted else 200,
    )


# One organization -------------------------------------------------------------------------------


def _organization(sysid):
    from skeleton.tenancy.models import Organization

    return get_object_or_404(Organization.objects, pk=sysid)


def _base_bundles():
    from skeleton.system.models import AppBundle

    return list(AppBundle.objects.filter(kind="base", is_active=True).order_by("position", "label", "code"))


def _organization_url(organization):
    return reverse("platform:organization-billing", kwargs={"sysid": organization.pk})


@platform_page
@require_safe
def organization_billing(request, sysid):
    organization = _organization(sysid)
    snapshot = operations.account_snapshot(request.user, organization.pk)
    row = snapshot["standing"]
    owing = row is not None and row.overdue_count > 0
    now = timezone.now()
    return render(
        request,
        "skeleton/web/platform/organization_billing.html",
        {
            "platform_section": "organizations",
            "organization": organization,
            **snapshot,
            "invoices": [
                {
                    "invoice": invoice,
                    "status": "overdue" if invoice.status == "open" and invoice.due_at < now else invoice.status,
                }
                for invoice in snapshot["invoices"]
            ],
            "overdue": row if owing else None,
            "access_dates": access_dates(row, now=now) if owing else "",
        },
    )


def _invoice_label(invoice):
    owed = max(invoice.total - invoice.amount_paid, 0)
    return gettext("fatura %(number)s, %(amount)s") % {
        "number": invoice.number,
        "amount": money(owed or invoice.total, invoice.currency),
    }


def _describe_invoice_action(request, sysid, action):
    """Voiding an invoice or marking it paid by hand is confirmed, with the reason (#769)."""
    if action not in ("void", "paid"):
        return None
    organization = _organization(sysid)
    invoices = operations.account_snapshot(request.user, organization.pk)["invoices"]
    # The invoice of the link (GET), or the one the confirmation sends back (POST).
    chosen = request.GET.get("invoice") or request.POST.get("invoice", "")
    invoice = next((row for row in invoices if str(row.pk) == chosen), None)
    if invoice is None:
        raise Http404
    void = action == "void"
    number = {"number": invoice.number}
    return Confirmation(
        title=gettext("Anular fatura") if void else gettext("Dar baixa manual"),
        subject=f"{organization.name} · {_invoice_label(invoice)}",
        message=gettext("Use quando a cobrança está errada. Para um pagamento recebido por fora, dê baixa.")
        if void
        else gettext("Use quando o pagamento chegou por fora do provedor, como uma transferência."),
        consequences=(
            gettext("A fatura %(number)s deixa de ser cobrada") % number,
            gettext("Ela não pode voltar a ficar em aberto"),
        )
        if void
        else (
            gettext("A fatura %(number)s consta como paga, sem pagamento pelo provedor") % number,
            gettext("A baixa não pode ser desfeita"),
        ),
        submit_label=gettext("Anular fatura") if void else gettext("Dar baixa"),
        cancel_url=_organization_url(organization),
        hidden={"invoice": invoice.pk},
        reason_label=gettext("Motivo"),
        reason_required=True,
        template=PLATFORM_TEMPLATE,
        context={
            "platform_section": "organizations",
            "breadcrumbs": _organization_trail(
                organization, gettext("Anular fatura") if void else gettext("Dar baixa")
            ),
        },
    )


def _organization_trail(organization, title):
    return [
        {"label": organization.name, "url": reverse("platform:organization", args=(organization.pk,))},
        {"label": gettext("Cobrança"), "url": _organization_url(organization)},
        {"label": title},
    ]


def _invoice_id(data):
    try:
        return UUID(str(data.get("invoice")))
    except ValueError:
        raise ValidationError(gettext("A fatura não existe mais.")) from None


@platform_page
@confirmation_step(_describe_invoice_action)
@require_http_methods(["GET", "HEAD", "POST"])
def organization_billing_action(request, sysid, action):
    if action not in ORGANIZATION_ACTIONS:
        raise Http404
    organization = _organization(sysid)
    if action in ("paid", "void"):
        return _invoice_action(request, organization, action)
    return {"extend": _extend, "courtesy": _courtesy, "day": _billing_day}[action](request, organization)


def _invoice_action(request, organization, action):
    data, reason = request.POST, str(request.POST.get("reason", ""))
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
            _describe_invoice_action(request, organization.pk, action),
            status=400,
            error=" ".join(validation_messages(error)),
            reason=reason,
        )
    messages.success(request, gettext("Fatura baixada.") if action == "paid" else gettext("Fatura anulada."))
    return redirect("platform:organization-billing", sysid=organization.pk)


def _action_page(request, organization, form, *, title, description, submit_label, consequences=()):
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "organizations",
            "breadcrumbs": _organization_trail(organization, title),
            "title": title,
            "description": description,
            "form": form,
            "consequences": consequences,
            "submit_label": submit_label,
            "cancel_url": _organization_url(organization),
        },
        status=400 if request.method == "POST" else 200,
    )


def _run(request, organization, form, action, *, done, field_map):
    """The redirect after ``action(values)``, or ``None`` with the refusal on the form."""
    if not form.is_valid():
        return None
    try:
        with transaction.atomic():
            action(form.cleaned_data)
    except ValidationError as error:
        service_error(form, error, field_map)
    except ConcurrentUpdate:
        form.add_error(None, gettext("A cobrança mudou desde que a página foi aberta. Recarregue e tente de novo."))
    else:
        messages.success(request, done)
        return redirect("platform:organization-billing", sysid=organization.pk)
    return None


def _extend(request, organization):
    """More time to pay: a short page that says what happens when it ends (#1491)."""
    snapshot = operations.account_snapshot(request.user, organization.pk)
    account, row = snapshot["account"], snapshot["standing"]
    if request.method == "POST":
        form = ExtendAccessForm(request.POST)
        saved = _run(
            request,
            organization,
            form,
            lambda values: operations.extend_access(
                request.user,
                organization.pk,
                until=day_start(values["until"]),
                reason=values["reason"],
                expected_revision=values["revision"],
            ),
            done=gettext("Prazo de acesso salvo."),
            field_map={"until": "until", "reason": "reason"},
        )
        if saved is not None:
            return saved
    else:
        until = account.access_override_until if account is not None else None
        form = ExtendAccessForm(
            initial={
                "until": until.astimezone(UTC).date() if until else None,
                "revision": account.revision if account is not None else None,
            }
        )
    consequences = [gettext("Até o fim do prazo, %(name)s usa tudo normalmente") % {"name": organization.name}]
    if row is not None and row.overdue_count:
        consequences += [
            gettext("A fatura %(number)s continua vencida e em aberto") % {"number": row.invoice_number},
            gettext("Se ela não for paga até lá, o acesso volta a ser o de uma conta em atraso"),
        ]
        subject = gettext("fatura %(number)s, %(amount)s") % {
            "number": row.invoice_number,
            "amount": money(row.overdue_amount, row.currency),
        }
        description = f"{organization.name} · {subject}"
    else:
        description = gettext("%(name)s não tem fatura vencida agora.") % {"name": organization.name}
    return _action_page(
        request,
        organization,
        form,
        title=gettext("Prorrogar o acesso"),
        description=description,
        submit_label=gettext("Salvar prazo"),
        consequences=consequences,
    )


def _courtesy(request, organization):
    bundles = _base_bundles()
    form = CourtesyForm(request.POST if request.method == "POST" else None, bundles=bundles)
    if request.method == "POST":
        saved = _run(
            request,
            organization,
            form,
            lambda values: operations.grant_courtesy(
                request.user,
                organization.pk,
                next(bundle for bundle in bundles if str(bundle.pk) == values["bundle"]),
                reason=values["reason"],
            ),
            done=gettext("Cortesia concedida."),
            field_map={"bundle": "bundle", "price": "bundle", "reason": "reason"},
        )
        if saved is not None:
            return saved
    return _action_page(
        request,
        organization,
        form,
        title=gettext("Conceder cortesia"),
        description=gettext("Um pacote sem custo para %(name)s.") % {"name": organization.name},
        submit_label=gettext("Conceder cortesia"),
        consequences=[
            gettext("O pacote escolhido passa a ser o da organização, com os aplicativos dele"),
            gettext("Todas as renovações saem sem cobrança"),
        ],
    )


def _billing_day(request, organization):
    """The platform changes the billing day with a reason, under the subscription's revision (#1036)."""
    subscription = operations.account_snapshot(request.user, organization.pk)["subscription"]
    if subscription is None:
        raise Http404
    if request.method == "POST":
        form = BillingDayForm(request.POST)
        saved = _run(
            request,
            organization,
            form,
            lambda values: operations.set_billing_day(
                request.user,
                organization.pk,
                day=values["day"],
                reason=values["reason"],
                expected_revision=values["revision"],
            ),
            done=gettext("Dia da fatura alterado."),
            field_map={"day": "day", "reason": "reason"},
        )
        if saved is not None:
            return saved
    else:
        form = BillingDayForm(
            initial={"day": subscription.billing_anchor_day, "revision": subscription.revision, "reason": ""}
        )
    return _action_page(
        request,
        organization,
        form,
        title=gettext("Mudar o dia da fatura"),
        description=gettext("%(name)s · próxima fatura em %(day)s.")
        % {"name": organization.name, "day": day(subscription.current_period_end)},
        submit_label=gettext("Salvar dia da fatura"),
    )
