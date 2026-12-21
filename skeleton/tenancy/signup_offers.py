"""What the self-service signup offers, for whoever has not signed in (#1474).

``offers()`` lists the base packages and add-ons a person may contract at ``/organizations/new/``
with the current price of each, the same source of the signup page (``skeleton.tenancy.signup``):
a public page never types a price. ``None`` while the signup cannot create organizations. The
answer is cached per process for ``TTL_S`` seconds, because the public page is read by anyone; the
price charged is always read again when the person contracts.

``Choice`` is what a person picked on a public page: only codes offered now, kept in the session
until the signup, never a price.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from skeleton.common.process_cache import ProcessCache

from . import signup

__all__ = ["Choice", "Offer", "Offers", "choice_of", "offers", "reset_offers_cache"]

TTL_S = 30.0
STALE_S = 300.0


@dataclass(frozen=True, slots=True)
class Offer:
    code: str
    kind: str  # "base" | "addon"
    label: str
    description: str
    amount: int | None  # Monthly, in the minor unit; None without billing or without a price.
    currency: str
    apps: tuple[str, ...]
    members: int | None
    storage_bytes: int | None
    is_default: bool


@dataclass(frozen=True, slots=True)
class Offers:
    available: bool = False
    bases: tuple[Offer, ...] = ()
    addons: tuple[Offer, ...] = ()

    def find(self, code: str) -> Offer | None:
        return next((item for item in (*self.bases, *self.addons) if item.code == code), None)


@dataclass(frozen=True, slots=True)
class Choice:
    bundle: str = ""
    addons: tuple[str, ...] = ()


_CACHE: ProcessCache[Offers] = ProcessCache(
    ttl=TTL_S,
    stale=STALE_S,
    fallback=Offers(),
    logger=logging.getLogger("skeleton.tenancy"),
    event="signup_offers.unavailable",
)


def reset_offers_cache() -> None:
    _CACHE.reset()


def _load() -> Offers:
    from django.db import transaction

    from skeleton.system.app_registry import all_apps
    from skeleton.system.product_packages import bundle_apps

    with transaction.atomic():  # A failed read never breaks the transaction of the request.
        if signup.unavailable_reason() is not None:
            return Offers()
        currency = ""
        if signup.billing_enabled():
            from skeleton.billing.engine import default_currency

            currency = default_currency()
        labels = {manifest.app_label: manifest.label or manifest.app_label for manifest in all_apps()}

        def offer(item: Any) -> Offer:
            price = None
            if currency:
                from skeleton.billing.packages import current_price

                price = current_price(item, currency)
            return Offer(
                code=item.code,
                kind=item.kind,
                label=item.label,
                description=(item.description or "").strip(),
                amount=price.unit_amount if price is not None else None,
                currency=currency,
                apps=tuple(labels.get(label, label) for label in bundle_apps(item)),
                members=item.included_members,
                storage_bytes=item.included_storage_bytes,
                is_default=item.is_default,
            )

        return Offers(
            True,
            tuple(offer(item) for item in signup.signup_bundles()),
            tuple(offer(item) for item in signup.signup_addons()),
        )


def offers() -> Offers | None:
    """The offers of the signup now, or ``None`` while nobody can contract by herself."""
    if not signup.enabled():
        return None
    found = _CACHE.get(_load)
    return found if found.available else None


def choice_of(bundle: Any, addons: Iterable[Any]) -> Choice:
    """The codes that are offered at the signup now; anything else is dropped without a word."""
    bases = {item.code for item in signup.signup_bundles()}
    wanted = {code for code in addons if isinstance(code, str)}
    return Choice(
        bundle if isinstance(bundle, str) and bundle in bases else "",
        tuple(item.code for item in signup.signup_addons() if item.code in wanted),
    )
