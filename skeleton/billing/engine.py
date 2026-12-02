"""Subscription engine (#396): start, change, renew and settle, in the current organization.

Every function runs in the context of one organization (a tenant context for a person, a
``system_context`` for jobs) inside the caller's transaction, and takes ``now`` so tests and
jobs decide the clock. The engine never calls a payment provider: it issues invoices, and a
paid invoice (zero-total, settled by a provider in #400 or registered offline) is settled.
Rights are what the entitlement policy reads (``entitlements.py``): the live active items.

The items are the prices of the organization's packages (#1034): the base package's price
(``base_plan``) and one item per add-on (``addon``), always with quantity 1. The package policy
(``package_policy.py``) starts, ends and schedules them when the packages change. Every change
is charged on the next invoice (#1036): there is no invoice in the middle of the month.

- **Start:** the first price starts the subscription and fixes its currency and cycle. The
  first ``SKELETON_BILLING_FREE_MONTHS`` months are free (``trialing``, once per organization,
  ending on the same day of the month, which becomes the billing day); without them it starts
  ``incomplete`` with an invoice of the first period, its item ``pending`` until it is paid.
- **Add an add-on, upgrade the base package** (``add_addon``, ``switch_base``): the item is
  active at once; the renewal charges the rest of the month and credits the unused part of the
  package an upgrade replaced. During the free period it is free.
- **Remove an add-on, downgrade the base package:** at the end of the period (the policy
  schedules ``ends_at`` and ``scheduled_price``), without refund.
- **Incomplete:** a subscription whose first invoice is unpaid does not renew and refuses
  changes; paying it late restarts the period at the payment.
- **Opening** (``opening_invoice``, the signup, #1039): inside the block a subscription started
  without free months waits for its first invoice, add-ons and a base change join it as
  ``pending`` items, and the block's end issues one invoice with all of them and the discount of
  a voucher redeemed inside (the opening sources).
- **Renew** (``renew_due``, lines by ``renewal_lines``): on the period end the items are
  charged in advance for the month that starts (proportionally to a full month when the
  platform changed the billing day, a transition period) and the month that closes is
  reconciled (``reconcile.py``), together with the lines other modules contribute (usage,
  discounts). A live item of the catalog before #1034 (a product without a package) ends at
  the renewal, unbilled.

Items ``pending`` and the activation by payment only remain for rows written before #1036 and
for the first invoice of a subscription without free months.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.common import money
from skeleton.tenancy.context import current_context, request_cache

from .periods import cycle_basis_end, cycle_months, period_end, require_aware, seconds_between

logger = logging.getLogger("skeleton.billing")
MEMO_KEY = "sk_billing.summary"


@dataclass
class LineDraft:
    """An invoice line before the invoice exists."""

    kind: str
    description: str
    amount: int
    unit_amount: int
    quantity: int = 1
    price: Any = None
    app_label: str = ""
    period_start: datetime | None = None
    period_end: datetime | None = None
    item: Any = None
    metric: str = ""  # The usage meter of an overage line (#524).
    # What produced the line (a voucher redemption), for the after-renewal callbacks; never stored.
    source: Any = None


# Contributions to a renewal invoice: (subscription, closing period start, closing period end,
# lines so far, now) -> extra lines. Registered in code by the usage (#524) and voucher (#397)
# modules. A source only reads: ``renewal_lines`` also serves an estimate that writes nothing;
# what a renewal consumes (a voucher's cycles) is written by an after-renewal callback.
LineSource = Callable[[Any, datetime, datetime, list[LineDraft], datetime], list[LineDraft]]
_line_sources: list[tuple[int, LineSource]] = []
# Called after a renewal issued its invoice: (subscription, lines, now). The voucher module registers one.
_after_renewal: list[Callable[[Any, list[LineDraft], datetime], None]] = []


def register_after_renewal(callback: Callable[[Any, list[LineDraft], datetime], None]) -> None:
    if callback not in _after_renewal:
        _after_renewal.append(callback)


# Called after a payment settled an invoice: (account, now). The dunning module (#399) registers one.
_after_settlement: list[Callable[[Any, datetime], None]] = []


# Contributions to the opening invoice (``opening_invoice``): the voucher module registers its discounts.
_opening_sources: list[LineSource] = []


def register_line_source(source: LineSource, *, order: int = 100, opening: bool = False) -> None:
    """Add ``source`` to every renewal invoice; lower ``order`` runs first (discounts run last).

    ``opening`` also adds it to the opening invoice of a signup (#1039), after the packages; it is
    called with an empty closing period (``start`` twice).
    """
    if opening and source not in _opening_sources:
        _opening_sources.append(source)
    if any(existing is source for _, existing in _line_sources):
        return
    _line_sources.append((order, source))
    _line_sources.sort(key=lambda entry: entry[0])


# Called after an invoice was issued: (invoice). The notices module (#399) registers one.
_after_issue: list[Callable[[Any], None]] = []


def register_after_issue(callback: Callable[[Any], None]) -> None:
    if callback not in _after_issue:
        _after_issue.append(callback)


# Called after an invoice was paid: (invoice). The notices module (#399) registers one.
_after_payment: list[Callable[[Any], None]] = []


def register_after_payment(callback: Callable[[Any], None]) -> None:
    if callback not in _after_payment:
        _after_payment.append(callback)


def register_after_settlement(callback: Callable[[Any, datetime], None]) -> None:
    if callback not in _after_settlement:
        _after_settlement.append(callback)


def billing_enabled() -> bool:
    return bool(getattr(settings, "SKELETON_BILLING_ENABLED", False))


def default_currency() -> str:
    return money.validate_currency(getattr(settings, "SKELETON_BILLING_DEFAULT_CURRENCY", "BRL"))


def payment_terms_days() -> int:
    return int(getattr(settings, "SKELETON_BILLING_PAYMENT_TERMS_DAYS", 7))


MAX_FREE_MONTHS = 12


def free_months() -> int:
    """Months free at the start of an organization's first subscription (``SKELETON_BILLING_FREE_MONTHS``, 0-12)."""
    value = int(getattr(settings, "SKELETON_BILLING_FREE_MONTHS", 1))
    return min(max(value, 0), MAX_FREE_MONTHS)


def forget() -> None:
    """Drop the memoized rights of this request after a billing write."""
    from skeleton.system.applications import forget_application_states

    cache = request_cache()
    if cache is not None:
        for key in [key for key in cache if isinstance(key, tuple) and key[:1] == (MEMO_KEY,)]:
            del cache[key]
    forget_application_states(everywhere=True)


def clock() -> datetime:
    """The billing clock: the time rights and renewals are judged at (tests replace it)."""
    return timezone.now()


def _now(now: datetime | None) -> datetime:
    return require_aware(now or clock())


def _organization_id() -> Any:
    organization_id = current_context().organization_id
    if organization_id is None:
        from skeleton.common.exceptions import MissingTenantContext

        raise MissingTenantContext("Billing works on one organization.")
    return organization_id


def _invalid(field: str, message: str, code: str) -> ValidationError:
    return ValidationError({field: ValidationError(message, code=code)})


class SubscriptionNotActive(ValidationError):
    """Raised when an incomplete subscription cannot accept item or plan changes (#883)."""


# Inside ``opening_invoice``: the first invoice waits for the end of the block (#1039).
_opening: ContextVar[bool] = ContextVar("skeleton_billing_opening", default=False)


def _opening_pending(subscription: Any) -> bool:
    """Whether ``subscription`` is incomplete without its first invoice yet, inside ``opening_invoice``."""
    from .models import Subscription

    return (
        _opening.get() and subscription.status == Subscription.Status.INCOMPLETE and not subscription.invoices.exists()
    )


def _require_active(subscription: Any) -> None:
    from .models import Subscription

    if subscription.status == Subscription.Status.INCOMPLETE and not _opening_pending(subscription):
        raise SubscriptionNotActive(
            {
                "subscription": ValidationError(
                    gettext("A assinatura inicial precisa estar paga antes de alterar itens ou plano."),
                    code="subscription_not_active",
                )
            }
        )


def _publish(code: str, record: Any, data: dict[str, Any]) -> None:
    from skeleton.events.services import publish_event

    publish_event(code, record=record, data=data)


# Accounts and lookups ----------------------------------------------------------------------


def account(*, lock: bool = False) -> Any:
    from .models import BillingAccount

    queryset = BillingAccount.objects.all()
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()


def ensure_account(*, currency: str | None = None) -> Any:
    """The organization's billing account, created on first use (serialized on the organization)."""
    from skeleton.access.services import organization_lock

    from .models import BillingAccount

    existing = account(lock=True)
    if existing is not None:
        return existing
    with organization_lock() as organization:
        existing = account(lock=True)
        if existing is None:
            existing = BillingAccount(organization=organization, currency=currency or default_currency())
            existing.save()
    return existing


def current_subscription(*, lock: bool = False) -> Any:
    from .models import Subscription

    queryset = Subscription.objects.exclude(status=Subscription.Status.CANCELED)
    if lock:
        queryset = queryset.select_for_update()
    return queryset.first()


def default_price(currency: str) -> Any:
    """The current price of the default base package (``AppBundle.is_default``) in ``currency``, or ``None``."""
    from skeleton.system.models import AppBundle

    from .packages import current_price

    bundle = AppBundle.objects.filter(kind="base", is_default=True, is_active=True).first()
    return current_price(bundle, currency) if bundle is not None else None


def trial_used() -> bool:
    """Whether the organization ever had a subscription (even canceled): the free period is once."""
    from .models import Subscription

    return Subscription.all_objects.filter(organization_id=_organization_id()).exists()


def has_payment_method(billing_account: Any) -> bool:
    """Whether a reusable payment method is on file; providers fill it in #400."""
    return bool(getattr(billing_account, "payment_method_ref", ""))


def live_items(
    subscription: Any, *, now: datetime, statuses: tuple[str, ...] = ("active",), allowance: bool = False
) -> list[Any]:
    """Items in ``statuses`` that started and did not end at ``now``.

    The packages' items only: an item of a contracted quantity (#1085) carries the base package's
    price too, so it joins only with ``allowance`` (what charges or counts it asks for it).
    """
    from django.db.models import Q

    items = subscription.items.filter(status__in=statuses, starts_at__lte=now).filter(
        Q(ends_at__isnull=True) | Q(ends_at__gt=now)
    )
    if not allowance:
        items = items.filter(allowance_metric="")
    return list(items.select_related("price", "price__product").order_by("created_at", "sysid"))


# Contracted quantities (#1085) -------------------------------------------------------------------

MB_PER_GB = 1024
GB = MB_PER_GB * 1_048_576
MAX_ALLOWANCE_QUANTITY = 100_000


def allowance_unit_amount(price: Any, metric: str) -> int | None:
    """The monthly price of one contracted member or GB at the base ``price``; ``None``: not sold.

    A member costs ``extra_member_amount``; a GB, 1024 MB at ``extra_storage_mb_micros`` (half-up
    to the minor unit, never ``float``).
    """
    from .models import AllowanceMetric

    if metric == AllowanceMetric.MEMBERS:
        return price.extra_member_amount
    if metric == AllowanceMetric.STORAGE:
        micros = price.extra_storage_mb_micros
        return None if micros is None else money.scale(MB_PER_GB, micros, money.MICROS)
    return None


def item_unit_amount(item: Any, price: Any = None) -> int:
    """What one unit of ``item`` costs in a full period: the price, or the contracted member or GB."""
    price = price if price is not None else item.price
    metric = getattr(item, "allowance_metric", "") if item is not None else ""
    if not metric:
        return price.unit_amount
    return allowance_unit_amount(price, metric) or 0


def item_name(item: Any, price: Any, quantity: int | None = None) -> str:
    """The line's name: the package, or "Usuários contratados: 5 × R$ 15,00"."""
    from .models import AllowanceMetric

    metric = getattr(item, "allowance_metric", "") if item is not None else ""
    if not metric:
        return price.product.name
    count = item.quantity if quantity is None else quantity
    unit = money.format_localized(allowance_unit_amount(price, metric) or 0, price.currency)
    if metric == AllowanceMetric.MEMBERS:
        return gettext("Usuários contratados: %(n)s × %(price)s") % {"n": count, "price": f"{price.currency} {unit}"}
    return gettext("Espaço contratado: %(n)s GB × %(price)s") % {"n": count, "price": f"{price.currency} {unit}"}


def contracted(subscription: Any, *, at: datetime) -> dict[str, int]:
    """The members and GB contracted at ``at`` (``{"members": n, "storage": n}``); zeros without a subscription."""
    from .models import AllowanceMetric

    found = {AllowanceMetric.MEMBERS.value: 0, AllowanceMetric.STORAGE.value: 0}
    if subscription is None:
        return found
    for item in live_items(subscription, now=at, allowance=True):
        if item.allowance_metric:
            found[item.allowance_metric] = item.quantity
    return found


def allowance_item(subscription: Any, metric: str, *, at: datetime) -> Any:
    """The live item of ``metric`` at ``at``, or ``None``."""
    return next(
        (item for item in live_items(subscription, now=at, allowance=True) if item.allowance_metric == metric),
        None,
    )


def _roll_allowance(subscription: Any, *, at: datetime, price: Any = None, apply_schedule: bool) -> None:
    """Move the contracted quantities at ``at``: to ``price`` (a new base package) and/or their scheduled quantity.

    ``apply_schedule`` (the renewal): a scheduled smaller quantity takes effect. Otherwise (a base
    change in the period) the quantity and its schedule go on at the new price. A new base that
    sells no extra ends them.
    """
    from .models import SubscriptionItem

    for item in live_items(subscription, now=at, statuses=("active",), allowance=True):
        if not item.allowance_metric:
            continue
        new_price = price if price is not None else item.price
        quantity = item.scheduled_quantity if apply_schedule and item.scheduled_quantity is not None else item.quantity
        if (
            new_price.pk == item.price_id
            and quantity == item.quantity
            and not (apply_schedule and item.scheduled_quantity is not None)
        ):
            continue
        _end_item(item, at=at)
        if quantity <= 0 or allowance_unit_amount(new_price, item.allowance_metric) is None:
            continue
        SubscriptionItem(
            organization_id=subscription.organization_id,
            subscription=subscription,
            price=new_price,
            quantity=quantity,
            status=SubscriptionItem.Status.ACTIVE,
            starts_at=at,
            trial_end=item.trial_end if item.trial_end and item.trial_end > at else None,
            replaces=item,
            allowance_metric=item.allowance_metric,
            scheduled_quantity=None if apply_schedule else item.scheduled_quantity,
        ).save()


MAX_MEMBERS_CAP = 1_000_000
MAX_STORAGE_CAP_MB = 1_000_000_000


def set_overage_cap(*, members: int | None, storage_mb: int | None, expected_revision: int) -> Any:
    """The most members and MB above the allowance the organization accepts to pay for (#1086).

    ``None`` is no cap. Stored in members and bytes on the subscription with its revision (CAS:
    ``ConcurrentUpdate`` for a stale one). It only stops what comes next: a cap below the use of
    now removes nothing. The platform's ``StorageQuota`` and fixed limits keep their say.
    """
    from skeleton.common.exceptions import ConcurrentUpdate

    for field, value, ceiling in (
        ("members", members, MAX_MEMBERS_CAP),
        ("storage_mb", storage_mb, MAX_STORAGE_CAP_MB),
    ):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= ceiling:
            raise _invalid(field, gettext("Informe um número inteiro de 0 a %(max)s.") % {"max": ceiling}, "invalid")
    subscription = current_subscription(lock=True)
    if subscription is None:
        raise _invalid("subscription", gettext("Não há assinatura ativa."), "no_subscription")
    if subscription.revision != expected_revision:
        raise ConcurrentUpdate("The subscription changed.")
    storage = None if storage_mb is None else storage_mb * 1_048_576
    if (subscription.members_overage_cap, subscription.storage_overage_cap_bytes) == (members, storage):
        return subscription
    subscription.members_overage_cap = members
    subscription.storage_overage_cap_bytes = storage
    subscription.save(update_fields={"members_overage_cap", "storage_overage_cap_bytes", "updated_at"})
    forget()
    _subscription_changed(subscription)
    return subscription


def set_allowance(metric: str, quantity: int, *, now: datetime | None = None) -> Any:
    """Contract ``quantity`` members or GB above the packages' allowance (#1085); returns the subscription.

    At the base package's extra price (``allowance_unit_amount``); refused with ``no_extra_price``
    when it sells none. More takes effect now (the next renewal charges the rest of the month and
    credits the part of the old quantity not used); less, or none, at the end of the period already
    paid (``scheduled_quantity``); while free (``trialing``) everything takes effect now. The
    quantity in force (or already scheduled) again changes nothing.
    """
    from .models import AllowanceMetric, Subscription, SubscriptionItem

    now = _now(now)
    if metric not in AllowanceMetric.values:
        raise _invalid("metric", gettext("Escolha usuários ou espaço."), "invalid")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 0 <= quantity <= MAX_ALLOWANCE_QUANTITY:
        raise _invalid(
            "quantity",
            gettext("Informe um número inteiro de 0 a %(max)s.") % {"max": MAX_ALLOWANCE_QUANTITY},
            "invalid",
        )
    subscription = current_subscription(lock=True)
    if subscription is None:
        raise _invalid("subscription", gettext("Não há assinatura ativa."), "no_subscription")
    _require_active(subscription)
    base = _base_items(subscription, now=now)
    price = next((item.price for item in base if item.status == SubscriptionItem.Status.ACTIVE), None)
    if price is None or allowance_unit_amount(price, metric) is None:
        raise _invalid("quantity", gettext("O pacote base não vende usuários ou espaço adicionais."), "no_extra_price")
    current = allowance_item(subscription, metric, at=now)
    in_force = current.quantity if current is not None else 0
    target = current.scheduled_quantity if current is not None and current.scheduled_quantity is not None else in_force
    if quantity == target:
        return subscription
    trialing = subscription.status == Subscription.Status.TRIALING
    if quantity == in_force:
        # Back to the quantity in force: the scheduled reduction is dropped.
        current.scheduled_quantity = None
        current.save(update_fields={"scheduled_quantity"})
    elif quantity < in_force and not trialing:
        current.scheduled_quantity = quantity
        current.save(update_fields={"scheduled_quantity"})
    else:
        if current is not None:
            _end_item(current, at=now)
        if quantity > 0:
            SubscriptionItem(
                organization_id=subscription.organization_id,
                subscription=subscription,
                price=price,
                quantity=quantity,
                status=SubscriptionItem.Status.ACTIVE,
                starts_at=now,
                trial_end=subscription.trial_end if trialing else None,
                replaces=current,
                allowance_metric=metric,
            ).save()
    forget()
    _subscription_changed(subscription)
    return subscription


def period_items(subscription: Any, *, start: datetime, end: datetime) -> list[Any]:
    """Items that held rights during ``[start, end)`` regardless of current status (#882).

    Includes items ended at the close of ``[start, end)`` (scheduled removals, scheduled
    downgrades) and items added mid-period. Excludes unpaid ``pending`` items, items whose
    invoices were voided before payment (without trial), and items superseded mid-period by a
    replacement item in the same closing period.
    """
    from django.db.models import Q

    from .models import SubscriptionItem

    candidates = list(
        subscription.items.filter(
            status__in=(SubscriptionItem.Status.ACTIVE, SubscriptionItem.Status.ENDED),
            starts_at__lt=end,
        )
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=start))
        .select_related("price", "price__product")
        .order_by("created_at", "sysid")
    )
    if not candidates:
        return []
    void_only = _void_only(candidates)
    kept = [item for item in candidates if item.pk not in void_only]
    replaced_ids = {item.replaces_id for item in kept if item.replaces_id}
    return [item for item in kept if item.pk not in replaced_ids]


