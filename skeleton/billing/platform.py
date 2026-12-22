"""Platform operations of billing (#405): vouchers, provider accounts and accounts.

The catalog (the packages' prices in ``packages.py``, vouchers, provider accounts) is global:
the platform administrator and the limited ``billing`` platform role (capability
``billing.operate``) manage it. Acting on one organization's account (offline payment, voiding an invoice, an
access extension, a courtesy plan) opens that organization's ``system_context`` with the
``platform:billing`` reason, which only the platform administrator may open. Every action on an
account takes a reason, kept with the record it changed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils.translation import gettext

from . import engine

PLATFORM_REASON = "platform:billing"
from skeleton.accounts.platform import BILLING_OPERATE  # noqa: E402


def require_operator(user: Any) -> None:
    from skeleton.accounts.platform import require_platform_context

    require_platform_context(user, capability=BILLING_OPERATE, message="Platform billing required.")


def require_reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ValidationError({"reason": gettext("Informe o motivo.")})
    return reason[:500]


# Catalog --------------------------------------------------------------------------------------


def create_voucher(user: Any, *, restricted_organization: Any = None, **terms: Any) -> Any:
    """Create a voucher; ``restricted_organization`` (the sysid of an active organization) limits who redeems it."""
    from .models import Voucher

    require_operator(user)
    voucher = Voucher(**terms)
    if restricted_organization not in (None, ""):
        voucher.restricted_organization_id = _active_organization_id(restricted_organization)
    voucher.save()
    return voucher


def _active_organization_id(value: Any) -> Any:
    from uuid import UUID

    from skeleton.tenancy.models import Organization

    refused = ValidationError(
        {"restricted_organization": ValidationError(gettext("Escolha uma organização ativa."), code="invalid_choice")}
    )
    try:
        sysid = value if isinstance(value, UUID) else UUID(str(value))
    except ValueError:
        raise refused from None
    if not Organization.objects.filter(pk=sysid, is_active=True).exists():
        raise refused
    return sysid


def set_voucher_active(user: Any, voucher: Any, *, active: bool, expected_revision: int) -> Any:
    from skeleton.common.exceptions import ConcurrentUpdate

    from .models import Voucher

    require_operator(user)
    locked = Voucher.objects.select_for_update().get(pk=voucher.pk)
    if locked.revision != expected_revision:
        raise ConcurrentUpdate("The voucher changed.")
    locked.is_active = active
    locked.save(update_fields={"is_active"})
    return locked


def save_provider_account(
    user: Any,
    account: Any = None,
    *,
    provider: str,
    label: str,
    mode: str,
    currencies: list[str],
    enabled: bool,
    is_default: bool,
    api_key: str = "",
    webhook_secret: str = "",
    expected_revision: int | None = None,
) -> Any:
    """Create or update a provider account; an empty secret keeps the stored one."""
    from skeleton.common.exceptions import ConcurrentUpdate

    from .models import ProviderAccount
    from .providers.base import _providers

    require_operator(user)
    if provider not in _providers:
        raise ValidationError({"provider": gettext("Provedor desconhecido.")})
    if account is None:
        account = ProviderAccount(provider=provider)
        if not api_key or not webhook_secret:
            raise ValidationError({"api_key": gettext("Informe a chave e o segredo do webhook.")})
    else:
        account = ProviderAccount.objects.select_for_update().get(pk=account.pk)
        if expected_revision is not None and account.revision != expected_revision:
            raise ConcurrentUpdate("The provider account changed.")
    if is_default:
        for other in ProviderAccount.objects.select_for_update().filter(is_default=True).exclude(pk=account.pk):
            other.is_default = False
            other.save(update_fields={"is_default"})
    account.label, account.mode, account.currencies = label.strip(), mode, currencies
    account.enabled, account.is_default = enabled, is_default
    account.set_secrets(api_key=api_key, webhook_secret=webhook_secret)
    account.save()
    return account


# One organization's account ---------------------------------------------------------------------


def _in_organization(user: Any, organization_id: Any) -> Any:
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.tenancy.context import system_context

    if not is_platform_admin(user):
        raise PermissionDenied("Acting on an organization's billing needs the platform administrator.")
    return system_context(reason=PLATFORM_REASON, organization_id=organization_id)


def _meter_statuses() -> list[Any]:
    """The organization's use of each meter its subscription cites, in the current period (#525)."""
    from . import usage

    found = [usage.status(meter.code) for meter in usage.registered_usage_meters()]
    return [status for status in found if status.overage != "unlimited"]


