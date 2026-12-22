"""The organization's consumption (/o/<org>/billing/consumption/, #1087), over ``BillingService``.

It opens with members and storage against the allowance and how much still fits (#1489), then says
where the allowance comes from (base package, add-ons and what was contracted), the storage by
app and the meters of the apps. Whoever holds ``billing.manage`` changes the base package (the
billing page, which returns here) and, in one form, the members and GB contracted and the cap on
the excess (``adjust``, confirmed first, saying when it takes effect and the new monthly total). With
billing off the page says so and only reads the packages' allowance and the use of now.

It lives under the ``billing`` segment, so it stays reachable while the organization's access is
limited, like the billing pages.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.capabilities import BILLING_MANAGE, BILLING_VIEW, has_capability
from skeleton.service_api import errors as service_errors
from skeleton.service_api.billing import BillingService
from skeleton.web.confirm import Confirmation, confirmation_page
from skeleton.web.views import tenant_page

MB = 1_048_576
MAX_QUANTITY = 100_000


def consumption_url(organization_id):
    return reverse("billing-consumption", kwargs={"organization_id": organization_id})


def _price(amount, currency):
    from skeleton.web.templatetags.billing import price

    return price(amount, currency)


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


def _meter_view(meter, *, storage, reserved=0):
    """What the page shows of one meter: the share used, what still fits and whether it passed the cap.

    ``reserved`` are the seats the open invitations hold, already taken from what still fits.
    """
    total = meter.included_total
    return {
        "meter": meter,
        "percent": _percent(meter.used, total),
        "left": None if total is None else max(total - meter.used - reserved, 0),
        "over_cap": meter.cap is not None and total is not None and meter.used > total + meter.cap,
        "cap": None if meter.cap is None else (meter.cap // MB if storage else meter.cap),
    }


def _app_meters(statuses):
    """The contracted meters of the period with the share of the limit used (#525); unlimited ones are left out."""
    rows = []
    for status in statuses:
        if status.overage == "unlimited":
            continue
        bound = status.limit if status.limit else status.included
        percent = min(100, status.used * 100 // bound) if bound else 0
        rows.append({"status": status, "percent": percent, "bound": bound})
    return rows


def _storage_by_app(names):
    from skeleton.billing.models import UsageSnapshot

    snapshot = UsageSnapshot.objects.order_by("-day").first()
    if snapshot is None:
        return []
    rows = [(names.get(label, label), used) for label, used in (snapshot.by_app or {}).items()]
    return sorted(rows, key=lambda row: (-row[1], row[0]))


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


class AdjustForm(forms.Form):
    """Members and GB beyond the packages and the cap on what goes over them, reviewed before it is saved.

    The hidden fields are what the person saw (the quantities and the subscription's revision): the
    services refuse the change when any of them moved.
    """

    members = forms.IntegerField(
        label=gettext_lazy("Usuários além da franquia"), min_value=0, max_value=MAX_QUANTITY, required=False
    )
    storage = forms.IntegerField(
        label=gettext_lazy("Espaço além da franquia, em GB"), min_value=0, max_value=MAX_QUANTITY, required=False
    )
    members_cap = forms.IntegerField(
        label=gettext_lazy("Limite de usuários a mais"),
        min_value=0,
        required=False,
        help_text=gettext_lazy("Vazio: sem limite."),
    )
    storage_cap = forms.IntegerField(
        label=gettext_lazy("Limite de espaço a mais, em MB"),
        min_value=0,
        required=False,
        help_text=gettext_lazy("Vazio: sem limite."),
    )
    seen_members = forms.IntegerField(min_value=0, required=False, widget=forms.HiddenInput)
    seen_storage = forms.IntegerField(min_value=0, required=False, widget=forms.HiddenInput)
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    sections = ((None, (("members", 6), ("storage", 6), ("members_cap", 6), ("storage_cap", 6))),)

    def __init__(self, data=None, *, consumption):
        self.consumption = consumption
        super().__init__(data, initial=_seen(consumption))
        for name, meter, text in (
            ("members", consumption.members, gettext_lazy("%(price)s cada, por mês.")),
            ("storage", consumption.storage, gettext_lazy("%(price)s por GB, por mês.")),
        ):
            if meter.contract_unit_amount is None:  # The base package does not sell it.
                del self.fields[name]
            else:
                self.fields[name].help_text = text % {"price": _price(meter.contract_unit_amount, consumption.currency)}
        for name in self.fields:
            self.fields[name].widget.attrs.setdefault("inputmode", "numeric")

    def changes(self):
        """``(allowances, cap)``: ``[(metric, before, after)]`` and ``(members, storage MB)`` or ``None``."""
        data = self.cleaned_data
        allowances = []
        for metric in ("members", "storage"):
            if metric not in self.fields:
                continue
            seen = data.get(f"seen_{metric}") or 0
            wanted = data.get(metric) or 0
            if wanted != seen:
                allowances.append((metric, seen, wanted))
        now = _seen(self.consumption)
        cap = (data.get("members_cap"), data.get("storage_cap"))
        return allowances, (cap if cap != (now["members_cap"], now["storage_cap"]) else None)


def _seen(data):
    """The values in force (or already scheduled) that the form starts from."""
    quantities = {
        name: meter.scheduled_quantity if meter.scheduled_quantity is not None else meter.contracted_quantity
        for name, meter in (("members", data.members), ("storage", data.storage))
    }
    return {
        **quantities,
        "seen_members": quantities["members"],
        "seen_storage": quantities["storage"],
        "members_cap": data.members.cap,
        "storage_cap": None if data.storage.cap is None else data.storage.cap // MB,
        "revision": data.revision,
    }


def _page(request, organization_id, *, data=None, form=None, error="", status=200):
    from skeleton.tenancy.invitations import pending_invitations

    service = BillingService()
    actor = request.user
    data = data or service.consumption(actor=actor)
    names = _app_names()
    here = consumption_url(organization_id)
    base = data.packages.base
    offers = service.packages(actor=actor) if data.billing else ()
    ends = dict(data.packages.addon_ends)
    can_manage = data.billing and has_capability(actor, BILLING_MANAGE)
    can_adjust = can_manage and data.can_contract and data.revision is not None
    invitations = pending_invitations()
    package_url = f"{reverse('billing-package', args=[organization_id])}?{urlencode({'next': here})}"
    others = any(offer.kind == "base" and (base is None or offer.code != base.code) for offer in offers)
    return render(
        request,
        "skeleton/web/consumption.html",
        {
            "organization_id": organization_id,
            "consumption": data,
            "base_apps": [names.get(label, label) for label in base.apps] if base is not None else [],
            "addon_rows": [
                {
                    "offer": addon,
                    "apps": [names.get(label, label) for label in addon.apps],
                    "ends_at": ends.get(addon.code),
                }
                for addon in data.packages.addons
            ],
            "members": _meter_view(data.members, storage=False, reserved=invitations),
            "storage": _meter_view(data.storage, storage=True),
            "invitations": invitations,
            "app_meters": _app_meters(service.usage(actor=actor)) if data.billing else [],
            "storage_by_app": _storage_by_app(names) if data.billing else [],
            "can_manage": can_manage,
            "form": (form or AdjustForm(consumption=data)) if can_adjust else None,
            "form_error": error,
            "contracted_monthly": _contracted_monthly(data),
            "package_url": package_url if can_manage and others else "",
        },
        status=status,
    )


@tenant_page(capability=BILLING_VIEW)
@require_safe
def consumption(request, organization_id):
    return _page(request, organization_id)


def _new_total(data, allowances):
    """The fixed monthly total with the quantities asked for instead of the contracted ones."""
    if data.monthly_total is None:
        return None
    total = data.monthly_total
    for metric, _, wanted in allowances:
        meter = data.members if metric == "members" else data.storage
        total += (wanted - meter.contracted_quantity) * (meter.contract_unit_amount or 0)
    return total


def _allowance_line(data, metric, before, after):
    """One change of quantity in words: from how much to how much, and when it takes effect."""
    meter = data.members if metric == "members" else data.storage
    if metric == "members":
        what = gettext("Usuários além da franquia: de %(before)s para %(after)s.")
    else:
        what = gettext("Espaço além da franquia: de %(before)s GB para %(after)s GB.")
    if after > meter.contracted_quantity:
        when = gettext("Vale agora; a próxima fatura cobra o proporcional de hoje até %(date)s.")
    elif after == meter.contracted_quantity:
        when = gettext("A quantidade em vigor continua; a redução agendada é desfeita.")
    else:
        when = gettext("Vale em %(date)s, no fim do período já pago, sem reembolso.")
    return f"{what % {'before': before, 'after': after}} {when % {'date': _day(data.period_end)}}"


def _cap_line(cap):
    members, storage_mb = cap
    if members is None and storage_mb is None:
        return gettext("O que passar da franquia fica sem limite.")
    parts = []
    if members is not None:
        parts.append(ngettext("%(n)s usuário", "%(n)s usuários", members) % {"n": members})
    if storage_mb is not None:
        parts.append(f"{storage_mb} MB")
    return gettext(
        "Acima da franquia, no máximo %(limit)s: depois disso, novas pessoas e novos arquivos são recusados. "
        "Nada do que já existe é removido."
    ) % {"limit": f" {gettext('e')} ".join(parts)}


def _confirmation(organization_id, data, form):
    allowances, cap = form.changes()
    lines = [_allowance_line(data, *change) for change in allowances]
    if cap is not None:
        lines.append(_cap_line(cap))
    if allowances:
        total = _new_total(data, allowances)
        if total is not None:
            lines.append(gettext("Novo total fixo por mês: %(total)s.") % {"total": _price(total, data.currency)})
    title = gettext("Ajustar usuários e espaço")
    return Confirmation(
        title=title,
        subject=gettext("Confira antes de salvar."),
        message="",
        consequences=tuple(lines),
        submit_label=gettext("Confirmar"),
        cancel_url=consumption_url(organization_id),
        hidden={name: "" if form.cleaned_data.get(name) is None else form.cleaned_data[name] for name in form.fields},
        template="skeleton/web/billing_confirm.html",
        context={
            "organization_id": organization_id,
            "terms": False,
            "breadcrumbs": [
                {
                    "label": gettext("Configuração"),
                    "url": reverse("web:organization-admin", kwargs={"organization_id": organization_id}),
                },
                {"label": gettext("Consumo"), "url": consumption_url(organization_id)},
                {"label": title, "url": ""},
            ],
        },
    )


def _first_error(error):
    return next(iter(next(iter(error.errors.values()), ())), gettext("Verifique os campos informados."))


def _apply(service, actor, form):
    """Save every change of the form together: all of them or none."""
    allowances, cap = form.changes()
    data = None
    with transaction.atomic():
        if cap is not None:  # First: it checks the revision the person saw, which the quantities do not move.
            data = service.set_overage_cap(
                actor=actor, members=cap[0], storage_mb=cap[1], expected_revision=form.cleaned_data["revision"]
            )
        for metric, seen, wanted in allowances:
            data = service.set_contracted_allowance(actor=actor, metric=metric, quantity=wanted, expected_quantity=seen)
    return data


@tenant_page(capability=BILLING_MANAGE)
@require_http_methods(["GET", "HEAD", "POST"])
def consumption_action(request, organization_id, action):
    """Review (GET) and save (POST) the members and GB contracted and the cap on the excess."""
    if action in ("allowance", "cap") and request.method != "POST":  # Their own forms until 0.41.
        return redirect(consumption_url(organization_id))
    if action != "adjust":
        raise Http404
    service = BillingService()
    data = service.consumption(actor=request.user)
    if not data.billing or not data.can_contract or data.revision is None:
        raise Http404
    values = request.POST if request.method == "POST" else request.GET
    form = AdjustForm(values, consumption=data)
    if not form.is_valid():
        return _page(request, organization_id, data=data, form=form, status=400)
    allowances, cap = form.changes()
    if not allowances and cap is None:
        messages.info(request, gettext("Nada mudou: os valores já são esses."))
        return redirect(consumption_url(organization_id))
    if request.method != "POST":
        return confirmation_page(request, _confirmation(organization_id, data, form))
    try:
        result = _apply(service, request.user, form)
    except service_errors.InvalidInput as error:
        return confirmation_page(
            request, _confirmation(organization_id, data, form), status=400, error=_first_error(error)
        )
    except service_errors.Conflict as error:
        if error.code == "organization_restricted":
            message = gettext("Regularize a cobrança antes de mudar o consumo.")
            return confirmation_page(request, _confirmation(organization_id, data, form), status=409, error=message)
        # What the person typed stays on the form, over the values in force now: nothing is saved by itself.
        fresh = {**values.dict(), **{name: _seen(data)[name] for name in ("seen_members", "seen_storage", "revision")}}
        return _page(
            request,
            organization_id,
            data=data,
            form=AdjustForm(fresh, consumption=data),
            error=gettext("O consumo mudou em outra aba ou por outra pessoa. Confira os valores e revise de novo."),
            status=409,
        )
    scheduled = any(
        meter.scheduled_quantity is not None
        for metric, meter in (("members", result.members), ("storage", result.storage))
        if metric in {change[0] for change in allowances}
    )
    if scheduled:
        messages.success(request, gettext("Salvo. A redução vale em %(date)s.") % {"date": _day(result.period_end)})
    else:
        messages.success(request, gettext("Usuários e espaço ajustados."))
    return redirect(consumption_url(organization_id))