def _void_only(items: list[Any]) -> set[Any]:
    """Ended items (no trial) whose every invoice was voided before payment: they never held a right.

    Only rows before #1036 (an unpaid ``pending`` item) can be like that.
    """
    from .models import Invoice, InvoiceLine, SubscriptionItem

    ended_no_trial = [
        item.pk for item in items if item.status == SubscriptionItem.Status.ENDED and item.trial_end is None
    ]
    if not ended_no_trial:
        return set()
    paid_ids = set(
        InvoiceLine.objects.filter(
            subscription_item_id__in=ended_no_trial,
            invoice__status=Invoice.Status.PAID,
        ).values_list("subscription_item_id", flat=True)
    )
    void_ids = set(
        InvoiceLine.objects.filter(
            subscription_item_id__in=ended_no_trial,
            invoice__status=Invoice.Status.VOID,
        ).values_list("subscription_item_id", flat=True)
    )
    return void_ids - paid_ids


# Invoices -----------------------------------------------------------------------------------


def issue_invoice(
    billing_account: Any,
    subscription: Any,
    lines: list[LineDraft],
    *,
    now: datetime,
    period: tuple[datetime, datetime] | None = None,
    due_at: datetime | None = None,
) -> Any:
    """Number and write an invoice with its lines; a zero total is paid at once."""
    from .models import Invoice, InvoiceLine
    from .numbering import next_invoice_number
    from .tax import tax_calculator

    currency = subscription.currency if subscription is not None else billing_account.currency
    charges = sum(line.amount for line in lines if line.kind != InvoiceLine.Kind.DISCOUNT)
    discounts = -sum(line.amount for line in lines if line.kind == InvoiceLine.Kind.DISCOUNT)
    if charges < 0 or discounts < 0:
        raise ValueError("An invoice cannot owe the organization money.")
    discount_total = min(discounts, charges)
    tax_total = int(tax_calculator().tax(account=billing_account, currency=currency, lines=lines))
    if tax_total < 0:
        raise ValueError("Tax cannot be negative.")
    invoice = Invoice(
        organization_id=billing_account.organization_id,
        account=billing_account,
        subscription=subscription,
        number=next_invoice_number(at=now),
        currency=currency,
        subtotal=charges,
        discount_total=discount_total,
        tax_total=tax_total,
        total=charges - discount_total + tax_total,
        period_start=period[0] if period else None,
        period_end=period[1] if period else None,
        issued_at=now,
        due_at=due_at or now + timedelta(days=payment_terms_days()),
    )
    invoice.save()
    for line in lines:
        InvoiceLine(
            organization_id=billing_account.organization_id,
            invoice=invoice,
            kind=line.kind,
            description=line.description[:300],
            price=line.price,
            subscription_item=line.item,
            app_label=line.app_label,
            quantity=line.quantity,
            unit_amount=line.unit_amount,
            amount=line.amount,
            period_start=line.period_start,
            period_end=line.period_end,
            metric=line.metric,
        ).save()
    _publish(
        "billing.invoice_finalized",
        invoice,
        {"number": invoice.number, "status": invoice.status, "currency": currency, "total": invoice.total},
    )
    for callback in _after_issue:
        callback(invoice)
    if invoice.total == 0:
        invoice = settle_invoice(invoice, now=now)  # The caller gets the invoice as it is now: paid.
    return invoice