def account_snapshot(user: Any, organization_id: Any) -> dict[str, Any]:
    """What the platform page shows of one organization's billing (read only)."""
    from . import standing
    from .models import Invoice, Payment

    with _in_organization(user, organization_id):
        subscription = engine.current_subscription()
        return {
            "account": engine.account(),
            "standing": standing.of_organizations((organization_id,)).get(organization_id),
            "subscription": subscription,
            "items": list(engine.live_items(subscription, now=engine.clock(), statuses=("active", "pending")))
            if subscription
            else [],
            "invoices": list(Invoice.objects.order_by("-number")[:50]),
            "payments": list(Payment.objects.select_related("invoice").order_by("-created_at")[:50]),
            "meters": _meter_statuses() if subscription else [],
        }


def monthly_change(user: Any, organization_id: Any, bundle: Any) -> dict[str, Any]:
    """The monthly fee of the packages now and with ``bundle`` (a new base package or one more add-on).

    What is contracted keeps the price it was contracted with; ``bundle`` comes at the current
    one. Vouchers and overages stay out. ``before`` or ``after`` is ``None`` when a package has
    no price in the account's currency.
    """
    from skeleton.system.product_packages import BASE, organization_packages

    from .packages import active_amounts

    with _in_organization(user, organization_id):
        subscription = engine.current_subscription()
        account = engine.account()
        currency = account.currency if account is not None else engine.default_currency()
        contracted = (
            {
                item.price.product.bundle_id: item.price.unit_amount
                for item in engine.live_items(subscription, now=engine.clock(), statuses=("active", "pending"))
            }
            if subscription
            else {}
        )
    packages = organization_packages(organization_id)
    held = [row.pk for row in (packages.base, *packages.addons) if row is not None]
    current = active_amounts([*held, bundle.pk], currency)
    kept = [pk for pk in held if bundle.kind != BASE or packages.base is None or pk != packages.base.pk]

    def total(ids: list[Any], extra: list[int | None]) -> int | None:
        amounts = [contracted.get(pk, current.get(pk)) for pk in ids] + extra
        return None if any(amount is None for amount in amounts) else sum(amount or 0 for amount in amounts)

    return {
        "currency": currency,
        "before": total(held, []),
        "after": total(kept, [current.get(bundle.pk)]),
    }


def mark_paid_offline(
    user: Any, organization_id: Any, invoice_id: Any, *, reason: str, now: datetime | None = None
) -> Any:
    """Register a payment made outside the providers (a transfer, a negotiation) and settle the invoice."""
    from .models import Invoice, Payment

    note = require_reason(reason)
    with _in_organization(user, organization_id):
        invoice = Invoice.objects.select_for_update().get(pk=invoice_id)
        owed = invoice.total - invoice.amount_paid
        if invoice.status not in (Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE) or owed <= 0:
            raise ValidationError({"invoice": gettext("Esta fatura não tem valor em aberto.")})
        Payment(
            organization_id=organization_id,
            invoice=invoice,
            method=Payment.Method.OFFLINE,
            status=Payment.Status.SUCCEEDED,
            currency=invoice.currency,
            amount=owed,
            note=note,
            succeeded_at=engine._now(now),
        ).save()
        return engine.settle_invoice(invoice, now=now)


def void(user: Any, organization_id: Any, invoice_id: Any, *, reason: str, now: datetime | None = None) -> Any:
    from .models import Invoice

    note = require_reason(reason)
    with _in_organization(user, organization_id):
        invoice = engine.void_invoice(Invoice.objects.get(pk=invoice_id), now=now)
        invoice.status_note = note
        invoice.save(update_fields={"status_note"})
        from .dunning import refresh_access

        refresh_access(now=now)
        return invoice


