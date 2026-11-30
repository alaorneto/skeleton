"""Billing's package policy (#1034, #1036): the packages of an organization become its subscription items.

Registered in ``BillingConfig.ready()`` (``skeleton.common.packages.register_package_policy``),
always: with billing off it answers "now", touches nothing and does not gate apps, like the
entitlement policy. With billing on it decides **when** a change takes effect and turns every
change (``skeleton.system.product_packages``) into items in the same transaction and in the
organization's context, before the apps enter. No change issues an invoice: the next renewal
charges and reconciles it (``engine.renewal_lines``).

| Change | When | Items |
|---|---|---|
| Add-on contracted | now | a new active item (``engine.add_addon``) |
| Base package of a price greater or equal | now | the new item replaces the old one (``engine.switch_base``) |
| Base package of a lower price | at the period end | ``scheduled_price`` (the renewal applies it) |
| Add-on removed | at the period end | the item's ``ends_at`` |
| Anything during the free period, without a subscription or while ``incomplete`` | now | as above, free while trialing |

The scheduled instant is ``Subscription.current_period_end``, the instant the renewal closes the
period: the job ``system.packages_due`` and ``billing.cycle`` meet there, in either order (the
second one finds the work done). A package without a price in the account's currency is
refused with ``no_price`` and the whole change goes back.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.common import packages as hooks

from . import engine

logger = logging.getLogger("skeleton.billing")
# An instant before a scheduled end: the items that end then are still live.
_INSTANT = timedelta(microseconds=1)


def no_price() -> ValidationError:
    message = gettext("Este pacote não tem preço na moeda da organização.")
    return ValidationError({"bundle": ValidationError(message, code="no_price")})


def _bundle(bundle_id: UUID) -> Any:
    from skeleton.system.models import AppBundle

    return AppBundle.all_objects.get(pk=bundle_id)


def price_for(bundle: Any) -> Any:
    """The current price of ``bundle`` in the organization's currency; ``no_price`` without one."""
    from .packages import current_price

    billing_account = engine.ensure_account()
    price = current_price(bundle, billing_account.currency)
    if price is None:
        raise no_price()
    return price


def _live_items(bundle_id: UUID, *, now: datetime) -> list[Any]:
    """The live items (active or pending) of the package ``bundle_id``."""
    subscription = engine.current_subscription(lock=True)
    if subscription is None:
        return []
    return [
        item
        for item in engine.live_items(subscription, now=now, statuses=("active", "pending"))
        if item.price.product.bundle_id == bundle_id
    ]


def _charging_subscription(organization_id: UUID) -> Any:
    """The subscription a change is charged on, or ``None`` when the change is free and takes effect now.

    ``None`` with billing off, in another organization's context, without a subscription, during
    the free period (``trialing``) and while the first invoice is unpaid (``incomplete``).
    """
    from skeleton.tenancy.context import current_context

    from .models import Subscription

    if not engine.billing_enabled() or current_context().organization_id != organization_id:
        return None
    subscription = engine.current_subscription()
    if subscription is None or subscription.status in (Subscription.Status.TRIALING, Subscription.Status.INCOMPLETE):
        return None
    return subscription


class BillingPackagePolicy:
    def change_effective_at(
        self, organization_id: UUID, *, old_bundle_id: UUID | None, new_bundle_id: UUID, now: datetime
    ) -> datetime | None:
        """Now for a price greater or equal to the current base item's; the period end for a lower one."""
        from .models import Product
        from .packages import current_price

        subscription = _charging_subscription(organization_id)
        if subscription is None:
            return None
        current = [
            item
            for item in engine.live_items(subscription, now=now)
            if item.price.product.kind == Product.Kind.BASE_PLAN
        ]
        price = current_price(_bundle(new_bundle_id), subscription.currency)
        if not current or price is None or price.unit_amount >= current[0].price.unit_amount:
            return None  # Without a price the change goes on now and is refused with no_price.
        return subscription.current_period_end

    def removal_effective_at(self, organization_id: UUID, *, bundle_id: UUID, now: datetime) -> datetime | None:
        """An add-on leaves at the end of the period already paid; at once while free."""
        subscription = _charging_subscription(organization_id)
        return subscription.current_period_end if subscription is not None else None

    def gates_apps(self) -> bool:
        return engine.billing_enabled()

    def after_change(self, organization_id: UUID, change: hooks.PackageChange) -> None:
        from skeleton.tenancy.context import current_context

        if not engine.billing_enabled():
            return
        if current_context().organization_id != organization_id:
            from skeleton.common.exceptions import MissingTenantContext

            raise MissingTenantContext("Billing follows the packages in the organization's context.")
        try:
            _apply(change)
        finally:
            engine.forget()  # The entitlement of the apps entering next reads the new packages.