def settle_invoice(invoice: Any, *, now: datetime | None = None) -> Any:
    """Mark ``invoice`` paid and turn the items it charged into rights; idempotent."""
    from .models import Invoice, InvoiceLine, Subscription, SubscriptionItem

    now = _now(now)
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == Invoice.Status.PAID:
        return invoice
    # An uncollectible invoice can still be paid (offline, by the platform): it clears the debt.
    if invoice.status not in (Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE):
        raise _invalid("invoice", gettext("Só uma fatura em aberto pode ser paga."), "invoice_not_open")
    invoice.status, invoice.amount_paid, invoice.paid_at = Invoice.Status.PAID, invoice.total, now
    invoice.next_attempt_at = None
    invoice.save(update_fields={"status", "amount_paid", "paid_at", "next_attempt_at"})
    for line in invoice.lines.filter(subscription_item__isnull=False).select_related("subscription_item"):
        item = SubscriptionItem.objects.select_for_update().get(pk=line.subscription_item_id)
        if item.status != SubscriptionItem.Status.PENDING:
            continue
        item.status = SubscriptionItem.Status.ACTIVE
        item.save(update_fields={"status"})
        if item.replaces_id:
            _end_item(SubscriptionItem.objects.select_for_update().get(pk=item.replaces_id), at=now)
    subscription = invoice.subscription
    if subscription is not None:
        subscription = Subscription.objects.select_for_update().get(pk=subscription.pk)
        if (
            subscription.status == Subscription.Status.INCOMPLETE
            and invoice.lines.filter(kind=InvoiceLine.Kind.SUBSCRIPTION).exists()
            and not subscription.invoices.filter(
                status__in=(Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE)
            ).exists()
        ):
            subscription.status = Subscription.Status.ACTIVE
            fields = {"status"}
            if now > subscription.current_period_start:
                # A late first payment starts the paid period now: no charge for months without access.
                subscription.billing_anchor_day = now.day
                subscription.current_period_start = now
                subscription.current_period_end = period_end(
                    now, interval=subscription.interval, interval_count=subscription.interval_count, anchor_day=now.day
                )
                fields |= {"billing_anchor_day", "current_period_start", "current_period_end"}
            subscription.save(update_fields=fields)
            _subscription_changed(subscription)
    _publish(
        "billing.invoice_paid",
        invoice,
        {"number": invoice.number, "status": invoice.status, "currency": invoice.currency, "total": invoice.total},
    )
    forget()
    for callback in _after_settlement:
        callback(invoice.account, now)
    for paid in _after_payment:
        paid(invoice)
    return invoice