def extend_access(
    user: Any,
    organization_id: Any,
    *,
    until: datetime | None,
    reason: str,
    now: datetime | None = None,
    expected_revision: int | None = None,
) -> Any:
    """Keep (or stop keeping, with ``until=None``) the organization active whatever it owes.

    ``expected_revision`` is the revision of the billing account the person saw (#1491).
    """
    from skeleton.common.exceptions import ConcurrentUpdate

    from .dunning import refresh_access

    note = require_reason(reason)
    with _in_organization(user, organization_id):
        account = engine.ensure_account()
        account = engine.account(lock=True)
        if expected_revision is not None and account.revision != expected_revision:
            raise ConcurrentUpdate("The billing account changed.")
        account.access_override_until = until
        account.access_override_reason = note if until else ""
        account.save(update_fields={"access_override_until", "access_override_reason"})
        refresh_access(now=now)
        return account


def set_billing_day(user: Any, organization_id: Any, *, day: int, reason: str, expected_revision: int) -> Any:
    """Change the organization's billing day (1-31) with a reason, under the subscription's revision (#1036).

    The current period does not move: the next renewal opens a transition period from its end
    to the new day in the following month, charged proportionally to a full month, and the
    periods after it are regular again. A day the month lacks falls on its last day.
    """
    from skeleton.accounts.platform import require_platform_admin
    from skeleton.common.exceptions import ConcurrentUpdate

    require_platform_admin(user)
    note = require_reason(reason)
    if type(day) is not int or not 1 <= day <= 31:
        raise ValidationError({"day": gettext("Use um dia de 1 a 31.")})
    with _in_organization(user, organization_id):
        subscription = engine.current_subscription(lock=True)
        if subscription is None:
            raise ValidationError(
                {"day": ValidationError(gettext("A organização não tem assinatura."), code="no_subscription")}
            )
        if type(expected_revision) is not int or subscription.revision != expected_revision:
            raise ConcurrentUpdate("The subscription changed.")
        subscription.billing_anchor_day = day
        subscription.billing_anchor_reason = note
        subscription.save(update_fields={"billing_anchor_day", "billing_anchor_reason"})
        engine._subscription_changed(subscription)
        engine.forget()
        return subscription


def grant_courtesy(user: Any, organization_id: Any, bundle: Any, *, reason: str, now: datetime | None = None) -> Any:
    """A base package at no cost: it becomes the organization's, and a private 100% voucher covers every renewal.

    The package's current price in the organization's currency is contracted (``no_price``
    without one) through the package change, so the apps follow the package.
    """
    from skeleton.system.product_packages import change_base
    from skeleton.tenancy.models import Organization

    from .models import Voucher, VoucherRedemption

    note = require_reason(reason)
    now = engine._now(now)
    with _in_organization(user, organization_id):
        organization = Organization.all_objects.get(pk=organization_id)
        if bundle is None or bundle.kind != "base":
            raise ValidationError({"bundle": gettext("Escolha um pacote base.")})
        change_base(organization, bundle, now=now)
        code = f"COURTESY-{str(organization_id)[:8].upper()}-{now.strftime('%Y%m%d%H%M%S')}"
        voucher = Voucher(
            code=code,
            kind=Voucher.Kind.PERCENT,
            value=10000,
            duration=Voucher.Duration.FOREVER,
            max_redemptions=1,
            restricted_organization_id=organization_id,
        )
        voucher.save()
        VoucherRedemption(
            organization_id=organization_id,
            voucher=voucher,
            subscription=engine.current_subscription(),
            redeemed_at=now,
            remaining_cycles=None,
        ).save()
        voucher.redemption_count = 1
        voucher.save(update_fields={"redemption_count"})
        from .models import Invoice

        for invoice in Invoice.objects.filter(status=Invoice.Status.OPEN, issued_at=now):
            mark_note = f"Cortesia: {note}"[:500]
            _settle_courtesy(invoice, note=mark_note, now=now)
        return engine.current_subscription()


def _settle_courtesy(invoice: Any, *, note: str, now: datetime) -> None:
    from .models import Payment

    owed = invoice.total - invoice.amount_paid
    if owed > 0:
        Payment(
            organization_id=invoice.organization_id,
            invoice=invoice,
            method=Payment.Method.OFFLINE,
            status=Payment.Status.SUCCEEDED,
            currency=invoice.currency,
            amount=owed,
            note=note,
            succeeded_at=now,
        ).save()
    engine.settle_invoice(invoice, now=now)
