"""The organization's consumption (/o/<org>/billing/consumption/, #1087), over ``BillingService``.

One page with what the organization consumes of its packages: the base package and the add-ons
with their allowance and price, then members and storage against the allowance (base package,
add-ons, the quantity contracted), the peak and the excess of the period and the cap on the excess.
Whoever holds ``billing.manage`` changes the base package and the add-ons there (the billing
pages, which return here) and the members and GB contracted and the cap (``consumption_action``,
confirmed first, saying when it takes effect and the new monthly total). With billing off the
page only reads the packages' allowance and the use of now.

It lives under the ``billing`` segment, so it stays reachable while the organization's access is
limited, like the billing pages.
"""

from __future__ import annotations

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_POST, require_safe

from skeleton.access.capabilities import BILLING_MANAGE, BILLING_VIEW, has_capability
from skeleton.service_api import errors as service_errors
from skeleton.service_api.billing import BillingService
from skeleton.web.confirm import Confirmation, confirmation_page, confirmation_step
from skeleton.web.views import tenant_page

ACTIONS = frozenset({"allowance", "cap"})
METRICS = ("members", "storage")
MB = 1_048_576
GB = 1024 * MB


def consumption_url(organization_id):
    return reverse("billing-consumption", kwargs={"organization_id": organization_id})


def _money(amount, currency):
    from skeleton.web.templatetags.billing import money

    return money(amount, currency)


def _day(moment):
    from django.utils import formats, timezone

    return formats.date_format(timezone.localtime(moment), "SHORT_DATE_FORMAT")


def _app_names():
    from skeleton.system.app_registry import all_apps

    return {manifest.app_label: str(manifest.label or manifest.app_label) for manifest in all_apps()}