def void_invoice(invoice: Any, *, now: datetime | None = None) -> Any:
    """Cancel an open invoice; the pending items it charged end without rights."""
    from .models import Invoice, SubscriptionItem

    now = _now(now)
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == Invoice.Status.VOID:
        return invoice
    if invoice.status != Invoice.Status.OPEN:
        raise _invalid("invoice", gettext("Só uma fatura em aberto pode ser anulada."), "invoice_not_open")
    invoice.status, invoice.voided_at = Invoice.Status.VOID, now
    invoice.save(update_fields={"status", "voided_at"})
    for line in invoice.lines.filter(subscription_item__isnull=False):
        item = SubscriptionItem.objects.select_for_update().get(pk=line.subscription_item_id)
        if item.status == SubscriptionItem.Status.PENDING:
            _end_item(item, at=now)
    forget()
    return invoice


# Subscriptions and items ----------------------------------------------------------------------


def _subscription_changed(subscription: Any) -> None:
    _publish("billing.subscription_changed", subscription, {"status": subscription.status})


def _end_item(item: Any, *, at: datetime) -> None:
    from .models import SubscriptionItem

    item.status = SubscriptionItem.Status.ENDED
    item.ends_at = max(at, item.starts_at)
    item.save(update_fields={"status", "ends_at"})


def _require_price(price: Any) -> None:
    if not price.is_active or price.deleted_at is not None or price.product.deleted_at is not None:
        raise _invalid("price", gettext("Este preço não está mais à venda."), "price_inactive")


def _line(kind: str, item: Any, amount: int, *, start: datetime, end: datetime) -> LineDraft:
    price = item.price
    return LineDraft(
        kind=kind,
        description=item_name(item, price),
        amount=amount,
        unit_amount=item_unit_amount(item, price),
        quantity=item.quantity,
        price=price,
        app_label=item.app_label,
        period_start=start,
        period_end=end,
        item=item,
    )


