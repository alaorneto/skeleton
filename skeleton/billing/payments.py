"""Collecting invoices through the payment providers (#400).

- **Checkout:** ``create_checkout`` writes a ``CheckoutAttempt``, asks the provider for a hosted
  page with the attempt's sysid as idempotency key and stores its URL. No row is locked while
  the provider is called.
- **Auto charge:** ``billing.collect`` charges the saved method of an ``auto_charge`` account,
  with an idempotency key fixed by the invoice and its attempt number, so a worker that dies
  after the charge never charges twice. It runs right after a renewal invoice is issued and on
  the dunning retries.
- **Webhooks** (``webhooks.py``) only record a ``ProviderEvent`` and enqueue
  ``billing.process_event``, which **fetches the payment from the provider** and applies it.
- **Reconciliation:** ``billing.reconcile`` dispatches one page of unresolved payments
  older than ``RECONCILE_AFTER``. Each provider fetch runs in its own job.

``apply_status`` is the only place a provider's answer changes the ledger: the invoice is marked
paid only when the provider's payment names this invoice, in its currency, for the amount still
owed. Anything else leaves the invoice as it was and is logged.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction

from . import engine
from .providers.base import (
    Capability,
    CustomerData,
    InvoiceData,
    PaymentState,
    PaymentStatus,
    ProviderError,
    get_provider,
    parse_invoice_reference,
)

logger = logging.getLogger("skeleton.billing")
COLLECT_JOB = "billing.collect"
PROCESS_JOB = "billing.process_event"
RECONCILE_JOB = "billing.reconcile"
RECONCILE_PAGE = "billing.reconcile_page"
RECONCILE_PAYMENT = "billing.reconcile_payment"
RECONCILE_BATCH = 25
RECONCILE_AFTER = timedelta(minutes=15)


def provider_account_for(billing_account: Any) -> Any:
    """The account's provider account, or the default enabled one of its currency."""
    from .models import ProviderAccount

    if billing_account.provider_account_id:
        chosen = ProviderAccount.objects.filter(pk=billing_account.provider_account_id, enabled=True).first()
        if chosen is not None:
            return chosen
    candidates = ProviderAccount.objects.filter(enabled=True).order_by("-is_default", "created_at")
    for candidate in candidates:
        if not candidate.currencies or billing_account.currency in candidate.currencies:
            return candidate
    return None


def _invoice_data(invoice: Any) -> InvoiceData:
    return InvoiceData(
        organization_id=invoice.organization_id,
        invoice_id=invoice.pk,
        number=invoice.number,
        currency=invoice.currency,
        amount=invoice.total - invoice.amount_paid,
        description=f"Fatura {invoice.number}",
        due_at=invoice.due_at,
    )


def _customer(billing_account: Any, provider_account: Any) -> str:
    provider = get_provider(provider_account.provider)
    customer = CustomerData(
        organization_id=billing_account.organization_id,
        name=billing_account.legal_name or str(billing_account.organization_id),
        email=billing_account.billing_email,
        tax_id=billing_account.tax_id,
        country=billing_account.country,
    )
    existing = (
        billing_account.provider_customer_id if billing_account.provider_account_id == provider_account.pk else ""
    )
    customer_id = provider.ensure_customer(provider_account, customer, existing_id=existing)
    if (
        customer_id != billing_account.provider_customer_id
        or billing_account.provider_account_id != provider_account.pk
    ):
        billing_account.provider_customer_id = customer_id
        billing_account.provider_account = provider_account
        billing_account.save(update_fields={"provider_customer_id", "provider_account"})
    return customer_id


