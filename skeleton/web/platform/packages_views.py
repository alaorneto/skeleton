"""Packages at /platform/packages/ (#714, #1032, #1035) and the packages of one organization.

One page lists the base packages and the add-ons, with how many organizations have each and the
current price; one form creates or edits a package with its apps, allowance and, with billing
on, its price. Saving is one transaction: the package (CAS on its revision), then the billing
product and, when a price is typed, a new price version (``skeleton.billing.packages``; equal
terms write nothing). A refusal of any service comes back on the form with status 400 and the
values typed, never 500. The detail page also lists the price versions, sets the price in
another currency and deactivates a version (with confirmation). The old /platform/bundles/
addresses redirect here, keeping their route names.
"""

from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.billing import platform as billing_platform
from skeleton.common import money
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system import bundles, product_packages
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.forms import form_error

from .guards import platform_page
from .package_text import summaries
from .packages_forms import BASE, PackageForm, PackagePriceForm, billing_on, default_currency, suite_values

STALE = "Os dados mudaram desde que a página foi aberta. Recarregue e tente de novo."


def _meters():
    from skeleton.billing.usage import registered_usage_meters

    return registered_usage_meters() if billing_on() else ()


def _current_price(bundle):
    if bundle is None or not billing_on():
        return None
    from skeleton.billing.packages import current_price

    return current_price(bundle, default_currency())


def _initial(bundle):
    if bundle is None:
        return {"expected_revision": 0, "is_active": True, "position": 0, "kind": BASE}
    storage = bundle.included_storage_bytes
    return {
        **{name: getattr(bundle, name) for name in product_packages.FIELDS},
        "suites": suite_values(bundle.suites),
        "included_members" if bundle.kind == BASE else "addon_members": bundle.included_members,
        "included_storage_mb" if bundle.kind == BASE else "addon_storage_mb": None
        if storage is None
        else storage // product_packages.MB,
        "expected_revision": bundle.revision,
    }


def _form(bundle, data=None):
    return PackageForm(
        data, initial=_initial(bundle), bundle=bundle, meters=_meters(), current_price=_current_price(bundle)
    )


def _app_labels():
    from skeleton.system.app_registry import all_apps

    return {manifest.app_label: manifest.label or manifest.app_label for manifest in all_apps()}


def _rows():
    """Every package with its organizations and its current price in the instance currency."""
    from skeleton.system.models import AppBundle

    packages = list(
        AppBundle.objects.annotate(
            base_count=Count("organizations", filter=Q(organizations__deleted_at__isnull=True), distinct=True),
            addon_count=Count(
                "organization_addons", filter=Q(organization_addons__deleted_at__isnull=True), distinct=True
            ),
        ).order_by("position", "label", "code")
    )
    prices = {}
    if billing_on():
        from skeleton.billing.models import Price

        prices = {
            price.product.bundle_id: price
            for price in Price.objects.select_related("product").filter(
                product__bundle__in=packages,
                product__deleted_at__isnull=True,
                currency=default_currency(),
                is_active=True,
            )
        }
    labels = _app_labels()
    rows = {BASE: [], product_packages.ADDON: []}
    for package in packages:
        names = [labels.get(label, label) for label in product_packages.bundle_apps(package)]
        rows[package.kind].append(
            {
                "package": package,
                "apps": names,
                "suites": [item["suite_id"] for item in package.suites or []],
                "missing_suites": product_packages.uninstalled_suites(package),
                "organizations": package.base_count + package.addon_count,
                "storage_mb": None
                if package.included_storage_bytes is None
                else package.included_storage_bytes // product_packages.MB,
                "price": prices.get(package.pk),
            }
        )
    return {
        "sections": (
            ("base-heading", gettext("Pacotes base"), rows[BASE], gettext("Nenhum pacote base.")),
            ("addons-heading", gettext("Add-ons"), rows[product_packages.ADDON], gettext("Nenhum add-on.")),
        ),
        "columns": 8 if billing_on() else 7,
    }


def _versions(request, bundle):
    """The price versions of ``bundle``, newest first, with the organizations on each one now."""
    from skeleton.billing.packages import package_prices, price_subscribers

    prices = package_prices(bundle)
    counts = price_subscribers(actor=request.user, bundle=bundle) if prices else {}
    return {
        "versions": [
            {
                "price": price,
                "extra_storage_mb": None
                if price.extra_storage_mb_micros is None
                else money.format_micros(price.extra_storage_mb_micros, price.currency),
                "organizations": None if counts is None else counts.get(price.pk, 0),
            }
            for price in prices
        ],
        "counted": counts is not None,
    }


def _page(request, bundle, form, *, status=200, price_form=None):
    context = {
        "platform_section": "packages",
        "bundle": bundle,
        "form": form,
        "billing": billing_on(),
        "currency": default_currency(),
        "open_form": bundle is not None or status != 200,
        # Suites the package cites that are not installed now: they bring no app (#1142).
        "missing_suites": product_packages.uninstalled_suites(bundle) if bundle is not None else [],
    }
    if bundle is None:
        context.update(_rows())
    elif context["billing"]:
        context.update(_versions(request, bundle))
        context["price_form"] = price_form or PackagePriceForm(bundle=bundle, meters=_meters())
    return render(request, "skeleton/web/platform/packages.html", context, status=status)