def _require_kind(price: Any, *kinds: str) -> None:
    from .models import Product

    if price.product.kind in kinds:
        return
    if kinds == (Product.Kind.BASE_PLAN,):
        raise _invalid("price", gettext("Escolha um preço de pacote base."), "not_a_plan")
    if kinds == (Product.Kind.ADDON,):
        raise _invalid("price", gettext("Use a troca de pacote base para o pacote base."), "use_change_plan")
    raise _invalid("price", gettext("Escolha o preço de um pacote."), "not_a_package")


def start_subscription(price: Any, *, now: datetime | None = None) -> Any:
    """Start the organization's subscription with ``price``; fixes its currency and cycle.

    The first ``free_months()`` months are free once per organization (``trialing``, until the
    same day of the month), with a payment method on file when
    ``SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD`` says so; the billing day is today's.
    """
    from .models import Product, Subscription, SubscriptionItem
    from .periods import add_months

    now = _now(now)
    _require_price(price)
    _require_kind(price, Product.Kind.BASE_PLAN, Product.Kind.ADDON)
    billing_account = ensure_account(currency=price.currency)
    if price.currency != billing_account.currency:
        raise _invalid("price", gettext("O preço está em outra moeda que a da conta."), "currency_mismatch")
    if current_subscription(lock=True) is not None:
        raise _invalid("price", gettext("A organização já tem uma assinatura."), "subscription_exists")
    requires_method = bool(getattr(settings, "SKELETON_BILLING_TRIAL_REQUIRES_PAYMENT_METHOD", False))
    months = free_months()
    trial = months > 0 and not trial_used() and (not requires_method or has_payment_method(billing_account))
    start = now
    end = add_months(now, months) if trial else None
    subscription = Subscription(
        organization_id=billing_account.organization_id,
        account=billing_account,
        status=Subscription.Status.TRIALING if trial else Subscription.Status.INCOMPLETE,
        currency=price.currency,
        interval=price.interval,
        interval_count=price.interval_count,
        billing_anchor_day=start.day,
        current_period_start=start,
        current_period_end=end
        or period_end(start, interval=price.interval, interval_count=price.interval_count, anchor_day=start.day),
        trial_end=end,
    )
    subscription.save()
    item = SubscriptionItem(
        organization_id=billing_account.organization_id,
        subscription=subscription,
        price=price,
        quantity=1,
        status=SubscriptionItem.Status.ACTIVE if trial else SubscriptionItem.Status.PENDING,
        starts_at=start,
        trial_end=end,
    )
    item.save()
    _subscription_changed(subscription)
    forget()
    if not trial and not _opening.get():
        full = price.unit_amount
        issue_invoice(
            billing_account,
            subscription,
            [_line("subscription", item, full, start=start, end=subscription.current_period_end)],
            now=now,
            period=(start, subscription.current_period_end),
            due_at=now,
        )
    return subscription


def _new_item_status(subscription: Any) -> str:
    """Active at once; ``pending`` until the opening invoice is paid while the subscription is incomplete."""
    from .models import Subscription, SubscriptionItem

    if subscription.status == Subscription.Status.INCOMPLETE:
        return SubscriptionItem.Status.PENDING
    return SubscriptionItem.Status.ACTIVE


@contextmanager
def opening_invoice(*, now: datetime | None = None) -> Iterator[None]:
    """Contract several packages at once and issue one first invoice for all of them (the signup, #1039).

    Inside the block, a subscription started without free months does not issue its first
    invoice yet, and add-ons (or another base package) may join it while it is ``incomplete``,
    as ``pending`` items. When the block ends without an error, ``issue_opening_invoice`` charges
    every pending item for the first period, with the discount of a voucher redeemed inside.
    With free months (``trialing``) or billing off nothing changes. Runs in the organization's
    context; an error inside leaves nothing to issue (the caller's transaction goes back).
    """
    token = _opening.set(True)
    try:
        yield
    finally:
        _opening.reset(token)
    issue_opening_invoice(now=now)


def issue_opening_invoice(*, now: datetime | None = None) -> Any:
    """The first invoice of an incomplete subscription that has none yet (``opening_invoice``), or ``None``.

    One ``subscription`` line per pending item for the whole first period, then the opening
    sources (voucher discounts) and the after-renewal callbacks (a voucher's cycle is used).
    """
    from .models import Subscription, SubscriptionItem

    now = _now(now)
    subscription = current_subscription(lock=True)
    if subscription is None or subscription.status != Subscription.Status.INCOMPLETE or subscription.invoices.exists():
        return None
    start, end = subscription.current_period_start, subscription.current_period_end
    pending = (
        subscription.items.filter(status=SubscriptionItem.Status.PENDING)
        .select_related("price", "price__product")
        .order_by("created_at", "sysid")
    )
    lines = [
        _line("subscription", item, item_unit_amount(item) * item.quantity, start=start, end=end) for item in pending
    ]
    if not lines:
        return None
    for source in _opening_sources:
        lines.extend(source(subscription, start, start, lines, now))
    invoice = issue_invoice(subscription.account, subscription, lines, now=now, period=(start, end), due_at=now)
    for callback in _after_renewal:
        callback(subscription, lines, now)
    return invoice


TERMS_VERSION = "1"  # The version of the contracting terms a person accepts (signup and billing page).


def accept_terms(version: str = TERMS_VERSION, *, now: datetime | None = None, create: bool = True) -> None:
    """Record on the organization's billing account that the terms ``version`` were accepted now.

    The single place that records the acceptance (signup, billing page, ``BillingService``).
    With ``create=False`` an organization without a billing account records nothing.
    """
    billing_account = ensure_account() if create else account(lock=True)
    if billing_account is not None and billing_account.terms_version_accepted != version[:32]:
        billing_account.terms_version_accepted = version[:32]
        billing_account.terms_accepted_at = _now(now)
        billing_account.save(update_fields={"terms_version_accepted", "terms_accepted_at"})


def _require_cycle(subscription: Any, price: Any) -> None:
    if (price.currency, price.interval, price.interval_count) != (
        subscription.currency,
        subscription.interval,
        subscription.interval_count,
    ):
        raise _invalid("price", gettext("O preço precisa ter a moeda e o ciclo da assinatura."), "price_cycle_mismatch")


def _drop(item: Any, *, at: datetime) -> None:
    """End ``item`` at ``at``; an unpaid ``pending`` one (before #1036) voids the open invoices that only charged it."""
    from .models import Invoice, SubscriptionItem

    pending = item.status == SubscriptionItem.Status.PENDING
    _end_item(item, at=at)
    if pending:
        for invoice in Invoice.objects.filter(status=Invoice.Status.OPEN, lines__subscription_item=item).distinct():
            if not invoice.lines.exclude(subscription_item=item).exists():
                void_invoice(invoice, now=at)