def create_checkout(invoice: Any, *, return_url: str) -> Any:
    """A hosted payment page for ``invoice``; returns the ``CheckoutAttempt`` with its URL."""
    from django.core.exceptions import ValidationError
    from django.utils.translation import gettext

    from .models import CheckoutAttempt, Invoice

    if invoice.status not in (Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE):
        raise ValidationError({"invoice": gettext("Esta fatura não está em aberto.")})
    billing_account = invoice.account
    provider_account = provider_account_for(billing_account)
    if provider_account is None:
        raise ValidationError({"invoice": ValidationError(gettext("Pagamento indisponível."), code="no_provider")})
    provider = get_provider(provider_account.provider)
    if Capability.HOSTED_CHECKOUT not in provider.capabilities(provider_account):
        raise ValidationError({"invoice": ValidationError(gettext("Pagamento indisponível."), code="no_checkout")})
    attempt = CheckoutAttempt(
        organization_id=invoice.organization_id, invoice=invoice, provider_account=provider_account
    )
    attempt.save()
    try:
        customer_id = _customer(billing_account, provider_account)
        session = provider.create_checkout(
            provider_account,
            _invoice_data(invoice),
            customer_id=customer_id,
            return_url=return_url,
            idempotency_key=f"checkout:{attempt.pk}",
        )
    except ProviderError as exc:
        attempt.status, attempt.failure_code = CheckoutAttempt.Status.FAILED, exc.code[:64]
        attempt.save(update_fields={"status", "failure_code"})
        raise ValidationError({"invoice": ValidationError(gettext("Pagamento indisponível."), code=exc.code)}) from exc
    attempt.status, attempt.reference, attempt.url, attempt.expires_at = (
        CheckoutAttempt.Status.OPEN,
        session.reference[:200],
        session.url,
        session.expires_at,
    )
    attempt.save(update_fields={"status", "reference", "url", "expires_at"})
    return attempt


def _payment_for(invoice: Any, provider_account: Any, status: PaymentStatus) -> Any:
    from .models import Payment

    payment = (
        Payment.objects.select_for_update()
        .filter(provider=provider_account.provider, provider_reference=status.reference)
        .first()
    )
    if payment is None:
        payment = Payment(
            organization_id=invoice.organization_id,
            invoice=invoice,
            method=status.method if status.method in ("card", "pix", "boleto") else "card",
            currency=invoice.currency,
            amount=max(1, status.amount),
            provider=provider_account.provider,
            provider_reference=status.reference[:200],
        )
        payment.save()
    return payment