def _apply(change: hooks.PackageChange) -> None:
    kind = change.kind
    if kind == hooks.BASE:
        _base(change)
    elif kind == hooks.BASE_SCHEDULED:
        engine.schedule_base(price_for(_bundle(change.bundle_id)))
    elif kind == hooks.BASE_UNSCHEDULED:
        engine.unschedule_base()
    elif kind == hooks.ADDON_ADDED:
        engine.add_addon(price_for(_bundle(change.bundle_id)), now=change.at)
    elif kind == hooks.ADDON_REMOVAL_SCHEDULED:
        for item in _live_items(change.bundle_id, now=change.at - _INSTANT):
            engine.schedule_item_end(item, at=change.at)
    elif kind == hooks.ADDON_REMOVAL_UNSCHEDULED:
        for item in _live_items(change.bundle_id, now=change.at):
            engine.unschedule_item_end(item)
    elif kind == hooks.ADDON_REMOVED:
        _addon_removed(change)


def _base(change: hooks.PackageChange) -> None:
    """The base package changed now, or ``system.packages_due`` applied a scheduled downgrade."""
    if not change.applied_schedule:
        engine.switch_base(price_for(_bundle(change.bundle_id)), now=change.at)
        return
    subscription = engine.current_subscription(lock=True)
    if subscription is None:
        return  # Canceled with the period: the package changes alone.
    if _live_items(change.bundle_id, now=change.at):
        return  # The renewal already applied the scheduled price.
    scheduled = subscription.scheduled_price
    price = (
        scheduled
        if scheduled is not None and scheduled.product.bundle_id == change.bundle_id
        else price_for(_bundle(change.bundle_id))
    )
    engine.switch_base(price, now=change.at)


def _addon_removed(change: hooks.PackageChange) -> None:
    """The add-on left: now (free period) or at its scheduled end (``system.packages_due``)."""
    subscription = engine.current_subscription(lock=True)
    if subscription is None:
        return
    for item in subscription.items.filter(status__in=("active", "pending"), price__product__bundle_id=change.bundle_id):
        if item.starts_at <= change.at and (item.ends_at is None or item.ends_at >= change.at):
            engine.end_item(item, now=change.at)


POLICY = BillingPackagePolicy()


def start_from_packages(organization: Any) -> Any:
    """Bring an organization without a subscription into billing (billing turned on later).

    Without a base package it receives the default one (``apply_default_package``, which starts
    the subscription through the policy); with one, its price starts the subscription and each
    add-on's price is added. A package without a price is logged and skipped, never raised: the
    hourly cycle tries again. Runs in the organization's context.
    """
    from django.db import transaction

    from skeleton.system.product_packages import apply_default_package, organization_packages

    packages = organization_packages(organization.pk)
    try:
        with transaction.atomic():
            if packages.base is None:
                apply_default_package(organization)
                return engine.current_subscription()
            engine.switch_base(price_for(packages.base))
            for addon in packages.addons:
                engine.add_addon(price_for(addon))
    except ValidationError as error:
        codes = sorted(error.message_dict) if hasattr(error, "error_dict") else ["__all__"]
        logger.info("billing.packages_not_started", extra={"organization_id": str(organization.pk), "codes": codes})
        return None
    return engine.current_subscription()