def _base_items(subscription: Any, *, now: datetime) -> list[Any]:
    from .models import Product

    return [
        item
        for item in live_items(subscription, now=now, statuses=("active", "pending"))
        if item.price.product.kind == Product.Kind.BASE_PLAN
    ]


def switch_base(price: Any, *, now: datetime | None = None) -> Any:
    """Make ``price`` the base package's item now, without an invoice (#1036); starts the subscription when there is none.

    The new item is active at once (free until the end of the free period while ``trialing``)
    and replaces the current one, which ends now; a scheduled downgrade is cleared. The next
    renewal charges the new package for the rest of the month and credits the unused part of
    the old one (``reconcile.py``). The same price again only clears a scheduled change.
    """
    from .models import Product, Subscription, SubscriptionItem

    now = _now(now)
    _require_price(price)
    _require_kind(price, Product.Kind.BASE_PLAN)
    subscription = current_subscription(lock=True)
    if subscription is None:
        return start_subscription(price, now=now)
    _require_active(subscription)
    _require_cycle(subscription, price)
    if subscription.scheduled_price_id:
        subscription.scheduled_price = None
        subscription.save(update_fields={"scheduled_price"})
    current = _base_items(subscription, now=now)
    if any(item.price_id == price.pk for item in current):
        _subscription_changed(subscription)
        return subscription
    trialing = subscription.status == Subscription.Status.TRIALING
    old = next((item for item in current if item.status == SubscriptionItem.Status.ACTIVE), None)
    SubscriptionItem(
        organization_id=subscription.organization_id,
        subscription=subscription,
        price=price,
        quantity=1,
        status=_new_item_status(subscription),
        starts_at=now,
        trial_end=subscription.trial_end if trialing else None,
        replaces=old,
    ).save()
    for item in current:
        _drop(item, at=now)
    _roll_allowance(subscription, at=now, price=price, apply_schedule=False)
    forget()
    _subscription_changed(subscription)
    return subscription


def schedule_base(price: Any) -> Any:
    """Replace the base package's price at the end of the period (a downgrade); the renewal applies it."""
    from .models import Product

    _require_price(price)
    _require_kind(price, Product.Kind.BASE_PLAN)
    subscription = current_subscription(lock=True)
    if subscription is None:
        raise _invalid("subscription", gettext("Não há assinatura ativa."), "no_subscription")
    _require_cycle(subscription, price)
    if subscription.scheduled_price_id != price.pk:
        subscription.scheduled_price = price
        subscription.save(update_fields={"scheduled_price"})
        _subscription_changed(subscription)
    return subscription


def unschedule_base() -> Any:
    """Drop a scheduled base change: the current package goes on."""
    subscription = current_subscription(lock=True)
    if subscription is not None and subscription.scheduled_price_id:
        subscription.scheduled_price = None
        subscription.save(update_fields={"scheduled_price"})
        _subscription_changed(subscription)
    return subscription


def add_addon(price: Any, *, now: datetime | None = None) -> Any:
    """Contract an add-on's price now, without an invoice (#1036); starts the subscription when there is none.

    The item is active at once (free while ``trialing``); the next renewal charges the rest of
    the month. An add-on leaving at the period end stays instead (its ``ends_at`` is cleared).
    Refused with ``already_subscribed`` when it is contracted. Returns the item.
    """
    from .models import Product, Subscription, SubscriptionItem

    now = _now(now)
    _require_price(price)
    _require_kind(price, Product.Kind.ADDON)
    subscription = current_subscription(lock=True)
    if subscription is None:
        return start_subscription(price, now=now).items.get()
    _require_active(subscription)
    _require_cycle(subscription, price)
    same = [
        item
        for item in live_items(subscription, now=now, statuses=("active", "pending"))
        if item.price.product_id == price.product_id
    ]
    if any(item.ends_at is None for item in same):
        raise _invalid("price", gettext("O add-on já foi contratado."), "already_subscribed")
    if same:
        item = same[0]
        item.ends_at = None
        item.save(update_fields={"ends_at"})
        forget()
        return item
    trialing = subscription.status == Subscription.Status.TRIALING
    item = SubscriptionItem(
        organization_id=subscription.organization_id,
        subscription=subscription,
        price=price,
        quantity=1,
        status=_new_item_status(subscription),
        starts_at=now,
        trial_end=subscription.trial_end if trialing else None,
    )
    item.save()
    forget()
    return item


def schedule_item_end(item: Any, *, at: datetime) -> Any:
    """The item leaves at ``at`` (the end of the period): it keeps its rights until then, without refund."""
    from .models import SubscriptionItem

    item = SubscriptionItem.objects.select_for_update().get(pk=item.pk)
    at = max(require_aware(at), item.starts_at)
    if item.status != SubscriptionItem.Status.ENDED and item.ends_at != at:
        item.ends_at = at
        item.save(update_fields={"ends_at"})
        forget()
    return item


def unschedule_item_end(item: Any) -> Any:
    from .models import SubscriptionItem

    item = SubscriptionItem.objects.select_for_update().get(pk=item.pk)
    if item.status != SubscriptionItem.Status.ENDED and item.ends_at is not None:
        item.ends_at = None
        item.save(update_fields={"ends_at"})
        forget()
    return item


def end_item(item: Any, *, now: datetime | None = None) -> Any:
    """End the item now; one whose scheduled end already came is only marked ended."""
    from .models import SubscriptionItem

    now = _now(now)
    item = SubscriptionItem.objects.select_for_update().get(pk=item.pk)
    if item.status == SubscriptionItem.Status.ENDED:
        return item
    if item.ends_at is not None and item.ends_at <= now:
        item.status = SubscriptionItem.Status.ENDED
        item.save(update_fields={"status"})
    else:
        _drop(item, at=now)
    forget()
    return item


def remove_item(item: Any, *, now: datetime | None = None) -> Any:
    """End an item of the catalog before #1034: at the period end, or at once while unpaid or free in a trial.

    An add-on of a package leaves through ``skeleton.system.product_packages.remove_addon``.
    """
    from .models import Invoice, Product, SubscriptionItem

    now = _now(now)
    item = SubscriptionItem.objects.select_for_update().select_related("price__product", "subscription").get(pk=item.pk)
    if item.price.product.kind == Product.Kind.BASE_PLAN:
        raise _invalid("item", gettext("Cancele a assinatura para encerrar o pacote base."), "use_cancel")
    if item.status == SubscriptionItem.Status.ENDED:
        return item
    if item.status == SubscriptionItem.Status.PENDING:
        _end_item(item, at=now)
        for invoice in Invoice.objects.filter(status=Invoice.Status.OPEN, lines__subscription_item=item).distinct():
            if not invoice.lines.exclude(subscription_item=item).exists():
                void_invoice(invoice, now=now)
    elif item.trial_end and item.trial_end > now:
        _end_item(item, at=now)
    else:
        item.ends_at = item.subscription.current_period_end
        item.save(update_fields={"ends_at"})
    forget()
    return item