def apply_status(provider_account: Any, status: PaymentStatus, *, now: datetime | None = None) -> str:
    """Apply the provider's answer for one payment of the current organization; returns an outcome code."""
    from skeleton.notifications import platform_alerts

    from . import dunning, notices
    from .models import Invoice, Payment

    now = engine._now(now)
    parsed = parse_invoice_reference(status.invoice_reference)
    if parsed is None or parsed[0] != engine._organization_id():
        return "foreign_reference"
    invoice = Invoice.objects.select_for_update().filter(pk=parsed[1]).first()
    if invoice is None:
        return "unknown_invoice"
    owed = invoice.total - invoice.amount_paid
    if status.currency != invoice.currency:
        logger.warning("billing.payment_mismatch", extra={"invoice": str(invoice.pk), "code": "amount_mismatch"})
        return "amount_mismatch"
    if status.status == PaymentState.SUCCEEDED and status.amount != owed and invoice.status != Invoice.Status.PAID:
        logger.warning("billing.payment_mismatch", extra={"invoice": str(invoice.pk), "code": "amount_mismatch"})
        return "amount_mismatch"
    payment = _payment_for(invoice, provider_account, status)
    refunded = status.refunded_amount if status.refunded_amount > 0 else status.amount
    partial_refund = status.status == PaymentState.REFUNDED and 0 < refunded < invoice.total
    escalating_refund = (
        status.status == PaymentState.REFUNDED and invoice.status == Invoice.Status.PAID and not partial_refund
    )
    if payment.status == status.status.value and not escalating_refund:
        return "unchanged"
    payment.status = status.status.value
    payment.failure_code = status.failure_code[:64]
    fields = {"status", "failure_code"}
    if status.status == PaymentState.SUCCEEDED:
        payment.succeeded_at = now
        fields.add("succeeded_at")
    payment.save(update_fields=fields)
    if status.status == PaymentState.SUCCEEDED:
        if invoice.status in (Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE):
            _remember_method(invoice.account, provider_account, status)
            engine.settle_invoice(invoice, now=now)
            return "paid"
        if (
            invoice.status == Invoice.Status.PAID
            and invoice.payments.filter(status=Payment.Status.SUCCEEDED).exclude(pk=payment.pk).exists()
        ):
            engine._publish(
                "billing.payment_duplicated",
                payment,
                {
                    "invoice": str(invoice.pk),
                    "status": payment.status,
                    "provider": provider_account.provider,
                    "amount": payment.amount,
                    "currency": payment.currency,
                },
            )
            platform_alerts.billing_payment_duplicated(
                organization_id=invoice.organization_id,
                invoice_number=invoice.number,
                payment_id=payment.pk,
            )
            logger.warning(
                "billing.payment_duplicated",
                extra={"invoice": str(invoice.pk), "payment": str(payment.pk)},
            )
            return "duplicate_payment"
    if status.status == PaymentState.REFUNDED:
        if not partial_refund and invoice.status == Invoice.Status.PAID:
            invoice.status = Invoice.Status.REFUNDED
            invoice.amount_paid = 0
            invoice.save(update_fields={"status", "amount_paid"})
            engine.forget()
            dunning.refresh_access(now=now)
        engine._publish(
            "billing.payment_refunded",
            payment,
            {
                "invoice": str(invoice.pk),
                "status": payment.status,
                "provider": provider_account.provider,
                "amount": refunded if refunded > 0 else payment.amount,
                "currency": payment.currency,
            },
        )
        platform_alerts.billing_payment_refunded(
            organization_id=invoice.organization_id,
            invoice_number=invoice.number,
            payment_id=payment.pk,
            partial=partial_refund,
        )
        return "refunded_partial" if partial_refund else "refunded"
    if status.status == PaymentState.FAILED:
        notices.payment_failed(invoice, attempt=invoice.attempt_count)
        dunning.schedule_first_retry(invoice)
        dunning.refresh_access(now=now)
        return "failed"
    return status.status.value


def _remember_method(billing_account: Any, provider_account: Any, status: PaymentStatus) -> None:
    if not status.method_ref:
        return
    billing_account.payment_method_ref = status.method_ref[:500]
    billing_account.payment_method_label = status.method_label[:100]
    billing_account.provider_account = provider_account
    if status.customer_id:
        billing_account.provider_customer_id = status.customer_id[:200]
    billing_account.save(
        update_fields={"payment_method_ref", "payment_method_label", "provider_account", "provider_customer_id"}
    )


def collect(invoice: Any, *, now: datetime | None = None) -> str:
    """Charge the saved method of an auto-charge account for ``invoice``."""
    from .models import Invoice, Subscription

    now = engine._now(now)
    invoice = Invoice.objects.filter(pk=invoice.pk).select_related("account", "subscription").first()
    if invoice is None or invoice.status not in (Invoice.Status.OPEN, Invoice.Status.UNCOLLECTIBLE):
        return "not_open"
    if invoice.subscription is None or invoice.subscription.collection != Subscription.Collection.AUTO_CHARGE:
        return "not_auto_charge"
    billing_account = invoice.account
    provider_account = provider_account_for(billing_account)
    if provider_account is None or not billing_account.payment_method_ref:
        return "no_method"
    provider = get_provider(provider_account.provider)
    if Capability.OFF_SESSION_CARD not in provider.capabilities(provider_account):
        return "unsupported"
    try:
        result = provider.charge_saved_method(
            provider_account,
            _invoice_data(invoice),
            customer_id=billing_account.provider_customer_id,
            method_ref=billing_account.payment_method_ref,
            idempotency_key=f"collect:{invoice.pk}:{invoice.attempt_count}",
        )
    except ProviderError as exc:
        if exc.retryable:
            raise
        result = None
        code = exc.code
    if result is None:
        status = PaymentStatus(
            reference=f"failed:{invoice.pk}:{invoice.attempt_count}",
            status=PaymentState.FAILED,
            amount=invoice.total - invoice.amount_paid,
            currency=invoice.currency,
            invoice_reference=_invoice_data(invoice).reference,
            failure_code=code,
        )
        return apply_status(provider_account, status, now=now)
    fetched = provider.fetch_payment(provider_account, result.reference)
    return apply_status(provider_account, fetched, now=now)


