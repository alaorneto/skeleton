"""What the platform's pages say about what an organization owes (#1491): plain sentences, never a code."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.utils import formats, timezone
from django.utils.translation import gettext

from skeleton.billing import standing
from skeleton.web.templatetags.billing import money


def day(value: datetime | None) -> str:
    return formats.date_format(timezone.localtime(value), "DATE_FORMAT") if value is not None else ""


def amounts(pairs: Any) -> str:
    """``[(95000, "BRL")]`` → ``950,00 BRL``; one amount per currency, never added together."""
    return " + ".join(str(money(amount, currency)) for amount, currency in pairs)


def next_step(row: Any, *, now: datetime | None = None) -> str:
    """What happens to the access next if nothing is paid: "Suspensa em 08/01/2027"."""
    now = now or timezone.now()
    if row.invoice_status and row.invoice_status != "open":
        return gettext("Assinatura encerrada; pagar a fatura libera o acesso")
    if row.payment_pending:
        return gettext("Pagamento em confirmação")
    held = row.access_override_until if row.access_override_until and row.access_override_until > now else None
    changes = standing.upcoming(row.oldest_due_at, now=now, override_until=held)
    if not changes:
        return ""
    text = {
        standing.RESTRICTED: gettext("Somente leitura em %(day)s"),
        standing.SUSPENDED: gettext("Suspensa em %(day)s"),
        standing.CANCELED: gettext("Assinatura cancelada em %(day)s"),
    }[changes[0].state] % {"day": day(changes[0].at)}
    if held is not None:
        return gettext("Prorrogada até %(day)s; depois, %(next)s") % {
            "day": day(held),
            "next": text[0].lower() + text[1:],
        }
    return text


def access_dates(row: Any, *, now: datetime | None = None) -> str:
    """The sentence of the top of the organization's billing: when the access changes without payment."""
    now = now or timezone.now()
    if row.invoice_status and row.invoice_status != "open":
        return gettext("A assinatura foi encerrada por falta de pagamento. Pagar a fatura libera o acesso de novo.")
    if row.payment_pending:
        return gettext("Há um pagamento em confirmação: o acesso não muda enquanto ele é conferido.")
    held = row.access_override_until if row.access_override_until and row.access_override_until > now else None
    days = {
        change.state: day(change.at) for change in standing.upcoming(row.oldest_due_at, now=now, override_until=held)
    }
    restricted, suspended, canceled = (
        days.get(state) for state in (standing.RESTRICTED, standing.SUSPENDED, standing.CANCELED)
    )
    if restricted and suspended:
        text = gettext(
            "Sem pagamento, o acesso fica só para leitura em %(restricted)s e suspenso em %(suspended)s."
        ) % {"restricted": restricted, "suspended": suspended}
    elif restricted:
        text = gettext("Sem pagamento, o acesso fica só para leitura em %(day)s.") % {"day": restricted}
    elif suspended:
        text = gettext("Sem pagamento, o acesso é suspenso em %(day)s.") % {"day": suspended}
    elif canceled:
        text = gettext("Sem pagamento, a assinatura é cancelada em %(day)s.") % {"day": canceled}
    else:
        return gettext("O acesso é revisto na próxima hora. Nenhum dado é apagado.")
    return text + " " + gettext("Nenhum dado é apagado.")