def _save(request, bundle):
    from skeleton.billing.packages import ensure_product, product_of, set_package_price

    form = _form(bundle, request.POST)
    if not form.is_valid():
        return _page(request, bundle, form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            saved = product_packages.save_bundle(
                actor=request.user,
                data=data["package"],
                sysid=bundle.pk if bundle else None,
                expected_revision=data["expected_revision"],
            )
            if form.billing or product_of(saved) is not None:
                # The billing product follows the name and description of the package.
                ensure_product(saved)
            if data["price"] is not None:
                set_package_price(actor=request.user, bundle=saved, **data["price"])
    except ValidationError as exc:
        form_error(form, exc, field_map=form.field_map())
        return _page(request, bundle, form, status=400)
    except ConcurrentUpdate:
        form.add_error(None, gettext(STALE))
        return _page(request, bundle, form, status=409)
    messages.success(request, gettext("Pacote salvo."))
    return redirect("platform:package", sysid=saved.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def package_list(request):
    if request.method == "POST":
        return _save(request, None)
    return _page(request, None, _form(None))


def _bundle(sysid):
    from skeleton.system.models import AppBundle

    return get_object_or_404(AppBundle.objects, pk=sysid)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def package_detail(request, sysid):
    bundle = _bundle(sysid)
    if request.method == "POST":
        return _save(request, bundle)
    return _page(request, bundle, _form(bundle))


@platform_page
@require_POST
@recent_authentication_required
@transaction.atomic
def package_price(request, sysid):
    """The price of the package in another currency: a new version of that currency."""
    from skeleton.billing.packages import set_package_price

    if not billing_on():
        raise Http404
    bundle = _bundle(sysid)
    form = PackagePriceForm(request.POST, bundle=bundle, meters=_meters())
    if form.is_valid():
        try:
            with transaction.atomic():
                set_package_price(actor=request.user, bundle=bundle, **form.cleaned_data["price"])
        except ValidationError as exc:
            form_error(form, exc, field_map=form.field_map())
        else:
            messages.success(
                request,
                gettext("Preço em %(currency)s salvo.") % {"currency": form.cleaned_data["price"]["currency"]},
            )
            return redirect("platform:package", sysid=bundle.pk)
    return _page(request, bundle, _form(bundle), status=400, price_form=form)


def _active_price(sysid, currency):
    from skeleton.billing.models import Price

    if not billing_on():
        raise Http404
    bundle = _bundle(sysid)
    price = (
        Price.objects.filter(product__bundle=bundle, currency=str(currency or "").upper(), is_active=True)
        .select_related("product")
        .first()
    )
    if price is None:
        raise Http404
    return bundle, price


def _describe_price_deactivate(request, sysid, currency):
    bundle, price = _active_price(sysid, currency)
    return Confirmation(
        title=gettext("Desativar o preço"),
        subject=f"{bundle.label} · {price.currency}",
        message=gettext(
            "O pacote deixa de ser vendido nesta moeda: novas contratações são recusadas até um novo preço ser "
            "definido. As organizações que já contrataram esta versão continuam nela."
        ),
        submit_label=gettext("Desativar preço"),
        cancel_url=reverse("platform:package", kwargs={"sysid": bundle.pk}),
        eyebrow=gettext("Pacotes"),
        hidden={"revision": price.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "packages"},
    )


@platform_page
@confirmation_step(_describe_price_deactivate)
@require_POST
@recent_authentication_required
@transaction.atomic
def package_price_deactivate(request, sysid, currency):
    from skeleton.billing.packages import deactivate_package_price

    bundle, price = _active_price(sysid, currency)
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = -1  # A missing or malformed revision is a stale one.
    try:
        with transaction.atomic():
            deactivate_package_price(
                actor=request.user, bundle=bundle, currency=price.currency, expected_revision=revision
            )
    except ConcurrentUpdate:
        messages.error(request, gettext("O preço mudou desde que a página foi aberta."))
        return redirect("platform:package", sysid=bundle.pk)
    messages.success(request, gettext("Preço em %(currency)s desativado.") % {"currency": price.currency})
    return redirect("platform:package", sysid=bundle.pk)


# One organization's packages ------------------------------------------------------------------------------


def _limit_text(value):
    return gettext("ilimitado") if value is None else str(value)


def _organization(sysid):
    from skeleton.tenancy.models import Organization

    return get_object_or_404(Organization.objects, pk=sysid, is_active=True)


def _choose_page(request, organization, *, bundle, choices, current=None, addon=False):
    """Choose a package and see what changes, on one page (#1491): the choice is a GET, the change a POST."""
    preview = fees = None
    if bundle is not None and bundle != current:
        if billing_on():
            fees = billing_platform.monthly_change(request.user, organization.pk, bundle)
        preview = bundles.bundle_change_preview(actor=request.user, organization_id=organization.pk, bundle=bundle)
    texts = summaries(choices)
    title = (
        gettext("Adicionar add-on") if addon else gettext("Trocar o pacote de %(name)s") % {"name": organization.name}
    )
    return render(
        request,
        "skeleton/web/platform/organization_bundle.html",
        {
            "platform_section": "organizations",
            "breadcrumbs": [
                {"label": gettext("Organizações"), "url": reverse("platform:organizations")},
                {"label": organization.name, "url": reverse("platform:organization", args=(organization.pk,))},
                {"label": gettext("Adicionar add-on") if addon else gettext("Trocar o pacote")},
            ],
            "title": title,
            "description": gettext("Para %(name)s. Vale a partir de agora.") % {"name": organization.name}
            if addon
            else gettext("Escolha o pacote e confira o que muda antes de trocar."),
            "subject": organization,
            "addon": addon,
            "choices": [{"bundle": row, "text": texts[row.pk], "current": row == current} for row in choices],
            "current": current,
            "bundle": bundle,
            "preview": preview,
            "entering": _named(preview.entering) if preview else [],
            "leaving": _named(preview.leaving) if preview else [],
            "fees": fees,
            "action": reverse(
                "platform:organization-addons" if addon else "platform:organization-bundle", args=(organization.pk,)
            ),
        },
    )


def _named(labels):
    names = _app_labels()
    return [str(names.get(label, label)) for label in labels]


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_bundle(request, sysid):
    """GET ``?bundle=<code>`` previews the base package change; POST applies it (``lock_apps`` optional)."""
    from skeleton.system.models import AppBundle

    organization = _organization(sysid)
    posted = request.method == "POST"
    code = (request.POST if posted else request.GET).get("bundle") or ""
    active = AppBundle.objects.filter(kind=AppBundle.Kind.BASE, is_active=True).order_by("position", "label")
    choices = list(active)
    bundle = next((row for row in choices if row.code == code), None)
    if bundle is None and (posted or code):
        raise Http404
    if not posted:
        current = product_packages.bundle_of(organization.pk)
        return _choose_page(request, organization, bundle=bundle, choices=choices, current=current)
    before = bundles.bundle_change_preview(actor=request.user, organization_id=organization.pk, bundle=bundle)
    try:
        with transaction.atomic():
            row = bundles.assign_bundle(
                actor=request.user,
                organization_id=organization.pk,
                bundle=bundle,
                lock_apps=request.POST.get("lock_apps") == "on",
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else gettext("A organização mudou.")
        messages.error(request, detail)
        return redirect("platform:organization", sysid=organization.pk)
    if row.scheduled_bundle_id == bundle.pk:
        messages.success(request, gettext("Troca para o pacote %(bundle)s agendada.") % {"bundle": bundle.label})
        return redirect("platform:organization", sysid=organization.pk)
    messages.success(
        request,
        gettext("Pacote %(bundle)s atribuído. Limite de membros: %(before)s → %(after)s")
        % {
            "bundle": bundle.label,
            "before": _limit_text(before.members_before),
            "after": _limit_text(before.members_after),
        },
    )
    return redirect("platform:organization", sysid=organization.pk)


@platform_page
@require_http_methods(["GET", "HEAD", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_addons(request, sysid):
    """GET chooses an add-on and shows what changes; POST ``action=add|remove`` contracts or removes it (#1032)."""
    from skeleton.system.models import AppBundle

    organization = _organization(sysid)
    if request.method != "POST":
        held = {row.pk for row in product_packages.organization_packages(organization.pk).addons}
        active = AppBundle.objects.filter(kind=AppBundle.Kind.ADDON, is_active=True).order_by("position", "label")
        choices = [row for row in active if row.pk not in held]
        code = request.GET.get("bundle") or ""
        bundle = next((row for row in choices if row.code == code), None)
        if code and bundle is None:
            raise Http404
        return _choose_page(request, organization, bundle=bundle, choices=choices, addon=True)
    action = request.POST.get("action")
    if action not in ("add", "remove"):
        raise Http404
    addons = AppBundle.objects.filter(code=request.POST.get("bundle") or "", kind=AppBundle.Kind.ADDON)
    bundle = (addons.filter(is_active=True) if action == "add" else addons).first()
    if bundle is None:
        raise Http404
    try:
        with transaction.atomic():
            if action == "add":
                row = product_packages.assign_addon(actor=request.user, organization_id=organization.pk, bundle=bundle)
            else:
                row = product_packages.unassign_addon(
                    actor=request.user, organization_id=organization.pk, bundle=bundle
                )
    except (ValidationError, ConcurrentUpdate) as exc:
        detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else gettext("A organização mudou.")
        messages.error(request, detail)
        return redirect("platform:organization", sysid=organization.pk)
    if action == "add":
        message = gettext("Add-on %(bundle)s adicionado.")
    elif row.deleted_at is None:
        message = gettext("Add-on %(bundle)s sai no fim do período.")
    else:
        message = gettext("Add-on %(bundle)s removido.")
    messages.success(request, message % {"bundle": bundle.label})
    return redirect("platform:organization", sysid=organization.pk)