def collect_job(*, invoice: UUID, **payload: object) -> None:
    from .models import Invoice

    found = Invoice.objects.filter(pk=invoice).first()
    if found is not None and engine.billing_enabled():
        collect(found)


def enqueue_collect(invoice: Any) -> None:
    """After a renewal invoice is issued (after commit of its transaction, by the job queue)."""
    from skeleton.jobs.services import enqueue

    from .models import Subscription

    subscription = invoice.subscription
    if invoice.total <= 0 or subscription is None or subscription.collection != Subscription.Collection.AUTO_CHARGE:
        return
    enqueue(
        COLLECT_JOB,
        organization_id=invoice.organization_id,
        payload={"invoice": str(invoice.pk)},
        idempotency_key=f"collect:{invoice.pk}:{invoice.attempt_count}",
    )


def retry_collector(invoice: Any, now: datetime) -> None:
    """The dunning retry (#399): one more collection job for the new attempt number."""
    enqueue_collect(invoice)


def process_event(*, event: UUID, **payload: object) -> None:
    """``billing.process_event`` (global): fetch the payment a verified webhook named and apply it."""
    from skeleton.tenancy.context import system_context

    from .models import ProviderEvent

    record = ProviderEvent.objects.select_related("provider_account").filter(pk=event).first()
    if record is None or record.status != ProviderEvent.Status.RECEIVED:
        return
    if not record.payment_reference:
        record.status, record.outcome = ProviderEvent.Status.IGNORED, "no_payment"
        record.save()
        return
    provider_account = record.provider_account
    provider = get_provider(provider_account.provider)
    status = provider.fetch_payment(provider_account, record.payment_reference)
    parsed = parse_invoice_reference(status.invoice_reference)
    if parsed is None:
        record.status, record.outcome = ProviderEvent.Status.IGNORED, "foreign_reference"
        record.save()
        return
    with system_context(reason="billing:webhook", organization_id=parsed[0]):
        outcome = apply_status(provider_account, status)
    record.status = ProviderEvent.Status.PROCESSED if outcome != "amount_mismatch" else ProviderEvent.Status.FAILED
    record.outcome = outcome[:64]
    record.save()


def _pending(now: datetime):
    from .models import Payment

    return (
        Payment.objects.filter(status=Payment.Status.PENDING, created_at__lte=now - RECONCILE_AFTER)
        .exclude(provider="")
        .exclude(provider_reference="")
    )


def _provider_account(code, account_id):
    from .models import ProviderAccount

    accounts = ProviderAccount.objects.filter(provider=code, enabled=True)
    linked = accounts.filter(pk=account_id).first() if account_id else None
    return linked or accounts.order_by("-is_default", "created_at", "pk").first()