def cancel(*, now: datetime | None = None, at_period_end: bool = True) -> Any:
    """Cancel the subscription: at the period end by default, at once during a trial or on request."""
    from .models import Subscription

    now = _now(now)
    subscription = current_subscription(lock=True)
    if subscription is None:
        raise _invalid("subscription", gettext("Não há assinatura ativa."), "no_subscription")
    if at_period_end and subscription.status != Subscription.Status.TRIALING:
        subscription.cancel_at_period_end = True
        subscription.save(update_fields={"cancel_at_period_end"})
    else:
        _cancel_now(subscription, at=now)
    _subscription_changed(subscription)
    forget()
    return subscription


def resume() -> Any:
    subscription = current_subscription(lock=True)
    if subscription is None or not subscription.cancel_at_period_end:
        return subscription
    subscription.cancel_at_period_end = False
    subscription.save(update_fields={"cancel_at_period_end"})
    _subscription_changed(subscription)
    return subscription


def _cancel_now(subscription: Any, *, at: datetime) -> None:
    from .models import Subscription

    for item in live_items(subscription, now=at, statuses=("active", "pending")):
        _end_item(item, at=at)
    subscription.status = Subscription.Status.CANCELED
    subscription.canceled_at = at
    subscription.save(update_fields={"status", "canceled_at"})


# Renewal ---------------------------------------------------------------------------------------


def _day(moment: datetime) -> str:
    return require_aware(moment).strftime("%d/%m/%Y")


def _draft(
    kind: str,
    price: Any,
    amount: int,
    *,
    item: Any,
    start: datetime,
    end: datetime,
    description: str = "",
    quantity: int | None = None,
) -> LineDraft:
    return LineDraft(
        kind=kind,
        description=description or item_name(item, price, quantity),
        amount=amount,
        unit_amount=item_unit_amount(item, price),
        quantity=quantity if quantity is not None else (item.quantity if item is not None else 1),
        price=price,
        app_label=item.app_label if item is not None else "",
        period_start=start,
        period_end=end,
        item=item,
    )


def _proportional(name: str, start: datetime, end: datetime) -> str:
    return gettext("%(name)s — proporcional de %(start)s a %(end)s") % {
        "name": name,
        "start": _day(start),
        "end": _day(end),
    }


def advance_lines(subscription: Any, *, start: datetime, end: datetime) -> list[LineDraft]:
    """The packages charged in advance for ``[start, end)``: the items live at ``start`` (reads only).

    A regular period charges each item in full; a transition period (the billing day changed)
    charges it proportionally to a full month from ``start``. An item still free at ``start``
    (a trial ending inside the period) is prorated from the end of its trial. Before the renewal
    (an estimate) a scheduled base price replaces the base item, items ending by ``start`` are
    left out, and so is an item of the catalog before #1034 (it ends at the renewal, unbilled).
    """
    from .models import Product

    basis_end = cycle_basis_end(start, end, months=cycle_months(subscription.interval, subscription.interval_count))
    basis = seconds_between(start, basis_end)
    drafts = [
        (item, item.price)
        for item in live_items(subscription, now=start, allowance=True)
        if item.price.product.bundle_id
    ]
    if subscription.scheduled_price_id:
        scheduled = subscription.scheduled_price
        drafts = [(None, scheduled)] + [
            # A contracted quantity follows the base package to its scheduled price (#1085).
            (item, scheduled if item.allowance_metric else price)
            for item, price in drafts
            if item.allowance_metric or price.product.kind != Product.Kind.BASE_PLAN
        ]
    lines = []
    for item, price in drafts:
        billable = start if item is None else max(start, item.trial_end or start, item.starts_at)
        if billable >= end:
            continue
        quantity = item.quantity if item is not None else 1
        if item is not None and item.allowance_metric:
            if item.scheduled_quantity is not None:
                quantity = item.scheduled_quantity  # An estimate: the renewal applies it first.
            if quantity <= 0 or allowance_unit_amount(price, item.allowance_metric) is None:
                continue
        full = item_unit_amount(item, price) * quantity
        name = item_name(item, price, quantity)
        if billable == start and basis_end == end:
            lines.append(_draft("subscription", price, full, item=item, start=start, end=end, quantity=quantity))
            continue
        amount = money.scale(full, seconds_between(billable, end), basis) if basis else 0
        if billable == start:
            description = gettext("%(name)s (de %(start)s a %(end)s)") % {
                "name": name,
                "start": _day(start),
                "end": _day(end),
            }
            lines.append(
                _draft(
                    "subscription",
                    price,
                    amount,
                    item=item,
                    start=start,
                    end=end,
                    description=description,
                    quantity=quantity,
                )
            )
        else:
            description = _proportional(name, billable, end)
            lines.append(
                _draft(
                    "proration",
                    price,
                    amount,
                    item=item,
                    start=billable,
                    end=end,
                    description=description,
                    quantity=quantity,
                )
            )
    return lines


def reconciliation_lines(subscription: Any, *, start: datetime, end: datetime) -> list[LineDraft]:
    """The difference between what each item owed in the closing ``[start, end)`` and what it was charged (reads only).

    The items are the active and ended ones that overlap the period (not an unpaid ``pending``
    one, nor one whose invoices were all voided); what was charged is the sum of their lines of
    invoices not voided whose period overlaps it, in one aggregated query. A difference above
    zero is a ``proration`` line (an add-on or an upgrade in the middle of the month), below zero
    an ``adjustment`` (the unused part of the base package an upgrade replaced).
    """
    from django.db.models import Q, Sum

    from .models import Invoice, InvoiceLine, SubscriptionItem
    from .reconcile import ItemWindow, reconcile

    candidates = list(
        subscription.items.filter(
            status__in=(SubscriptionItem.Status.ACTIVE, SubscriptionItem.Status.ENDED), starts_at__lt=end
        )
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=start))
        .select_related("price", "price__product")
        .order_by("created_at", "sysid")
    )
    void_only = _void_only(candidates)
    items = {item.pk: item for item in candidates if item.pk not in void_only}
    if not items:
        return []
    charged = dict(
        InvoiceLine.objects.filter(
            subscription_item_id__in=list(items),
            kind__in=(InvoiceLine.Kind.SUBSCRIPTION, InvoiceLine.Kind.PRORATION, InvoiceLine.Kind.ADJUSTMENT),
            period_start__lt=end,
            period_end__gt=start,
        )
        .exclude(invoice__status=Invoice.Status.VOID)
        .order_by()
        .values("subscription_item_id")
        .annotate(total=Sum("amount"))
        .values_list("subscription_item_id", "total")
    )
    windows = [
        ItemWindow(
            item_id=item.pk,
            price_id=item.price_id,
            full=item_unit_amount(item) * item.quantity,
            starts_at=item.starts_at,
            ends_at=item.ends_at,
            trial_end=item.trial_end,
        )
        for item in items.values()
    ]
    basis_end = cycle_basis_end(start, end, months=cycle_months(subscription.interval, subscription.interval_count))
    lines = []
    for item_id, difference, since, until in reconcile(windows, charged, start=start, end=end, basis_end=basis_end):
        item = items[item_id]
        name = item_name(item, item.price)
        if difference > 0:
            kind, description = "proration", _proportional(name, since, until)
        else:
            kind = "adjustment"
            description = gettext("%(name)s — crédito de %(start)s a %(end)s") % {
                "name": name,
                "start": _day(since),
                "end": _day(until),
            }
        lines.append(_draft(kind, item.price, difference, item=item, start=since, end=until, description=description))
    return lines


