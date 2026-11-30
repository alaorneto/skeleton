"""A deterministic payment provider for tests (#400): no network, every outcome under control.

``FakeProvider`` keeps its payments in memory. ``create_checkout`` opens a session whose payment
the test completes with ``pay(reference)`` (or fails with ``fail``); ``charge_saved_method``
answers ``next_charge`` (succeeded by default). Webhooks are signed with HMAC-SHA256 of the body
in ``X-Fake-Signature`` with the account's webhook secret, and ``webhook(...)`` builds one.

Register it with ``use_fake_provider()`` (a context manager that also creates the
``ProviderAccount``), never in production settings.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import uuid4

from skeleton.billing.providers import base
from skeleton.billing.providers.base import (
    Capability,
    ChargeResult,
    CheckoutSession,
    CustomerData,
    InvoiceData,
    PaymentState,
    PaymentStatus,
    RefundResult,
    VerifiedNotification,
    WebhookRejected,
)

SECRET = "whsec_fake_billing_tests"  # noqa: S105 - fixed secret of the in-memory test provider


@dataclass
class FakeProvider:
    code: str = "fake"
    label: str = "Fake"
    payments: dict[str, PaymentStatus] = field(default_factory=dict)
    customers: dict[str, CustomerData] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)
    next_charge: PaymentState = PaymentState.SUCCEEDED
    supported: frozenset[Capability] = frozenset(Capability)

    def capabilities(self, account: Any) -> frozenset[Capability]:
        return self.supported

    def currencies(self, account: Any) -> frozenset[str] | None:
        return None

    def ensure_customer(self, account: Any, customer: CustomerData, *, existing_id: str = "") -> str:
        customer_id = existing_id or f"cus_{customer.organization_id}"
        self.customers[customer_id] = customer
        self.calls.append(("ensure_customer", customer_id))
        return customer_id

    def create_checkout(
        self, account: Any, invoice: InvoiceData, *, customer_id: str, return_url: str, idempotency_key: str
    ) -> CheckoutSession:
        reference = f"pay_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]}"
        self.payments.setdefault(
            reference,
            PaymentStatus(
                reference=reference,
                status=PaymentState.PENDING,
                amount=invoice.amount,
                currency=invoice.currency,
                invoice_reference=invoice.reference,
                customer_id=customer_id,
            ),
        )
        self.calls.append(("create_checkout", idempotency_key))
        return CheckoutSession(reference=reference, url=f"https://fake.example.test/pay/{reference}")

    def charge_saved_method(
        self, account: Any, invoice: InvoiceData, *, customer_id: str, method_ref: str, idempotency_key: str
    ) -> ChargeResult:
        reference = f"ch_{hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]}"
        self.calls.append(("charge", idempotency_key))
        if reference not in self.payments:
            self.payments[reference] = PaymentStatus(
                reference=reference,
                status=self.next_charge,
                amount=invoice.amount,
                currency=invoice.currency,
                invoice_reference=invoice.reference,
                method_ref=method_ref,
                customer_id=customer_id,
                failure_code="card_declined" if self.next_charge == PaymentState.FAILED else "",
            )
        return ChargeResult(reference=reference, status=self.payments[reference].status)

    def fetch_payment(self, account: Any, reference: str) -> PaymentStatus:
        self.calls.append(("fetch", reference))
        return self.payments[reference]

    def refund(self, account: Any, reference: str, *, amount: int, idempotency_key: str) -> RefundResult:
        self.payments[reference] = replace(self.payments[reference], status=PaymentState.REFUNDED)
        return RefundResult(reference=reference, status=PaymentState.REFUNDED)

    def verify_webhook(
        self,
        account: Any,
        headers: Mapping[str, str],
        body: bytes,
        *,
        now: datetime,
        query: Mapping[str, str] | None = None,
    ) -> VerifiedNotification:
        secret = account.secret("webhook_secret")
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-fake-signature", "")):
            raise WebhookRejected("invalid_signature")
        data = json.loads(body)
        return VerifiedNotification(event_id=str(data["id"]), payment_reference=data.get("payment"), kind="payment")

    # Test controls ------------------------------------------------------------------------------

    def pay(self, reference: str, *, amount: int | None = None, method_ref: str = "pm_fake_4242") -> None:
        current = self.payments[reference]
        self.payments[reference] = replace(
            current,
            status=PaymentState.SUCCEEDED,
            amount=current.amount if amount is None else amount,
            method_ref=method_ref,
            method_label="Visa •••• 4242",
        )

    def fail(self, reference: str) -> None:
        self.payments[reference] = replace(
            self.payments[reference], status=PaymentState.FAILED, failure_code="declined"
        )

    def mark_refunded(self, reference: str, *, amount: int | None = None) -> None:
        current = self.payments[reference]
        self.payments[reference] = replace(
            current,
            status=PaymentState.REFUNDED,
            refunded_amount=0 if amount is None else amount,
        )

    @staticmethod
    def webhook(payment: str | None, *, event_id: str | None = None, secret: str = SECRET) -> tuple[bytes, str]:
        body = json.dumps({"id": event_id or f"evt_{uuid4().hex}", "payment": payment}).encode()
        return body, hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@contextmanager
def use_fake_provider(*, currencies: tuple[str, ...] = ()) -> Iterator[tuple[FakeProvider, Any]]:
    """Register a fresh ``FakeProvider`` and its enabled default ``ProviderAccount`` for the block."""
    from skeleton.billing.models import ProviderAccount
    from skeleton.tenancy.context import system_context

    provider = FakeProvider()
    previous = base._providers.get(provider.code)
    base._providers[provider.code] = provider
    with system_context(reason="test:fake-provider"):
        account = ProviderAccount(
            provider=provider.code,
            label="Fake",
            mode=ProviderAccount.Mode.TEST,
            currencies=list(currencies),
            is_default=True,
        )
        account.set_secrets(api_key="sk_fake", webhook_secret=SECRET)
        account.save()
    try:
        yield provider, account
    finally:
        if previous is None:
            base._providers.pop(provider.code, None)
        else:
            base._providers[provider.code] = previous


def make_package(
    code: str,
    *,
    kind: str = "base",
    apps: tuple[str, ...] | list[str] = (),
    members: int | None = None,
    storage_mb: int | None = None,
    storage_bytes: int | None = None,
    price: int | None = None,
    extra_member: int | None = None,
    extra_mb_micros: int | None = None,
    currency: str = "BRL",
    usage: Mapping[str, Mapping[str, Any]] | None = None,
    is_default: bool = False,
    signup_visible: bool = False,
) -> Any:
    """Create a package (#1032) and, with ``price``, its price in ``currency`` (#1034); returns the ``AppBundle``.

    ``kind`` is ``"base"`` or ``"addon"``; ``storage_mb`` is in MB (1 MB = 1_048_576 bytes), or
    ``storage_bytes`` in bytes for a test below one MB;
    ``price`` and ``extra_member`` are minor units, ``extra_mb_micros`` millionths of the minor
    unit per MB. Written as the platform (``save_bundle`` and ``set_package_price``), in tests only.
    The price is ``skeleton.billing.packages.current_price(bundle, currency)``.
    """
    from uuid import uuid4 as request_id

    from django.db import transaction

    from skeleton.billing.packages import set_package_price
    from skeleton.system.product_packages import MB, save_bundle
    from skeleton.tenancy.context import request_context

    actor = _platform_actor()
    with transaction.atomic(), request_context(actor=actor, request_id=request_id(), source="test:billing-package"):
        bundle = save_bundle(
            actor=actor,
            data={
                "code": code,
                "kind": kind,
                "label": code.replace("-", " ").title(),
                "apps": list(apps),
                "included_members": members,
                "included_storage_bytes": storage_bytes if storage_mb is None else storage_mb * MB,
                "is_default": is_default,
                "signup_visible": signup_visible,
            },
        )
        if price is not None:
            set_package_price(
                actor=actor,
                bundle=bundle,
                currency=currency,
                unit_amount=price,
                extra_member_amount=extra_member,
                extra_storage_mb_micros=extra_mb_micros,
                usage=dict(usage or {}),
            )
    return bundle


def package_price(bundle: Any, currency: str = "BRL") -> Any:
    """The current price of ``bundle`` in ``currency`` (in the open context, else in a system context)."""
    from skeleton.billing.packages import current_price
    from skeleton.common.context import in_context
    from skeleton.tenancy.context import system_context

    if in_context():
        return current_price(bundle, currency)
    with system_context(reason="test:billing-package-price"):
        return current_price(bundle, currency)


def _platform_actor() -> Any:
    """A platform administrator for the writes of the test helpers (created once per database)."""
    from skeleton.accounts.models import User
    from skeleton.tenancy.context import system_context

    email = "platform-billing-helper@example.test"
    with system_context(reason="test:billing-platform-actor"):
        user = User.all_objects.filter(email=email).first()
        if user is None:
            from skeleton.accounts.services import create_identity

            user = create_identity(email=email, password="Fixture-only-password-2026!")  # noqa: S106
        if not (user.is_staff and user.is_superuser):
            user.is_staff = user.is_superuser = True
            user.save(update_fields={"is_staff", "is_superuser"})
    return user


def subscribe_with_usage(
    organization: Any,
    usage: Mapping[str, Mapping[str, Any]],
    *,
    now: datetime,
    unit_amount: int = 1000,
    currency: str = "BRL",
) -> Any:
    """Give ``organization`` a new base package whose price has ``usage`` terms, paid (#523, #1034).

    For the tests of an app that records consumption: register the meter first
    (``skeleton.service_api.billing.register_usage_meter``), turn billing on
    (``SKELETON_BILLING_ENABLED``) and pin the billing clock if the test depends on the period.
    The subscription starts without free months and its first invoice is settled. Returns it.
    """
    from django.test import override_settings

    from skeleton.billing import engine
    from skeleton.system.product_packages import change_base
    from skeleton.tenancy.context import system_context

    bundle = make_package(f"plan-{uuid4().hex[:12]}", price=unit_amount, currency=currency, usage=usage)
    with (
        override_settings(SKELETON_BILLING_FREE_MONTHS=0),
        system_context(reason="test:billing-usage-subscribe", organization_id=organization.pk),
    ):
        change_base(organization, bundle, now=now)
        subscription = engine.current_subscription()
        for invoice in subscription.invoices.filter(status="open"):
            engine.settle_invoice(invoice, now=now)
        return engine.current_subscription()