def _reconcile_one(payment, *, now: datetime, window: datetime | None = None) -> bool:
    from .models import Invoice

    pending = _pending(min(now, window) if window else now).filter(pk=payment)
    fields = ("provider", "provider_reference", "invoice_id", "invoice__account__provider_account_id")
    original = pending.values_list(*fields).first()
    if original is None:
        return False
    code, reference, invoice_id, account_id = original
    account = _provider_account(code, account_id)
    if account is None:
        return False
    try:
        status = get_provider(code).fetch_payment(account, reference)
    except ProviderError as exc:
        if window is not None and exc.retryable:
            raise
        return False
    if status.reference != reference or parse_invoice_reference(status.invoice_reference) != (
        engine._organization_id(),
        invoice_id,
    ):
        return False
    with transaction.atomic():
        # Match apply_status's lock order. A webhook may have settled this invoice
        # or the billing account may have changed during the remote read.
        if not Invoice.objects.select_for_update().filter(pk=invoice_id).exists():
            return False
        locked = pending.select_related("invoice__account").select_for_update().first()
        if (
            locked is None
            or (
                locked.provider,
                locked.provider_reference,
                locked.invoice_id,
                locked.invoice.account.provider_account_id,
            )
            != original
        ):
            return False
        current = _provider_account(code, account_id)
        if current is None or (current.pk, current.revision) != (account.pk, account.revision):
            return False
        apply_status(account, status, now=now)
    return True


def reconcile(*, now: datetime | None = None) -> int:
    """Synchronous callers keep the complete pass, without materializing every payment."""
    from skeleton.common.keyset import iter_values

    now = engine._now(now)
    ids = iter_values(_pending(now), "pk", size=RECONCILE_BATCH)
    return sum(_reconcile_one(pk, now=now) for (pk,) in ids)


def _window_start(window: str) -> datetime:
    return datetime.strptime(window, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def reconcile_job(*, window: str, after=None) -> None:
    """Dispatch one page. Its children and continuation commit together, before any provider I/O."""
    from skeleton.jobs.services import enqueue

    if not engine.billing_enabled():
        return
    pending = _pending(_window_start(window))
    if after is not None:
        pending = pending.filter(pk__gt=after)
    ids = list(pending.order_by("pk").values_list("pk", flat=True)[: RECONCILE_BATCH + 1])
    for payment in ids[:RECONCILE_BATCH]:
        enqueue(
            RECONCILE_PAYMENT,
            organization_id=engine._organization_id(),
            payload={"window": window, "payment": payment},
            idempotency_key=f"payment:{window}:{payment}",
        )
    if len(ids) > RECONCILE_BATCH:
        cursor = ids[RECONCILE_BATCH - 1]
        enqueue(
            RECONCILE_PAGE,
            organization_id=engine._organization_id(),
            payload={"window": window, "after": cursor},
            idempotency_key=f"page:{window}:{cursor}",
        )


def reconcile_payment_job(*, window: str, payment: str) -> None:
    if engine.billing_enabled():
        _reconcile_one(payment, now=engine._now(None), window=_window_start(window))


def register_payment_jobs(*, enabled: bool) -> None:
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    from .dunning import register_collector

    register_job_type(
        JobType(COLLECT_JOB, collect_job, {"invoice": "uuid"}, run_as="system", max_attempts=5, owner_app="sk_billing")
    )
    register_job_type(
        JobType(
            PROCESS_JOB,
            process_event,
            {"event": "uuid"},
            run_as="system",
            max_attempts=8,
            scope="global",
            owner_app="sk_billing",
        )
    )
    register_job_type(
        JobType(
            RECONCILE_JOB, reconcile_job, {"window": "str"}, run_as="system", max_attempts=3, owner_app="sk_billing"
        )
    )
    register_job_type(
        JobType(
            RECONCILE_PAGE,
            reconcile_job,
            {"window": "str", "after": "uuid"},
            run_as="system",
            max_attempts=3,
            owner_app="sk_billing",
        )
    )
    register_job_type(
        JobType(
            RECONCILE_PAYMENT,
            reconcile_payment_job,
            {"window": "str", "payment": "uuid"},
            run_as="system",
            max_attempts=3,
            owner_app="sk_billing",
        )
    )
    register_collector(retry_collector)
    engine.register_after_issue(enqueue_collect)
    if enabled:
        register_periodic("billing-reconcile", RECONCILE_JOB, every=timedelta(minutes=30))
