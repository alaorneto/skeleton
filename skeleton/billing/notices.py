"""Billing notifications (#399): mandatory, to the organization's administrators, once per step.

Each type has no target table (billing tables have no record-level authorization): the
fan-out re-checks that each person still administers the organization (``authorize``), and
``open_url`` leads to the billing area. ``dedupe_key`` makes every step happen once, even when
the job runs again.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from django.utils.translation import gettext_lazy

FIELDS = ("number", "total", "currency", "due_at", "state", "trial_end", "first_invoice_at")
# The usage threshold (#525): only the meter code and the numbers, never a key or a person.
USAGE_THRESHOLD = "billing.usage_threshold"
USAGE_FIELDS = ("meter", "used", "limit", "threshold", "period_start")
THRESHOLDS = (80, 100)
TYPES = {
    "billing.trial_ending": (
        gettext_lazy("Período de avaliação terminando"),
        gettext_lazy("Quando o período de avaliação está perto do fim"),
        gettext_lazy("Seu período de avaliação termina em {trial_end}"),
        gettext_lazy("A primeira fatura de {organizacao} será emitida em {first_invoice_at}."),
    ),
    "billing.invoice_issued": (
        gettext_lazy("Nova fatura"),
        gettext_lazy("Quando uma fatura é emitida"),
        gettext_lazy("Nova fatura {number}"),
        gettext_lazy("Valor: {total}. Vencimento: {due_at}."),
    ),
    "billing.invoice_overdue": (
        gettext_lazy("Fatura em atraso"),
        gettext_lazy("Quando uma fatura vence sem pagamento"),
        gettext_lazy("A fatura {number} está em atraso"),
        gettext_lazy("Valor: {total}, vencida em {due_at}. Regularize para evitar restrições."),
    ),
    "billing.payment_failed": (
        gettext_lazy("Pagamento recusado"),
        gettext_lazy("Quando uma cobrança é recusada"),
        gettext_lazy("Pagamento da fatura {number} recusado"),
        gettext_lazy("Valor: {total}. Confira a forma de pagamento."),
    ),
    "billing.payment_received": (
        gettext_lazy("Pagamento confirmado"),
        gettext_lazy("Quando um pagamento é confirmado"),
        gettext_lazy("Pagamento da fatura {number} confirmado"),
        gettext_lazy("Valor: {total}."),
    ),
    "billing.access_restricted": (
        gettext_lazy("Organização em modo somente leitura"),
        gettext_lazy("Quando a falta de pagamento restringe a organização"),
        gettext_lazy("{organizacao} está em modo somente leitura"),
        gettext_lazy("Há faturas em atraso. Regularize o pagamento para voltar a editar."),
    ),
    "billing.access_suspended": (
        gettext_lazy("Organização suspensa"),
        gettext_lazy("Quando a falta de pagamento suspende a organização"),
        gettext_lazy("{organizacao} foi suspensa"),
        gettext_lazy("O acesso foi suspenso por falta de pagamento."),
    ),
}


def _fields():
    from skeleton.notifications.registry import NotificationField

    return (
        NotificationField("number", gettext_lazy("Número da fatura")),
        NotificationField("total", gettext_lazy("Valor"), kind="money", currency_field="currency"),
        NotificationField("due_at", gettext_lazy("Vencimento"), kind="date"),
        NotificationField("trial_end", gettext_lazy("Fim da avaliação"), kind="date"),
        NotificationField("first_invoice_at", gettext_lazy("Primeira fatura"), kind="date"),
    )


def _usage_fields():
    from skeleton.notifications.registry import NotificationField

    return (
        NotificationField("meter", gettext_lazy("Medidor")),
        NotificationField("used", gettext_lazy("Uso"), kind="number"),
        NotificationField("limit", gettext_lazy("Limite"), kind="number"),
        NotificationField("threshold", gettext_lazy("Percentual"), kind="number"),
        NotificationField("period_start", gettext_lazy("Início do período"), kind="date"),
    )


def _authorize(user: Any, notification: Any) -> bool:
    from skeleton.access.capabilities import BILLING_VIEW, has_capability

    return has_capability(user, BILLING_VIEW)


def _open_url(user: Any, row: Any) -> str | None:
    from django.urls import NoReverseMatch, reverse

    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    for name in ("billing-overview", "web:dashboard"):
        try:
            return reverse(name, kwargs={"organization_id": organization_id})
        except NoReverseMatch:
            continue
    return None


def register_notices() -> None:
    from skeleton.notifications.registry import NotificationType, register_notification_type

    from .engine import register_after_issue, register_after_payment

    register_after_issue(invoice_issued)
    register_after_payment(payment_received)

    register_notification_type(
        NotificationType(
            USAGE_THRESHOLD,
            gettext_lazy("Uso de medidor perto do limite"),
            payload_fields=USAGE_FIELDS,
            default_channels=("in_app", "email"),
            owner_app="sk_billing",
            open_url=_open_url,
            authorize=_authorize,
            context="platform",
            description=gettext_lazy("Quando um medidor de uso chega a 80% ou 100% do limite"),
            fields=_usage_fields(),
            title=gettext_lazy("O uso de {meter} chegou a {threshold}% do limite"),
            body=gettext_lazy("{used} de {limit} no período iniciado em {period_start}."),
        )
    )
    for code, (label, description, title, body) in TYPES.items():
        register_notification_type(
            NotificationType(
                code,
                label,
                payload_fields=FIELDS,
                default_channels=("in_app", "email"),
                mandatory=True,
                owner_app="sk_billing",
                open_url=_open_url,
                authorize=_authorize,
                context="platform",
                description=description,
                fields=_fields(),
                title=title,
                body=body,
            )
        )


def _notify(code: str, *, dedupe_key: str, **payload: Any) -> None:
    from skeleton.access.models import Role
    from skeleton.notifications.services import Recipients, notify

    admins = Role.objects.filter(code="organization_admin").values_list("pk", flat=True).first()
    if admins is None:
        return
    notify(code, recipients=Recipients(roles=(admins,)), payload=payload, dedupe_key=dedupe_key[:200])


def _invoice(invoice: Any) -> dict[str, Any]:
    return {
        "number": invoice.number,
        "total": invoice.total,
        "currency": invoice.currency,
        "due_at": invoice.due_at.isoformat(),
    }


def invoice_issued(invoice: Any) -> None:
    if invoice.total > 0:
        _notify("billing.invoice_issued", dedupe_key=f"invoice:{invoice.pk}:issued", **_invoice(invoice))


def invoice_overdue(invoice: Any) -> None:
    _notify("billing.invoice_overdue", dedupe_key=f"invoice:{invoice.pk}:overdue", **_invoice(invoice))


def payment_failed(invoice: Any, *, attempt: int) -> None:
    _notify("billing.payment_failed", dedupe_key=f"invoice:{invoice.pk}:failed:{attempt}", **_invoice(invoice))


def payment_received(invoice: Any) -> None:
    if invoice.total > 0:
        _notify("billing.payment_received", dedupe_key=f"invoice:{invoice.pk}:paid", **_invoice(invoice))


def access_changed(billing_account: Any, *, previous: str, now: datetime) -> None:
    state = billing_account.access_state
    if state not in ("restricted", "suspended"):
        return
    _notify(
        f"billing.access_{state}",
        dedupe_key=f"account:{billing_account.pk}:{state}:{now.date().isoformat()}",
        state=state,
    )


def trial_ending(*, now: datetime, days: int) -> None:
    from . import engine

    subscription = engine.current_subscription()
    if subscription is None or subscription.status != "trialing" or subscription.trial_end is None:
        return
    if now < subscription.trial_end <= now + timedelta(days=days):
        _notify(
            "billing.trial_ending",
            dedupe_key=f"subscription:{subscription.pk}:trial:{subscription.trial_end.date().isoformat()}",
            trial_end=subscription.trial_end.isoformat(),
            # The renewal at the end of the free period issues the first invoice (#1036).
            first_invoice_at=subscription.current_period_end.isoformat(),
        )


def crossed(before: int, after: int, limit: int | None) -> tuple[int, ...]:
    """The thresholds (percent of ``limit``) that a change from ``before`` to ``after`` crossed upward."""
    if not limit or after <= before:
        return ()
    return tuple(step for step in THRESHOLDS if before * 100 < step * limit <= after * 100)


def usage_threshold(meter: str, *, before: int, after: int, limit: int | None, period_start: datetime) -> None:
    """Tell the organization's administrators once per meter, period and threshold crossed (#525)."""
    for step in crossed(before, after, limit):
        _notify(
            USAGE_THRESHOLD,
            dedupe_key=f"usage:{meter}:{period_start.isoformat()}:{step}",
            meter=meter,
            used=after,
            limit=limit,
            threshold=step,
            period_start=period_start.isoformat(),
        )