def _percent(used, bound):
    if not bound:
        return None
    return min(100, used * 100 // bound)


def _meter_view(meter, *, storage):
    """What the page shows of one meter; storage counts in MB (and contracted in GB)."""
    scale = MB if storage else 1
    total = meter.included_total
    return {
        "meter": meter,
        "percent": _percent(meter.used, total),
        "over_cap": meter.cap is not None and total is not None and meter.used > total + meter.cap,
        "scale": scale,
    }


def _contracted_monthly(data):
    """What the members and GB contracted cost per month; ``None`` without billing or without any."""
    if not data.billing:
        return None
    total, found = 0, False
    for meter in (data.members, data.storage):
        if meter.contracted_quantity and meter.contract_unit_amount is not None:
            total += meter.contracted_quantity * meter.contract_unit_amount
            found = True
    return total if found else None


@tenant_page(capability=BILLING_VIEW)
@require_safe
def consumption(request, organization_id):
    service = BillingService()
    actor = request.user
    data = service.consumption(actor=actor)
    names = _app_names()
    owned = {addon.code for addon in data.packages.addons}
    here = consumption_url(organization_id)
    offers = service.packages(actor=actor) if data.billing else ()
    ends = dict(data.packages.addon_ends)
    return render(
        request,
        "skeleton/web/consumption.html",
        {
            "organization_id": organization_id,
            "consumption": data,
            "base_apps": [names.get(label, label) for label in data.packages.base.apps] if data.packages.base else [],
            "addon_rows": [
                {
                    "offer": addon,
                    "apps": [names.get(label, label) for label in addon.apps],
                    "ends_at": ends.get(addon.code),
                }
                for addon in data.packages.addons
            ],
            "available_addons": [offer for offer in offers if offer.kind == "addon" and offer.code not in owned],
            "other_bases": [
                offer
                for offer in offers
                if offer.kind == "base" and (data.packages.base is None or offer.code != data.packages.base.code)
            ],
            "members": _meter_view(data.members, storage=False),
            "storage": _meter_view(data.storage, storage=True),
            "can_manage": data.billing and has_capability(actor, BILLING_MANAGE),
            "contracted_monthly": _contracted_monthly(data),
            "storage_cap_mb": None if data.storage.cap is None else data.storage.cap // MB,
            "here": here,
            "choose_package_url": f"{reverse('billing-package', args=[organization_id])}?{urlencode({'next': here})}",
        },
    )


def _int(value, *, optional=False):
    text = str(value if value is not None else "").strip()
    if not text and optional:
        return None
    if not text.isdigit():
        raise ValueError
    return int(text)


def _params(request):
    return request.POST if request.method == "POST" else request.GET


def _new_total(consumption_data, metric, quantity):
    """The fixed monthly total with ``quantity`` of ``metric`` contracted instead of the current one."""
    meter = consumption_data.members if metric == "members" else consumption_data.storage
    if consumption_data.monthly_total is None or meter.contract_unit_amount is None:
        return None
    return consumption_data.monthly_total + (quantity - meter.contracted_quantity) * meter.contract_unit_amount


def _describe_allowance(request, organization_id):
    params = _params(request)
    metric = str(params.get("metric", ""))
    if metric not in METRICS:
        raise Http404
    data = BillingService().consumption(actor=request.user)
    meter = data.members if metric == "members" else data.storage
    if meter.contract_unit_amount is None:
        raise Http404
    try:
        quantity = _int(params.get("quantity"))
        expected = _int(params.get("expected_quantity"))
    except ValueError:
        quantity, expected = None, None
    unit = _money(meter.contract_unit_amount, data.currency)
    current = meter.scheduled_quantity if meter.scheduled_quantity is not None else meter.contracted_quantity
    if metric == "members":
        title = gettext("Usuários contratados")
        what = ngettext("%(n)s usuário", "%(n)s usuários", quantity or 0) % {"n": quantity or 0}
        price = gettext("%(price)s por usuário por mês") % {"price": unit}
    else:
        title = gettext("Espaço contratado")
        what = gettext("%(n)s GB") % {"n": quantity or 0}
        price = gettext("%(price)s por GB por mês") % {"price": unit}
    if quantity is None or expected is None:
        message = gettext("Informe a quantidade.")
    elif quantity > meter.contracted_quantity:
        message = gettext("Vale agora; a próxima fatura cobra o proporcional de hoje até %(date)s.") % {
            "date": _day(data.period_end)
        }
    elif quantity == meter.contracted_quantity:
        message = gettext("A quantidade em vigor continua; a redução agendada é desfeita.")
    else:
        message = gettext("Vale em %(date)s, no fim do período já pago, sem reembolso.") % {
            "date": _day(data.period_end)
        }
    total = _new_total(data, metric, quantity or 0)
    if total is not None and quantity is not None:
        message = f"{message} " + gettext("Novo total fixo por mês: %(total)s (%(price)s).") % {
            "total": _money(total, data.currency),
            "price": price,
        }
    return Confirmation(
        title=title,
        subject=what,
        message=message,
        submit_label=gettext("Confirmar"),
        cancel_url=consumption_url(organization_id),
        hidden={
            "metric": metric,
            "quantity": "" if quantity is None else quantity,
            "expected_quantity": current if expected is None else expected,
        },
        template="skeleton/web/billing_confirm.html",
        context={"organization_id": organization_id, "terms": False},
    )


def _describe_cap(request, organization_id):
    params = _params(request)
    data = BillingService().consumption(actor=request.user)
    if data.revision is None:
        raise Http404
    try:
        members = _int(params.get("members"), optional=True)
        storage_mb = _int(params.get("storage_mb"), optional=True)
    except ValueError:
        members, storage_mb = None, None
    parts = [
        gettext("usuários: %(value)s") % {"value": members if members is not None else gettext("sem teto")},
        gettext("espaço: %(value)s") % {"value": f"{storage_mb} MB" if storage_mb is not None else gettext("sem teto")},
    ]
    message = gettext(
        "O teto vale para o que vier daqui em diante: acima dele, novas pessoas e novos arquivos são recusados. "
        "Nada do que já existe é removido."
    )
    return Confirmation(
        title=gettext("Teto do excedente"),
        subject="; ".join(parts),
        message=message,
        submit_label=gettext("Salvar o teto"),
        cancel_url=consumption_url(organization_id),
        hidden={
            "members": "" if members is None else members,
            "storage_mb": "" if storage_mb is None else storage_mb,
            "expected_revision": params.get("expected_revision") or data.revision,
        },
        template="skeleton/web/billing_confirm.html",
        context={"organization_id": organization_id, "terms": False},
    )


def _describe(request, organization_id, action):
    if action == "allowance":
        return _describe_allowance(request, organization_id)
    if action == "cap":
        return _describe_cap(request, organization_id)
    raise Http404


def _first_error(error):
    return next(iter(next(iter(error.errors.values()), ())), gettext("Verifique os campos informados."))


def _conflict_message(error):
    if error.code == "organization_restricted":
        return gettext("Regularize a cobrança antes de mudar o consumo.")
    if error.code == "stale_revision":
        return gettext("O consumo mudou em outra aba ou por outra pessoa. Confira os valores e tente de novo.")
    return gettext("A operação conflita com o estado atual.")


@tenant_page(capability=BILLING_MANAGE)
@confirmation_step(_describe)
@require_POST
def consumption_action(request, organization_id, action):
    """Change the members or GB contracted (``allowance``) or the cap on the excess (``cap``), from its confirmation."""
    if action not in ACTIONS:
        raise Http404
    service = BillingService()
    confirmation = _describe(request, organization_id, action)
    data = request.POST
    try:
        if action == "allowance":
            try:
                quantity = _int(data.get("quantity"))
                expected = _int(data.get("expected_quantity"))
            except ValueError:
                return confirmation_page(
                    request, confirmation, status=400, error=gettext("Informe um número inteiro de 0 a 100.000.")
                )
            metric = str(data.get("metric", ""))
            result = service.set_contracted_allowance(
                actor=request.user, metric=metric, quantity=quantity, expected_quantity=expected
            )
            meter = result.members if metric == "members" else result.storage
            if meter.scheduled_quantity is not None:
                messages.success(
                    request,
                    gettext("A redução vale em %(date)s.") % {"date": _day(result.period_end)},
                )
            elif metric == "members":
                messages.success(request, gettext("Usuários contratados: %(n)s.") % {"n": meter.contracted_quantity})
            else:
                messages.success(request, gettext("Espaço contratado: %(n)s GB.") % {"n": meter.contracted_quantity})
        else:
            try:
                members = _int(data.get("members"), optional=True)
                storage_mb = _int(data.get("storage_mb"), optional=True)
                revision = _int(data.get("expected_revision"))
            except ValueError:
                return confirmation_page(request, confirmation, status=400, error=gettext("Informe números inteiros."))
            service.set_overage_cap(
                actor=request.user, members=members, storage_mb=storage_mb, expected_revision=revision
            )
            messages.success(request, gettext("Teto do excedente salvo."))
    except service_errors.InvalidInput as error:
        return confirmation_page(request, confirmation, status=400, error=_first_error(error))
    except service_errors.Conflict as error:
        return confirmation_page(request, confirmation, status=409, error=_conflict_message(error))
    return redirect(consumption_url(organization_id))
