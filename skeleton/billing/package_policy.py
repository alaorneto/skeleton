"""Billing's package policy (#1034): the packages of an organization become its subscription items.

Registered in ``BillingConfig.ready()`` (``skeleton.common.packages.register_package_policy``),
always: with billing off it answers "now", touches nothing and does not gate apps, like the
entitlement policy. With billing on, every change of packages (``skeleton.system.product_packages``)
reaches ``after_change`` in the same transaction and in the organization's context, before the
apps enter:

- a base package: its current price in the account's currency replaces the base item
  (``engine.change_plan``, which starts the subscription when there is none);
- an add-on added: its current price becomes an item (``engine.add_item``);
- an add-on removed: its live item ends (``engine.remove_item``).

A package without a price in the account's currency is refused with ``no_price`` and the whole
change goes back. For now every change takes effect at once (the next-invoice cycle is #1036).
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.common import packages as hooks

from . import engine

logger = logging.getLogger("skeleton.billing")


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


def _live_item(bundle_id: UUID, *, now: datetime) -> Any:
    subscription = engine.current_subscription(lock=True)
    if subscription is None:
        return None
    return next(
        (
            item
            for item in engine.live_items(subscription, now=now, statuses=("active", "pending"))
            if item.price.product.bundle_id == bundle_id and item.ends_at is None
        ),
        None,
    )


class BillingPackagePolicy:
    def change_effective_at(
        self, organization_id: UUID, *, old_bundle_id: UUID | None, new_bundle_id: UUID, now: datetime
    ) -> datetime | None:
        return None

    def removal_effective_at(self, organization_id: UUID, *, bundle_id: UUID, now: datetime) -> datetime | None:
        return None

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
            if change.kind == hooks.BASE:
                engine.change_plan(price_for(_bundle(change.bundle_id)), now=change.at)
            elif change.kind == hooks.ADDON_ADDED:
                engine.add_item(price_for(_bundle(change.bundle_id)), now=change.at)
            elif change.kind == hooks.ADDON_REMOVED:
                item = _live_item(change.bundle_id, now=change.at)
                if item is not None:
                    engine.remove_item(item, now=change.at)
        finally:
            engine.forget()  # The entitlement of the apps entering next reads the new packages.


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
            engine.change_plan(price_for(packages.base))
            for addon in packages.addons:
                engine.add_item(price_for(addon))
    except ValidationError as error:
        codes = sorted(error.message_dict) if hasattr(error, "error_dict") else ["__all__"]
        logger.info("billing.packages_not_started", extra={"organization_id": str(organization.pk), "codes": codes})
        return None
    return engine.current_subscription()
