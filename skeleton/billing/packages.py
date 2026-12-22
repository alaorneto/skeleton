"""The price of a package (#1034): one billing product per package and price versions per currency.

A package (``sk_system.AppBundle``, ``skeleton.system.product_packages``) says what an
organization gets: apps, members and MB. Billing says what it costs: the package's ``Product``
(kind ``base_plan`` for a base package, ``addon`` for an add-on) and its ``Price`` versions. A
price's terms never change: a new version replaces the current one of its currency, which stays
with the organizations that contracted it (grandfathering), and new contracts get the current one.

- A base package's price: the monthly ``unit_amount`` (``0``: free), the price of each member
  above the allowance (``extra_member_amount``, optional) and of each MB above it
  (``extra_storage_mb_micros``, millionths of the minor unit, optional), and usage meters.
- An add-on's price: the monthly ``unit_amount`` only (its meters may only add ``included``).

Only the platform writes (``billing.operate``); every price is monthly (``month``/``1``).
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from skeleton.common import money

BASE = "base"
MAX_AMOUNT = 10**15


def product_kind(bundle: Any) -> str:
    from .models import Product

    return Product.Kind.BASE_PLAN if bundle.kind == BASE else Product.Kind.ADDON


def product_of(bundle: Any) -> Any:
    """The live billing product of ``bundle``, or ``None``."""
    from .models import Product

    return Product.objects.filter(bundle=bundle).first()


@transaction.atomic
def ensure_product(bundle: Any) -> Any:
    """The billing product of ``bundle``: created the first time, its name and description kept in step."""
    from .models import Product

    product = Product.objects.select_for_update().filter(bundle=bundle).first()
    if product is None:
        if Product.objects.filter(code=bundle.code).exists():
            message = gettext("Já existe um produto de cobrança antigo com o código deste pacote.")
            raise ValidationError({"code": ValidationError(message, code="product_code_taken")})
        product = Product(
            code=bundle.code,
            kind=product_kind(bundle),
            bundle=bundle,
            name=bundle.label,
            description=bundle.description or "",
        )
        try:
            with transaction.atomic():
                product.save()
        except IntegrityError:
            # Another transaction created it first: use theirs.
            product = Product.objects.select_for_update().get(bundle=bundle)
        return product
    wanted = {"name": bundle.label, "description": bundle.description or ""}
    changed = {name for name, value in wanted.items() if getattr(product, name) != value}
    for name in changed:
        setattr(product, name, wanted[name])
    if changed:
        product.save(update_fields=changed)
    return product


def current_price(bundle: Any, currency: str) -> Any:
    """The active price of ``bundle`` in ``currency`` (what new contracts get), or ``None``."""
    from .models import Price

    if bundle is None:
        return None
    return (
        Price.objects.select_related("product")
        .filter(product__bundle=bundle, product__deleted_at__isnull=True, currency=currency, is_active=True)
        .first()
    )


def active_amounts(bundle_ids: Any, currency: str) -> dict[Any, int]:
    """The monthly amount new contracts pay in ``currency``, by package; one without a price is left out."""
    from .models import Price

    return dict(
        Price.objects.filter(
            product__bundle_id__in=list(bundle_ids),
            product__deleted_at__isnull=True,
            currency=currency,
            is_active=True,
        ).values_list("product__bundle_id", "unit_amount")
    )


def package_prices(bundle: Any) -> list[Any]:
    """Every price version of ``bundle``, newest first (active and inactive, every currency)."""
    from .models import Price

    return list(
        Price.objects.select_related("product")
        .filter(product__bundle=bundle)
        .order_by("currency", "-created_at", "-sysid")
    )


def _amount(value: Any, name: str, *, required: bool) -> int | None:
    if value is None:
        if required:
            raise ValidationError({name: gettext("Informe o valor.")})
        return None
    if type(value) is not int or not 0 <= value <= MAX_AMOUNT:
        raise ValidationError({name: gettext("Use um inteiro maior ou igual a zero, na menor unidade da moeda.")})
    return value


def _terms(bundle: Any, **values: Any) -> dict[str, Any]:
    from .usage import validate_usage

    kind = product_kind(bundle)
    terms = {
        "unit_amount": _amount(values["unit_amount"], "unit_amount", required=True),
        "extra_member_amount": _amount(values["extra_member_amount"], "extra_member_amount", required=False),
        "extra_storage_mb_micros": _amount(
            values["extra_storage_mb_micros"], "extra_storage_mb_micros", required=False
        ),
        "usage": dict(values["usage"] or {}),
    }
    if kind != "base_plan" and (
        terms["extra_member_amount"] is not None or terms["extra_storage_mb_micros"] is not None
    ):
        message = gettext("Só o pacote base tem preço adicional.")
        raise ValidationError({"extra_member_amount": ValidationError(message, code="addon_extra")})
    validate_usage(terms["usage"], product_kind=kind)
    return terms


def _same(price: Any, terms: dict[str, Any]) -> bool:
    return all(getattr(price, name) == value for name, value in terms.items()) and (
        price.interval,
        price.interval_count,
    ) == ("month", 1)


@transaction.atomic
def set_package_price(
    *,
    actor: Any,
    bundle: Any,
    currency: str,
    unit_amount: int,
    extra_member_amount: int | None = None,
    extra_storage_mb_micros: int | None = None,
    usage: dict[str, Any] | None = None,
) -> Any:
    """A new version of the price of ``bundle`` in ``currency``; the current one is deactivated.

    The same terms as the current version write nothing and return it (idempotent).
    """
    from .models import Price
    from .platform import require_operator

    require_operator(actor)
    if bundle is None or bundle.deleted_at is not None:
        raise ValidationError({"bundle": gettext("Escolha um pacote.")})
    currency = money.validate_currency(str(currency or "").strip().upper())
    terms = _terms(
        bundle,
        unit_amount=unit_amount,
        extra_member_amount=extra_member_amount,
        extra_storage_mb_micros=extra_storage_mb_micros,
        usage=usage,
    )
    product = ensure_product(bundle)
    current = Price.objects.select_for_update().filter(product=product, currency=currency, is_active=True).first()
    if current is not None:
        if _same(current, terms):
            return current
        current.is_active = False
        current.save(update_fields={"is_active"})
    price = Price(product=product, currency=currency, interval="month", interval_count=1, **terms)
    price.save()
    return price


@transaction.atomic
def deactivate_package_price(*, actor: Any, bundle: Any, currency: str, expected_revision: int) -> None:
    """Stop selling ``bundle`` in ``currency``: new contracts are refused (``no_price``); contracted ones go on."""
    from skeleton.common.exceptions import ConcurrentUpdate

    from .models import Price
    from .platform import require_operator

    require_operator(actor)
    current = (
        Price.objects.select_for_update()
        .filter(product__bundle=bundle, currency=str(currency or "").upper(), is_active=True)
        .first()
    )
    if current is None:
        return
    if type(expected_revision) is not int or current.revision != expected_revision:
        raise ConcurrentUpdate("The price changed.")
    current.is_active = False
    current.save(update_fields={"is_active"})


SUBSCRIBERS_LIMIT = 200


def price_subscribers(*, actor: Any, bundle: Any, limit: int = SUBSCRIBERS_LIMIT) -> dict[Any, int] | None:
    """How many organizations hold each price version of ``bundle`` now (#1035): ``{price_id: count}``.

    Subscription items are rows of each organization, so the count opens the context of every
    organization that has the package (``platform:billing``, platform administrator only), one
    at a time. ``None`` when more than ``limit`` organizations have it: the page then leaves the
    column out instead of opening hundreds of contexts in one request.
    """
    from django.db.models import Q

    from skeleton.system.models import OrganizationAddon, OrganizationBundle

    from .engine import clock
    from .models import SubscriptionItem
    from .platform import _in_organization

    if bundle.kind == BASE:
        ids = set(OrganizationBundle.objects.filter(bundle=bundle).values_list("bundled_organization_id", flat=True))
    else:
        ids = set(OrganizationAddon.objects.filter(bundle=bundle).values_list("addon_organization_id", flat=True))
    if len(ids) > limit:
        return None
    now = clock()
    counts: dict[Any, int] = {}
    for organization_id in sorted(ids, key=str):
        with _in_organization(actor, organization_id):
            held = set(
                SubscriptionItem.objects.filter(
                    price__product__bundle=bundle, status__in=("active", "pending"), starts_at__lte=now
                )
                .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
                .values_list("price_id", flat=True)
            )
        for price_id in held:
            counts[price_id] = counts.get(price_id, 0) + 1
    return counts