def renewal_lines(
    subscription: Any, *, start: datetime, end: datetime, closing: tuple[datetime, datetime], now: datetime
) -> list[LineDraft]:
    """The lines of the renewal invoice of ``[start, end)`` that closes ``closing`` (#1036); writes nothing.

    In order: the packages in advance (``advance_lines``), the reconciliation of the month that
    closes (``reconciliation_lines``, skipped when the subscription was free in all of it) and
    the registered line sources (usage, overage, discounts last). ``renew_due`` writes them;
    an estimate of the next invoice can call it on the current period without writing.
    """
    lines = advance_lines(subscription, start=start, end=end)
    free = subscription.trial_end is not None and subscription.trial_end >= closing[1]
    if not free:
        lines.extend(reconciliation_lines(subscription, start=closing[0], end=closing[1]))
    for _, source in _line_sources:
        lines.extend(source(subscription, closing[0], closing[1], lines, now))
    return lines


@dataclass(frozen=True)
class RenewalPreview:
    """The invoice the next renewal would issue if nothing changed until then (#1040)."""

    issue_at: datetime
    currency: str
    period_start: datetime
    period_end: datetime
    lines: tuple[LineDraft, ...]
    subtotal: int
    discount: int
    tax: int
    total: int


def preview_renewal(*, now: datetime | None = None) -> RenewalPreview | None:
    """Estimate the invoice of the renewal at ``current_period_end``, writing nothing (#1040).

    The same ``renewal_lines`` the renewal issues, on the subscription as it is: the packages in
    advance (a scheduled base price instead of the base item, add-ons leaving by then left out),
    the reconciliation of the month that closes, the members and MB above the allowance by the
    peak up to ``now`` (the snapshots of the period and today's reading, ``extras.extra_lines``),
    the usage balances so far and the discounts of the active vouchers, without consuming their
    months. ``None`` without a subscription, while ``incomplete`` (it does not renew), with a
    cancellation scheduled (the period end cancels it) or when the renewal would have no line.
    Equal to the invoice the renewal issues when nothing changes until then.
    """
    from .models import Subscription
    from .tax import tax_calculator

    now = _now(now)
    subscription = current_subscription()
    if (
        subscription is None
        or subscription.status == Subscription.Status.INCOMPLETE
        or subscription.cancel_at_period_end
    ):
        return None
    start = subscription.current_period_end
    end = period_end(
        start,
        interval=subscription.interval,
        interval_count=subscription.interval_count,
        anchor_day=subscription.billing_anchor_day,
    )
    lines = renewal_lines(
        subscription, start=start, end=end, closing=(subscription.current_period_start, start), now=now
    )
    if not lines:
        return None
    charges = sum(line.amount for line in lines if line.kind != "discount")
    discount = min(-sum(line.amount for line in lines if line.kind == "discount"), max(charges, 0))
    tax = int(tax_calculator().tax(account=subscription.account, currency=subscription.currency, lines=lines))
    return RenewalPreview(
        issue_at=start,
        currency=subscription.currency,
        period_start=start,
        period_end=end,
        lines=tuple(lines),
        subtotal=charges,
        discount=discount,
        tax=tax,
        total=charges - discount + tax,
    )


def renew_due(*, now: datetime | None = None) -> Any:
    """Close the current period if it ended: renew and invoice it, or cancel; ``None`` if not due.

    Under the subscription's lock, so a repeated or concurrent renewal finds the period moved.
    """
    from .models import Product, Subscription, SubscriptionItem

    now = _now(now)
    subscription = current_subscription(lock=True)
    if subscription is None or now < subscription.current_period_end:
        return None
    if subscription.status == Subscription.Status.INCOMPLETE:
        # Never paid: it does not renew; the first payment restarts it, dunning cancels it (#399).
        return None
    start = subscription.current_period_end
    closing = (subscription.current_period_start, start)
    if subscription.cancel_at_period_end:
        _cancel_now(subscription, at=start)
        _subscription_changed(subscription)
        forget()
        return None
    # A period started on another day than the billing day (the platform changed it) is a
    # transition: it ends on the new day in the following month (#1036).
    end = period_end(
        start,
        interval=subscription.interval,
        interval_count=subscription.interval_count,
        anchor_day=subscription.billing_anchor_day,
    )
    if subscription.scheduled_price_id:
        scheduled = subscription.scheduled_price
        current = [
            item for item in live_items(subscription, now=start) if item.price.product.kind == Product.Kind.BASE_PLAN
        ]
        for item in current:
            _end_item(item, at=start)
        SubscriptionItem(
            organization_id=subscription.organization_id,
            subscription=subscription,
            price=scheduled,
            status=SubscriptionItem.Status.ACTIVE,
            starts_at=start,
            replaces=current[0] if current else None,
        ).save()
        subscription.scheduled_price = None
        _roll_allowance(subscription, at=start, price=scheduled, apply_schedule=True)
    else:
        _roll_allowance(subscription, at=start, apply_schedule=True)
    for item in subscription.items.filter(status=SubscriptionItem.Status.ACTIVE, ends_at__lte=start):
        item.status = SubscriptionItem.Status.ENDED
        item.save(update_fields={"status"})
    for item in live_items(subscription, now=start, statuses=("active", "pending")):
        if item.price.product.bundle_id is None:
            # The catalog before #1034: its item ends with the period, unbilled; packages replace it.
            _end_item(item, at=start)
            logger.info(
                "billing.legacy_item_ended",
                extra={"organization_id": str(subscription.organization_id), "item_id": str(item.pk)},
            )
    was_trial = subscription.status == Subscription.Status.TRIALING
    subscription.current_period_start, subscription.current_period_end = start, end
    if was_trial:
        subscription.status = Subscription.Status.ACTIVE
    subscription.save(
        update_fields={"current_period_start", "current_period_end", "status", "scheduled_price", "updated_at"}
    )
    lines = renewal_lines(subscription, start=start, end=end, closing=closing, now=now)
    subtotal = sum(line.amount for line in lines if line.kind != "discount")
    if subtotal < 0:
        # Never: a cheaper package waits for the period end, so a credit always has a dearer charge (#1031).
        raise RuntimeError("A renewal cannot owe the organization money.")
    if was_trial:
        _subscription_changed(subscription)
    forget()
    if not lines:
        return None
    invoice = issue_invoice(subscription.account, subscription, lines, now=now, period=(start, end), due_at=start)
    for callback in _after_renewal:
        callback(subscription, lines, now)
    return invoice
