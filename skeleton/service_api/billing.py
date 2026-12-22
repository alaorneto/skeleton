"""Billing of the organization (#404): rights and quotas for apps, the account for its surfaces.

Apps read their organization's standing (``access_state``, ``entitlement``,
``storage_allowance``) and check their own plan limits (``check_quota``). The billing pages and
API of the core use the rest, which needs the ``billing.view`` or ``billing.manage`` capability.
The service stays usable while the organization's access is limited (``access_exempt``): it is
how the account is settled.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.core.exceptions import ValidationError

from .base import ServiceAPI, service_method
from .dto import Page, as_utc, paginate
from .errors import Conflict, Forbidden, InvalidInput, NotFound

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from django.contrib.auth.base_user import AbstractBaseUser


def register_quota_metric(code: str, counter: Callable[[Any], int], *, label: Any = "") -> None:
    """Declare a state metric a price can limit, from the ``ready()`` of an app (#542).

    ``code`` is ``<app_label>.<name>``; ``counter(organization_id)`` returns the current quantity.
    ``label`` (since 0.16.0) is the name the limit screens show; without it they show the app's
    name and the metric's. A thin public surface over the billing's registry: apps never import
    ``skeleton.billing``.
    """
    from skeleton.billing.quota import register_quota_metric as register

    register(code, counter, label=label)


@dataclass(frozen=True, slots=True)
class AccessState:
    level: str  # active, past_due, restricted or suspended.
    since: datetime | None


@dataclass(frozen=True, slots=True)
class StorageAllowance:
    quota_bytes: int | None  # None: unlimited.
    used_bytes: int
    overage: str  # block or bill.


@dataclass(frozen=True, slots=True)
class SubscriptionItemSummary:
    sysid: UUID
    product: str
    kind: str
    app_label: str
    quantity: int
    unit_amount: int
    status: str
    ends_at: datetime | None
    trial_end: datetime | None


@dataclass(frozen=True, slots=True)
class SubscriptionSummary:
    sysid: UUID
    status: str
    currency: str
    interval: str
    interval_count: int
    current_period_start: datetime
    current_period_end: datetime
    trial_end: datetime | None
    cancel_at_period_end: bool
    scheduled_price: UUID | None
    items: tuple[SubscriptionItemSummary, ...]


@dataclass(frozen=True, slots=True)
class InvoiceSummary:
    sysid: UUID
    number: str
    status: str
    currency: str
    total: int
    amount_paid: int
    issued_at: datetime
    due_at: datetime
    paid_at: datetime | None


@dataclass(frozen=True, slots=True)
class OverdueInvoice:
    """The oldest invoice past its due date and what is left to pay of it (#1489).

    ``amount_due`` is in minor units of the invoice's currency. ``read_only_at`` is when the
    organization becomes read only without the payment (the grace days, or the end of an extension
    of the platform); ``None`` once the access is already limited or a payment is still clearing
    (``payment_pending``).
    """

    invoice: InvoiceSummary
    amount_due: int
    read_only_at: datetime | None
    payment_pending: bool


@dataclass(frozen=True, slots=True)
class PackageOffer:
    """A package (#1040): what it brings and its monthly price in the organization's currency.

    ``kind`` is ``base`` or ``addon``. ``apps`` are app labels, including the members its suites
    bring; ``suites`` the ids of the installed suites it cites (#1142, since 0.21.0); ``included_members`` and
    ``included_storage_bytes`` are the allowance (an add-on's adds to the base package's; ``None``:
    the base package does not limit members / uses the instance default for storage, an add-on
    adds nothing). Prices are minor units (``extra_storage_mb_micros``: millionths of the minor
    unit per MB, 1 MB = 1_048_576 bytes); ``None`` without a price in the currency or with
    billing off, and ``extra_*`` ``None`` when the excess is not sold (the use stops at the
    allowance). A package the organization has carries the price it pays.
    ``effective_at`` is when a change to it would take effect, ``None`` for now: choosing this
    base package, contracting this add-on or, for an add-on the organization has, removing it.
    """

    code: str
    kind: str
    name: str
    description: str
    apps: tuple[str, ...]
    included_members: int | None
    included_storage_bytes: int | None
    currency: str | None
    unit_amount: int | None
    extra_member_amount: int | None
    extra_storage_mb_micros: int | None
    effective_at: datetime | None
    suites: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OrganizationPackages:
    """The organization's base package and add-ons (#1040), with what is scheduled.

    ``scheduled_base`` takes the place of ``base`` at ``scheduled_for``; ``addon_ends`` pairs the
    code of each add-on leaving with the instant it leaves.
    """

    base: PackageOffer | None
    addons: tuple[PackageOffer, ...]
    scheduled_base: PackageOffer | None
    scheduled_for: datetime | None
    addon_ends: tuple[tuple[str, datetime], ...]


@dataclass(frozen=True, slots=True)
class InvoicePreviewLine:
    kind: str  # subscription, proration, adjustment, overage or discount.
    description: str
    amount: int


@dataclass(frozen=True, slots=True)
class InvoicePreview:
    """The estimate of the next invoice (#1040): what the renewal at ``issue_at`` would charge if nothing changed.

    ``discount`` is positive and already taken from ``total``; ``estimated`` is always ``True``:
    the members, MB and usage above the allowance can still change until the period closes.
    """

    issue_at: datetime
    currency: str
    lines: tuple[InvoicePreviewLine, ...]
    subtotal: int
    discount: int
    tax: int
    total: int
    estimated: bool


@dataclass(frozen=True, slots=True)
class CheckoutLink:
    url: str


@dataclass(frozen=True, slots=True)
class ConsumptionMeter:
    """Members (``metric="members"``, in people) or storage (``"storage"``, in bytes) against the allowance (#1087).

    ``included_base`` is the base package's (``None``: it sets none, so the packages do not limit
    members or the instance default limits storage), ``included_addons`` what the add-ons add,
    ``contracted`` the quantity contracted (#1085) and ``included_total`` their sum (``None`` with
    ``included_base`` ``None``). ``used`` is now, ``peak`` the largest daily value of the period,
    ``excess`` the peak above the allowance and ``excess_amount`` what it adds to the next invoice so
    far (minor units). ``cap`` is the organization's cap on the excess (#1086, ``None``: none).
    ``unit_amount`` is the price of one member (minor units) or MB (millionths) above the
    allowance while it is billed (``None``: the use stops at the allowance);
    ``contract_unit_amount`` the monthly price of one contracted member or GB (``None``: the base
    package sells none). ``contracted_quantity`` is in members or GB and
    ``scheduled_quantity`` the smaller one that takes effect at the period end (``None``: none).
    """

    metric: str
    used: int
    peak: int
    included_base: int | None
    included_addons: int
    contracted: int
    included_total: int | None
    excess: int
    excess_amount: int
    cap: int | None
    unit_amount: int | None
    contract_unit_amount: int | None
    contracted_quantity: int
    scheduled_quantity: int | None


@dataclass(frozen=True, slots=True)
class Consumption:
    """What the organization consumes of its packages (#1087): the packages, members and storage.

    ``billing`` is whether billing is on; without it there are no prices, peaks nor changes.
    ``monthly_total`` is the fixed monthly amount (base package, add-ons and the quantities
    contracted, minor units; ``None`` without billing). ``period_end`` is when the next invoice is
    issued. ``revision`` is the subscription's, for ``set_overage_cap``; ``can_contract`` whether
    the base package sells members or storage to contract.
    """

    billing: bool
    currency: str | None
    packages: OrganizationPackages
    monthly_total: int | None
    members: ConsumptionMeter
    storage: ConsumptionMeter
    period_end: datetime | None
    revision: int | None
    can_contract: bool


def _require(actor: AbstractBaseUser, capability: str) -> None:
    from skeleton.access.capabilities import has_capability

    if not has_capability(actor, capability):  # type: ignore[arg-type]
        raise NotFound()


def _view(actor: AbstractBaseUser) -> None:
    from skeleton.access.capabilities import BILLING_VIEW

    _require(actor, BILLING_VIEW)


def _manage(actor: AbstractBaseUser) -> None:
    from skeleton.access.capabilities import BILLING_MANAGE

    _require(actor, BILLING_MANAGE)


def _invalid(error: ValidationError) -> InvalidInput:
    return InvalidInput(error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages})


def _summary(subscription: object) -> SubscriptionSummary:
    from skeleton.billing import engine

    items = engine.live_items(subscription, now=engine.clock(), statuses=("active", "pending"))
    return SubscriptionSummary(
        sysid=subscription.pk,  # type: ignore[attr-defined]
        status=subscription.status,  # type: ignore[attr-defined]
        currency=subscription.currency,  # type: ignore[attr-defined]
        interval=subscription.interval,  # type: ignore[attr-defined]
        interval_count=subscription.interval_count,  # type: ignore[attr-defined]
        current_period_start=as_utc(subscription.current_period_start),  # type: ignore[attr-defined]
        current_period_end=as_utc(subscription.current_period_end),  # type: ignore[attr-defined]
        trial_end=as_utc(subscription.trial_end) if subscription.trial_end else None,  # type: ignore[attr-defined]
        cancel_at_period_end=subscription.cancel_at_period_end,  # type: ignore[attr-defined]
        scheduled_price=subscription.scheduled_price_id,  # type: ignore[attr-defined]
        items=tuple(
            SubscriptionItemSummary(
                sysid=item.pk,
                product=item.price.product.name,
                kind=item.price.product.kind,
                app_label=item.app_label,
                quantity=item.quantity,
                unit_amount=item.price.unit_amount,
                status=item.status,
                ends_at=as_utc(item.ends_at) if item.ends_at else None,
                trial_end=as_utc(item.trial_end) if item.trial_end else None,
            )
            for item in items
        ),
    )


def _invoice(invoice: object) -> InvoiceSummary:
    return InvoiceSummary(
        sysid=invoice.pk,  # type: ignore[attr-defined]
        number=invoice.number,  # type: ignore[attr-defined]
        status=invoice.status,  # type: ignore[attr-defined]
        currency=invoice.currency,  # type: ignore[attr-defined]
        total=invoice.total,  # type: ignore[attr-defined]
        amount_paid=invoice.amount_paid,  # type: ignore[attr-defined]
        issued_at=as_utc(invoice.issued_at),  # type: ignore[attr-defined]
        due_at=as_utc(invoice.due_at),  # type: ignore[attr-defined]
        paid_at=as_utc(invoice.paid_at) if invoice.paid_at else None,  # type: ignore[attr-defined]
    )


def _account_currency() -> str:
    from skeleton.billing import engine

    account = engine.account()
    return account.currency if account is not None else engine.default_currency()


def _paid_prices() -> dict[Any, Any]:
    """The price each package of the organization is charged at now (its live items), by package id."""
    from skeleton.billing import engine

    subscription = engine.current_subscription()
    if subscription is None:
        return {}
    items = engine.live_items(subscription, now=engine.clock(), statuses=("active", "pending"))
    prices = {item.price.product.bundle_id: item.price for item in items if item.price.product.bundle_id}
    if subscription.scheduled_price_id is not None:
        scheduled = subscription.scheduled_price
        prices.setdefault(scheduled.product.bundle_id, scheduled)
    return prices


def _effective_at(bundle: Any, packages: Any, organization_id: Any) -> datetime | None:
    """When choosing ``bundle`` (base), contracting it (add-on) or removing it (an add-on it has) takes effect."""
    from skeleton.billing import engine
    from skeleton.common.packages import package_policy

    policy = package_policy()
    if policy is None:
        return None
    now = engine.clock()
    if bundle.kind == "base":
        current = packages.base
        if current is None or current.pk == bundle.pk:
            return None
        when = policy.change_effective_at(organization_id, old_bundle_id=current.pk, new_bundle_id=bundle.pk, now=now)
    elif any(addon.pk == bundle.pk for addon in packages.addons):
        when = packages.addon_ends.get(bundle.pk) or policy.removal_effective_at(
            organization_id, bundle_id=bundle.pk, now=now
        )
    else:
        return None
    return as_utc(when) if when is not None and when > now else None


def _offer(bundle: Any, *, price: Any, effective_at: datetime | None) -> PackageOffer:
    from skeleton.system.product_packages import bundle_apps

    return PackageOffer(
        code=bundle.code,
        kind=bundle.kind,
        name=bundle.label,
        description=bundle.description or "",
        apps=tuple(bundle_apps(bundle)),
        suites=tuple(item["suite_id"] for item in bundle.suites or []),
        included_members=bundle.included_members,
        included_storage_bytes=bundle.included_storage_bytes,
        currency=price.currency if price is not None else None,
        unit_amount=price.unit_amount if price is not None else None,
        extra_member_amount=price.extra_member_amount if price is not None else None,
        extra_storage_mb_micros=price.extra_storage_mb_micros if price is not None else None,
        effective_at=effective_at,
    )


class _Catalog:
    """The packages as the organization sees them: its own, with the price it pays, and the offered ones."""

    def __init__(self) -> None:
        from skeleton.billing import engine
        from skeleton.system.product_packages import organization_packages
        from skeleton.tenancy.context import current_context

        self.organization_id = current_context().organization_id
        self.packages = organization_packages(self.organization_id)
        self.billing = engine.billing_enabled()
        self.currency = _account_currency()
        self.paid = _paid_prices() if self.billing else {}

    def price(self, bundle: Any) -> Any:
        from skeleton.billing.packages import current_price

        if not self.billing:
            return None
        return self.paid.get(bundle.pk) or current_price(bundle, self.currency)

    def offer(self, bundle: Any) -> PackageOffer:
        return _offer(
            bundle, price=self.price(bundle), effective_at=_effective_at(bundle, self.packages, self.organization_id)
        )

    def owned_ids(self) -> set[Any]:
        found = {addon.pk for addon in self.packages.addons}
        for bundle in (self.packages.base, self.packages.scheduled_base):
            if bundle is not None:
                found.add(bundle.pk)
        return found

    def find(self, code: object, kind: str) -> Any:
        """The package ``code`` of ``kind`` the organization has, or an active offered one; ``NotFound`` otherwise."""
        from skeleton.system.models import AppBundle

        if not isinstance(code, str) or not code:
            raise NotFound()
        bundle = AppBundle.objects.filter(code=code, kind=kind).first()
        if bundle is None or not (bundle.pk in self.owned_ids() or (bundle.is_active and bundle.signup_visible)):
            raise NotFound()
        return bundle

    def current(self) -> OrganizationPackages:
        packages = self.packages
        codes = {addon.pk: addon.code for addon in packages.addons}
        return OrganizationPackages(
            base=self.offer(packages.base) if packages.base is not None else None,
            addons=tuple(self.offer(addon) for addon in packages.addons),
            scheduled_base=self.offer(packages.scheduled_base) if packages.scheduled_base is not None else None,
            scheduled_for=as_utc(packages.scheduled_for) if packages.scheduled_for else None,
            addon_ends=tuple(
                (codes[bundle_id], as_utc(when))
                for bundle_id, when in packages.addon_ends.items()
                if bundle_id in codes
            ),
        )


def _require_unrestricted() -> None:
    from skeleton.common.entitlements import AccessLevel, organization_access
    from skeleton.tenancy.context import current_context

    if organization_access(current_context().organization_id) in (  # type: ignore[arg-type]
        AccessLevel.RESTRICTED,
        AccessLevel.SUSPENDED,
    ):
        raise Conflict("organization_restricted")


def _organization() -> Any:
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Organization

    return Organization.objects.get(pk=current_context().organization_id)


def _preview(preview: Any) -> InvoicePreview:
    return InvoicePreview(
        issue_at=as_utc(preview.issue_at),
        currency=preview.currency,
        lines=tuple(
            InvoicePreviewLine(kind=line.kind, description=line.description, amount=line.amount)
            for line in preview.lines
        ),
        subtotal=preview.subtotal,
        discount=preview.discount,
        tax=preview.tax,
        total=preview.total,
        estimated=True,
    )


def _consumption() -> Consumption:
    """The organization of the context's consumption (#1087), reading only."""
    from skeleton.billing import engine
    from skeleton.billing.extras import period_use
    from skeleton.billing.models import AllowanceMetric, Subscription

    catalog = _Catalog()
    current = catalog.current()
    now = engine.clock()
    subscription = engine.current_subscription() if catalog.billing else None
    if subscription is not None and subscription.status == Subscription.Status.CANCELED:
        subscription = None
    members_use, storage_use = period_use(subscription, now=now)
    base_price = None
    items: dict[str, Any] = {}
    if subscription is not None:
        base_price = next(
            (item.price for item in engine.live_items(subscription, now=now) if item.price.product.kind == "base_plan"),
            None,
        )
        for metric in AllowanceMetric.values:
            items[metric] = engine.allowance_item(subscription, metric, at=now)

    def meter(metric: str, use: Any, base_value: Any, addon_values: list[Any], unit: int) -> ConsumptionMeter:
        item = items.get(metric)
        quantity = item.quantity if item is not None else 0
        contracted = quantity * unit
        addons = sum(value or 0 for value in addon_values)
        total = None if base_value is None else base_value + addons + contracted
        cap = None
        if subscription is not None:
            cap = subscription.members_overage_cap if metric == "members" else subscription.storage_overage_cap_bytes
        return ConsumptionMeter(
            metric=metric,
            used=use.used,
            peak=use.peak,
            included_base=base_value,
            included_addons=addons,
            contracted=contracted,
            included_total=total,
            excess=use.excess,
            excess_amount=use.amount,
            cap=cap,
            unit_amount=use.unit_amount,
            contract_unit_amount=engine.allowance_unit_amount(base_price, metric) if base_price is not None else None,
            contracted_quantity=quantity,
            scheduled_quantity=item.scheduled_quantity if item is not None else None,
        )

    base = current.base
    members = meter(
        "members",
        members_use,
        base.included_members if base is not None else None,
        [addon.included_members for addon in current.addons],
        1,
    )
    storage = meter(
        "storage",
        storage_use,
        base.included_storage_bytes if base is not None else None,
        [addon.included_storage_bytes for addon in current.addons],
        engine.GB,
    )
    monthly = None
    if catalog.billing:
        offers = [offer for offer in (base, *current.addons) if offer is not None]
        monthly = sum(offer.unit_amount or 0 for offer in offers)
        for item in items.values():
            if item is not None:
                monthly += engine.item_unit_amount(item) * item.quantity
    return Consumption(
        billing=catalog.billing,
        currency=catalog.currency if catalog.billing else None,
        packages=current,
        monthly_total=monthly,
        members=members,
        storage=storage,
        period_end=as_utc(subscription.current_period_end) if subscription is not None else None,
        revision=subscription.revision if subscription is not None else None,
        can_contract=bool(
            base_price is not None
            and (base_price.extra_member_amount is not None or base_price.extra_storage_mb_micros is not None)
        ),
    )


def _require_billing() -> None:
    from skeleton.billing import engine

    if not engine.billing_enabled():
        raise InvalidInput({"__all__": ["A cobrança não está ligada nesta instância."]})


class BillingService(ServiceAPI):
    """The organization's billing: standing and quotas for apps, the account for its pages."""

    access_exempt = True

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def access_state(self, *, actor: AbstractBaseUser | None) -> AccessState:
        """How far the organization's access goes, from its billing standing.

        Autorização: qualquer membro (e infraestrutura em ``system_context``).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        from skeleton.billing import engine
        from skeleton.common.entitlements import organization_access
        from skeleton.tenancy.context import current_context

        level = organization_access(current_context().organization_id)  # type: ignore[arg-type]
        account = engine.account()
        since = as_utc(account.access_state_since) if account is not None and level.value != "active" else None
        return AccessState(level=level.value, since=since)

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def entitlement(self, *, actor: AbstractBaseUser | None, app_label: str) -> bool:
        """Whether the organization may use ``app_label`` (an app without a price always may).

        Autorização: qualquer membro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from skeleton.common.entitlements import entitled_apps
        from skeleton.tenancy.context import current_context

        return entitled_apps(current_context().organization_id, [app_label])[app_label]  # type: ignore[arg-type]

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def storage_allowance(self, *, actor: AbstractBaseUser | None) -> StorageAllowance:
        """The storage quota in force and the bytes in use.

        Autorização: qualquer membro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from skeleton.files.quota import quota_for, usage_for
        from skeleton.tenancy.context import current_context

        organization_id = current_context().organization_id
        quota, _ = quota_for(organization_id)
        # The packages' allowance blocks above it; the MB above it are billed in #1037.
        return StorageAllowance(
            quota_bytes=quota,
            used_bytes=int(usage_for(organization_id).bytes_used),
            overage="block",
        )

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def check_quota(self, *, actor: AbstractBaseUser | None, metric: str, increment: int = 1) -> None:
        """Refuse ``increment`` more of ``metric`` above the organization's limit (plan, apps, instance default).

        Autorização: qualquer membro.
        Erros: ``Conflict("quota_exceeded")`` acima do limite;
        ``InvalidInput`` para métrica não registrada.
        Efeitos: nenhum.
        """
        from skeleton.billing.quota import check_quota
        from skeleton.common.exceptions import QuotaLimitExceeded

        if type(increment) is not int:
            raise InvalidInput({"increment": ("Use um inteiro.",)})
        try:
            check_quota(metric, increment=increment)
        except QuotaLimitExceeded:
            raise Conflict("quota_exceeded") from None
        except ValueError:
            raise InvalidInput({"metric": ("Métrica não registrada.",)}) from None

    @service_method(read_only=True, since="0.1.0")
    def subscription(self, *, actor: AbstractBaseUser) -> SubscriptionSummary | None:
        """The current subscription and its live items.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from skeleton.billing import engine

        _view(actor)
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=True, since="0.1.0")
    def list_invoices(
        self, *, actor: AbstractBaseUser, page_size: int = 20, cursor: str | None = None
    ) -> Page[InvoiceSummary]:
        """The organization's invoices, newest first.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from skeleton.billing.models import Invoice

        _view(actor)
        queryset = Invoice.objects.order_by("-number")
        return paginate(queryset, convert=_invoice, page_size=page_size, cursor=cursor, key=("-number",))

    @service_method(read_only=True, since="0.42.0")
    def overdue_invoice(self, *, actor: AbstractBaseUser) -> OverdueInvoice | None:
        """The oldest invoice past its due date (or given up on), with the day the access changes (#1489).

        ``None`` when nothing is overdue. Paying it, and every other overdue one, restores the access.
        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from django.db.models import Q

        from skeleton.billing import dunning, engine
        from skeleton.billing.models import Invoice

        _view(actor)
        account = engine.account()
        if account is None:
            return None
        now = engine.clock()
        invoice = (
            Invoice.objects.filter(
                Q(status=Invoice.Status.OPEN, due_at__lt=now) | Q(status=Invoice.Status.UNCOLLECTIBLE)
            )
            .order_by("due_at", "number")
            .first()
        )
        if invoice is None:
            return None
        when = dunning.read_only_at(account, invoice, now=now)
        return OverdueInvoice(
            invoice=_invoice(invoice),
            amount_due=max(invoice.total - invoice.amount_paid, 0),
            read_only_at=as_utc(when) if when is not None else None,
            payment_pending=dunning._pending_payment(invoice, now),
        )

    @service_method(read_only=True, since="0.14.0")
    def packages(self, *, actor: AbstractBaseUser) -> tuple[PackageOffer, ...]:
        """The packages the organization may choose: the offered ones (``signup_visible``) and the ones it has.

        Base packages first, then add-ons, in the platform's order. The price is the current one
        in the organization's currency, or the one it pays for a package it has.
        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from django.db.models import Q

        from skeleton.system.models import AppBundle

        _view(actor)
        catalog = _Catalog()
        bundles = AppBundle.objects.filter(Q(is_active=True, signup_visible=True) | Q(pk__in=catalog.owned_ids()))
        ordered = sorted(
            bundles, key=lambda bundle: (bundle.kind != "base", bundle.position, bundle.label, bundle.code)
        )
        return tuple(catalog.offer(bundle) for bundle in ordered)

    @service_method(read_only=True, since="0.14.0")
    def current_packages(self, *, actor: AbstractBaseUser) -> OrganizationPackages:
        """The organization's base package and add-ons, with the change and the removals scheduled.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        _view(actor)
        return _Catalog().current()

    @service_method(read_only=False, since="0.14.0")
    def change_base_package(
        self, *, actor: AbstractBaseUser, code: str, terms_version: str = ""
    ) -> OrganizationPackages:
        """Make ``code`` the organization's base package, now or at the end of the period.

        A package of a price greater or equal takes effect now and the next invoice charges the
        rest of the month (crediting the unused part of the old one); a cheaper one at the end of
        the period already paid; during the free period, now and free. The current base package
        again cancels a scheduled change. The apps follow the packages.
        Autorização: capacidade ``billing.manage``.
        Erros: ``NotFound`` (pacote inexistente, inativo, não oferecido ou add-on);
        ``InvalidInput`` (``no_price``, ``subscription_not_active``);
        ``Conflict("organization_restricted")`` com o acesso restrito ou suspenso.
        Efeitos: grava o pacote (ou o agendamento) e os itens da assinatura na transação do
        chamador, sem fatura avulsa; ``terms_version`` registra o aceite dos termos.
        """
        from skeleton.billing import engine
        from skeleton.system.product_packages import change_base

        _manage(actor)
        bundle = _Catalog().find(code, "base")
        _require_unrestricted()
        try:
            change_base(_organization(), bundle, now=engine.clock())
        except ValidationError as error:
            raise _invalid(error) from None
        if terms_version:
            engine.accept_terms(terms_version, create=False)
        return _Catalog().current()

    @service_method(read_only=False, since="0.14.0")
    def add_addon(self, *, actor: AbstractBaseUser, code: str, terms_version: str = "") -> OrganizationPackages:
        """Contract the add-on ``code`` now (or keep one whose removal is scheduled).

        Outside the free period the next invoice charges it from today to the end of the period.
        Autorização: capacidade ``billing.manage``.
        Erros: ``NotFound`` (add-on inexistente, inativo ou não oferecido); ``InvalidInput``
        (``already_contracted``, ``no_price``, ``subscription_not_active``);
        ``Conflict("organization_restricted")``.
        Efeitos: grava o add-on e o item da assinatura na transação do chamador; as apps dele
        entram; ``terms_version`` registra o aceite dos termos.
        """
        from skeleton.billing import engine
        from skeleton.system.product_packages import add_addon

        _manage(actor)
        bundle = _Catalog().find(code, "addon")
        _require_unrestricted()
        try:
            add_addon(_organization(), bundle, now=engine.clock())
        except ValidationError as error:
            raise _invalid(error) from None
        if terms_version:
            engine.accept_terms(terms_version, create=False)
        return _Catalog().current()

    @service_method(read_only=False, since="0.14.0")
    def remove_addon(self, *, actor: AbstractBaseUser, code: str) -> OrganizationPackages:
        """Remove the add-on ``code``: at the end of the period already paid, without refund (now while free).

        Autorização: capacidade ``billing.manage``.
        Erros: ``NotFound`` (add-on inexistente, ou que a organização não tem e não é oferecido);
        ``InvalidInput`` (``not_contracted``); ``Conflict("organization_restricted")``.
        Efeitos: agenda a saída (ou remove agora); as apps que nenhum outro pacote traz saem junto.
        """
        from skeleton.billing import engine
        from skeleton.system.product_packages import remove_addon

        _manage(actor)
        bundle = _Catalog().find(code, "addon")
        _require_unrestricted()
        try:
            remove_addon(_organization(), bundle, now=engine.clock())
        except ValidationError as error:
            raise _invalid(error) from None
        return _Catalog().current()

    @service_method(read_only=True, since="0.17.0")
    def consumption(self, *, actor: AbstractBaseUser) -> Consumption:
        """What the organization consumes of its packages: base package, add-ons, members and storage.

        With billing off it reads only the packages' allowance and the use of now, without prices.
        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        _view(actor)
        return _consumption()

    @service_method(read_only=False, since="0.17.0")
    def set_contracted_allowance(
        self, *, actor: AbstractBaseUser, metric: str, quantity: int, expected_quantity: int
    ) -> Consumption:
        """Contract ``quantity`` members or GB above the allowance (``metric`` ``members`` or ``storage``).

        More takes effect now (the next invoice charges the rest of the month and credits the part
        not used); less, or 0, at the end of the period already paid; during the free period, now and
        free. ``expected_quantity`` is the quantity the caller saw (the one in force, or the one
        already scheduled): another one is a concurrent change. The same quantity again changes nothing.
        Autorização: capacidade ``billing.manage``.
        Erros: ``InvalidInput`` (``no_extra_price``, quantidade fora de 0 a 100.000, métrica
        desconhecida, cobrança desligada, ``subscription_not_active``); ``Conflict("stale_revision")``
        para ``expected_quantity`` diferente; ``Conflict("organization_restricted")``.
        Efeitos: grava os itens da assinatura na transação do chamador, sem fatura avulsa.
        """
        from skeleton.billing import engine
        from skeleton.billing.models import AllowanceMetric

        _manage(actor)
        _require_billing()
        _require_unrestricted()
        if metric not in AllowanceMetric.values:
            raise InvalidInput({"metric": ["Escolha usuários ou espaço."]})
        subscription = engine.current_subscription(lock=True)
        if subscription is not None:
            item = engine.allowance_item(subscription, metric, at=engine.clock())
            seen = (
                0
                if item is None
                else (item.scheduled_quantity if item.scheduled_quantity is not None else item.quantity)
            )
            if seen != expected_quantity:
                raise Conflict("stale_revision")
        try:
            engine.set_allowance(metric, quantity, now=engine.clock())
        except ValidationError as error:
            raise _invalid(error) from None
        return _consumption()

    @service_method(read_only=False, since="0.17.0")
    def set_overage_cap(
        self, *, actor: AbstractBaseUser, members: int | None, storage_mb: int | None, expected_revision: int
    ) -> Consumption:
        """The most members and MB above the allowance the organization accepts to pay for (``None``: no cap).

        It only stops what comes next (a cap below the use of now removes nothing) and never
        loosens a limit or quota of the platform.
        Autorização: capacidade ``billing.manage``.
        Erros: ``InvalidInput`` (valor fora do intervalo, cobrança desligada, sem assinatura);
        ``Conflict("stale_revision")`` para revisão da assinatura diferente;
        ``Conflict("organization_restricted")``.
        Efeitos: grava a assinatura na transação do chamador.
        """
        from skeleton.billing import engine
        from skeleton.common.exceptions import ConcurrentUpdate

        _manage(actor)
        _require_billing()
        _require_unrestricted()
        try:
            engine.set_overage_cap(members=members, storage_mb=storage_mb, expected_revision=expected_revision)
        except ConcurrentUpdate:
            raise Conflict("stale_revision") from None
        except ValidationError as error:
            raise _invalid(error) from None
        return _consumption()

    @service_method(read_only=True, since="0.14.0")
    def next_invoice(self, *, actor: AbstractBaseUser) -> InvoicePreview | None:
        """The estimate of the invoice the next renewal issues, if nothing changes until then.

        ``None`` without a subscription, while the first invoice is unpaid, with a cancellation
        scheduled or when the renewal would charge nothing.
        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum (os meses dos vouchers não são consumidos).
        """
        from skeleton.billing import engine

        _view(actor)
        preview = engine.preview_renewal(now=engine.clock())
        return _preview(preview) if preview is not None else None

    @service_method(read_only=False, since="0.1.0")
    def cancel(self, *, actor: AbstractBaseUser, at_period_end: bool = True) -> SubscriptionSummary | None:
        """Cancel at the period end (at once during a trial); ``resume`` undoes it before the end.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput`` sem assinatura.
        Efeitos: nenhum dado apagado.
        """
        from skeleton.billing import engine

        _manage(actor)
        try:
            engine.cancel(at_period_end=at_period_end)
        except ValidationError as error:
            raise _invalid(error) from None
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def resume(self, *, actor: AbstractBaseUser) -> SubscriptionSummary | None:
        """Undo a cancellation scheduled for the period end.

        Autorização: ``billing.manage``.
        Erros: nenhum.
        Efeitos: a renovação volta a acontecer.
        """
        from skeleton.billing import engine

        _manage(actor)
        subscription = engine.resume()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def redeem_voucher(self, *, actor: AbstractBaseUser, code: str) -> SubscriptionSummary | None:
        """Redeem a voucher code for the subscription.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput`` (``invalid_voucher``,
        ``already_redeemed``, ``too_many_attempts``, ``no_subscription``).
        Efeitos: desconto nas próximas renovações ou trial estendido.
        """
        from skeleton.billing import engine, vouchers

        _manage(actor)
        try:
            vouchers.redeem(code, user=actor)
        except ValidationError as error:
            raise _invalid(error) from None
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def update_account(
        self,
        *,
        actor: AbstractBaseUser,
        legal_name: str,
        billing_email: str,
        tax_id: str,
        country: str,
    ) -> None:
        """Who pays: legal name, billing email, tax id and country.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput``.
        Efeitos: o provedor recebe os
        dados no próximo checkout.
        """
        from skeleton.billing import engine

        _manage(actor)
        account = engine.ensure_account()
        account = engine.account(lock=True)
        account.legal_name = legal_name.strip()[:200]
        account.billing_email = billing_email.strip()[:254]
        account.tax_id = tax_id.strip()[:32]
        account.country = country.strip().upper()[:2]
        try:
            account.save(update_fields={"legal_name", "billing_email", "tax_id", "country"})
        except ValidationError as error:
            raise _invalid(error) from None

    @service_method(read_only=False, since="0.1.0")
    def checkout(self, *, actor: AbstractBaseUser, invoice_id: UUID, return_url: str) -> CheckoutLink:
        """A hosted payment page for one open invoice of the organization.

        Autorização: ``billing.manage``.
        Erros: ``NotFound`` (fatura inexistente ou de outra
        organização); ``InvalidInput`` (fatura não aberta, ``return_url`` fora dos hosts
        permitidos, sem provedor).
        Efeitos: o provedor
        cria a página; o pagamento chega por webhook.
        """
        from skeleton.billing import payments
        from skeleton.billing.models import Invoice
        from skeleton.tenancy.context import current_context

        _manage(actor)
        _validate_return_url(return_url, organization_id=current_context().organization_id)
        invoice = Invoice.objects.filter(pk=invoice_id).select_related("account").first()
        if invoice is None:
            raise NotFound()
        try:
            attempt = payments.create_checkout(invoice, return_url=return_url)
        except ValidationError as error:
            raise _invalid(error) from None
        if not attempt.url:
            raise Forbidden()
        return CheckoutLink(url=attempt.url)

    # ------------------------------------------------------------------ usage meters (#523)

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def record_usage(
        self,
        *,
        actor: AbstractBaseUser | None,
        meter: str,
        idempotency_key: str,
        quantity: int = 1,
        occurred_at: datetime | None = None,
    ) -> UsageReceipt:
        """Count ``quantity`` of a usage meter in the current period.

        Use the business record's identifier as ``idempotency_key`` (never a phone, email or
        name), in the same transaction that enqueues the external effect.
        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``Conflict("quota_exceeded")`` acima do limite; ``Conflict("usage_voided")`` para
        chave anulada; ``Unavailable`` com a app desativada; ``InvalidInput``.
        Efeitos: grava o consumo e o contador na transação do chamador; cobrança desligada ou sem
        assinatura não grava nada (``metered=False``); a mesma chave devolve o primeiro recibo.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(
            lambda: _receipt(
                usage.record(meter, quantity=quantity, idempotency_key=idempotency_key, now=_moment(occurred_at))
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def void_usage(self, *, actor: AbstractBaseUser | None, meter: str, idempotency_key: str) -> UsageReceipt:
        """Give back a consumption of the open period (the effect failed for good after it was counted).

        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``NotFound`` para chave desconhecida; ``Conflict("usage_period_closed")`` para
        consumo de período fechado; ``Unavailable``; ``InvalidInput``.
        Efeitos: marca o consumo como anulado e devolve a unidade; anular de novo não muda nada.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(lambda: _receipt(usage.void(meter, idempotency_key=idempotency_key)))

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def check_usage(self, *, actor: AbstractBaseUser | None, meter: str, quantity: int = 1) -> UsageStatus:
        """Whether ``quantity`` more of a meter fits in the period, without recording it.

        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``Conflict("quota_exceeded")`` quando não cabe; ``Unavailable``; ``InvalidInput``.
        Efeitos: nenhum.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(lambda: _status(usage.check(meter, quantity=quantity)))

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def usage(self, *, actor: AbstractBaseUser | None) -> tuple[UsageStatus, ...]:
        """The period's use of every registered meter of an active app.

        Autorização: qualquer membro, ou ``system_context``.
        Erros: nenhum além do contrato do contexto.
        Efeitos: nenhum.
        """
        from skeleton.billing import usage

        return tuple(
            _status(usage.status(meter.code))
            for meter in usage.registered_usage_meters()
            if _app_enabled(meter.app_label)
        )


def register_usage_meter(code: str, *, label: object, unit_label: object) -> None:
    """Declare a usage meter from the ``ready()`` of an app (#522): ``code`` is ``<app_label>.<name>``.

    A meter counts what is spent within a billing period (messages sent, documents signed); prices
    give it an allowance and say whether the excess is blocked or billed. A thin public surface over
    the billing's registry: apps never import ``skeleton.billing``. ``ValueError`` for a code without
    the app prefix, already a quota metric, or registered with other labels.
    """
    from skeleton.billing.usage import register_usage_meter as register

    register(code, label=label, unit_label=unit_label)


def registered_usage_meters() -> tuple[tuple[str, str, str], ...]:
    """``(code, label, unit label)`` of every registered usage meter, by code (#522)."""
    from skeleton.billing.usage import registered_usage_meters as meters

    return tuple((meter.code, str(meter.label), str(meter.unit_label)) for meter in meters())


@dataclass(frozen=True, slots=True)
class UsageReceipt:
    """The outcome of recording or voiding a consumption (#523); ``limit`` ``None`` is no limit."""

    meter: str
    metered: bool  # False: billing off or no subscription, nothing recorded.
    created: bool  # False: the key was already recorded (or this was a void).
    used: int
    included: int
    limit: int | None
    overage: str  # block, bill or unlimited.


@dataclass(frozen=True, slots=True)
class UsageStatus:
    """A meter in the period a consumption now goes to (#523)."""

    meter: str
    label: str
    unit_label: str
    used: int
    included: int
    limit: int | None
    overage: str
    period_start: datetime | None
    period_end: datetime | None


def _receipt(receipt: Any) -> UsageReceipt:
    return UsageReceipt(
        receipt.meter,
        receipt.metered,
        receipt.created,
        receipt.used,
        receipt.included,
        receipt.limit,
        receipt.overage,
    )


def _status(found: Any) -> UsageStatus:
    from skeleton.billing.usage import get_meter

    meter = get_meter(found.meter)
    return UsageStatus(
        meter.code,
        str(meter.label),
        str(meter.unit_label),
        found.used,
        found.included,
        found.limit,
        found.overage,
        found.period_start,
        found.period_end,
    )


def _moment(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InvalidInput({"occurred_at": ("Use uma data e hora com fuso.",)})
    return value


def _app_enabled(app_label: str) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        return False
    return True


def _meter_app(meter: object) -> None:
    """The app of the meter's prefix must be enabled in the organization; unknown meters are ``InvalidInput``."""
    from skeleton.billing.usage import is_meter

    from .errors import Unavailable

    if not isinstance(meter, str) or not is_meter(meter):
        raise InvalidInput({"meter": ("Medidor não registrado.",)})
    if not _app_enabled(meter.split(".", 1)[0]):
        raise Unavailable()


def _allowed_return_hosts(organization_id: UUID | None) -> set[str]:
    from urllib.parse import urlsplit

    from django.conf import settings

    from skeleton.tenancy import site as org_site
    from skeleton.tenancy.site_domains import custom_hosts

    hosts: set[str] = set()
    public = (getattr(settings, "SKELETON_PUBLIC_URL", "") or "").strip()
    public_port = None
    if public:
        parsed = urlsplit(public)
        if parsed.netloc:
            hosts.add(parsed.netloc.lower())
        if parsed.hostname:
            hosts.add(parsed.hostname.lower())
        try:
            public_port = parsed.port
        except ValueError:
            public_port = None
    raw_allowed = getattr(settings, "ALLOWED_HOSTS", ())
    static_hosts = (
        list.__iter__(raw_allowed) if isinstance(raw_allowed, org_site.SiteAllowedHosts) else iter(raw_allowed)
    )
    for host in static_hosts:
        if isinstance(host, str) and host and host != "*" and not host.startswith(".") and "*" not in host:
            hosts.add(host.lower())
    if organization_id is not None:
        base = org_site.base_domain()
        site = org_site.site_of(organization_id)
        if site is not None and base:
            origin = org_site.organization_origin(site.slug)
            if origin:
                parsed = urlsplit(origin)
                if parsed.netloc:
                    hosts.add(parsed.netloc.lower())
                if parsed.hostname:
                    hosts.add(parsed.hostname.lower())
        for domain, owner_org_id in custom_hosts().items():
            if owner_org_id == organization_id and domain:
                lowered = domain.lower()
                hosts.add(lowered)
                if public_port:
                    hosts.add(f"{lowered}:{public_port}")
    return hosts


def _validate_return_url(return_url: str, *, organization_id: UUID | None) -> None:
    from django.conf import settings
    from django.utils.http import url_has_allowed_host_and_scheme

    from skeleton.common.links import absolute_url_parts

    parts = absolute_url_parts(return_url)
    if parts is None or parts.scheme not in ("https", "http"):
        raise InvalidInput({"return_url": ("Use uma URL absoluta de um host permitido.",)})
    allowed = _allowed_return_hosts(organization_id)
    if not url_has_allowed_host_and_scheme(return_url, allowed_hosts=allowed, require_https=not settings.DEBUG):
        raise InvalidInput({"return_url": ("Use uma URL absoluta de um host permitido.",)})


def _usage_call(function: Callable[[], Any]) -> Any:
    from skeleton.billing import usage
    from skeleton.common.exceptions import QuotaLimitExceeded

    try:
        return function()
    except QuotaLimitExceeded:
        raise Conflict("quota_exceeded") from None
    except usage.UsageVoided:
        raise Conflict("usage_voided") from None
    except usage.UsagePeriodClosed:
        raise Conflict("usage_period_closed") from None
    except usage.UsageNotFound:
        raise NotFound() from None
    except ValidationError as error:
        raise InvalidInput(
            error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
        ) from None
