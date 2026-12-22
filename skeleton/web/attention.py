"""What waits for a decision of who administers the organization: "Precisa de você" (#1484).

The home and the overview of the settings show the same rows, each one only to who passes the gate
of the screen that solves it: requests to join (``admission.decide``), invitations that expired
(``invitations.manage``), the overdue invoice (``billing.manage``, with billing on) and the steps of
processes nobody can take (who administers the flows). The rows only read; every action goes to a
view that authorizes again, with its own revision and CSRF. The page counts the kinds together with its
other counts, and only a kind with something waiting is read.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, ngettext

__all__ = ["attention_querysets", "attention_rows"]

# An invitation nobody used for longer than this left the home: the list of invitations keeps it.
EXPIRED_FOR = timedelta(days=30)
EXPIRED_ROWS = 3
NAMES = 2


def attention_querysets(request: Any, organization_id: Any) -> tuple[Any | None, ...]:
    """What may wait for this person, one queryset for each kind, to count with the rest of the page.

    ``None`` for a kind whose gate the person does not pass. The count only says whether there is
    something to read: an open step in a queue still has to be compared with who is in the queue.
    """
    from skeleton.access.capabilities import ADMISSION_DECIDE, BILLING_MANAGE, FLOWS_MANAGE, INVITATIONS_MANAGE
    from skeleton.billing.reporting import overdue_invoices
    from skeleton.flows.responsibilities import queued_tasks
    from skeleton.tenancy.admission import pending_requests

    from .navigation import navigation_facts

    facts = navigation_facts(request, request.user, organization_id)
    capabilities = facts["capabilities"]
    return (
        pending_requests() if ADMISSION_DECIDE in capabilities else None,
        overdue_invoices() if BILLING_MANAGE in capabilities else None,
        _expired() if INVITATIONS_MANAGE in capabilities else None,
        queued_tasks() if facts["is_admin"] or FLOWS_MANAGE in capabilities else None,
    )


def attention_rows(organization_id: Any, counts: Sequence[int], *, origin: str = "home") -> list[dict[str, Any]]:
    """The rows for ``components/action-list.html``, in the order the person should see them.

    ``counts``: the counts of ``attention_querysets``, in its order; a kind with nothing costs no query.
    ``origin`` (``home`` or ``settings``) is the page an action done right there comes back to.
    """

    def url(name: str, **kwargs: Any) -> str:
        return reverse(name, kwargs={"organization_id": organization_id, **kwargs})

    requests, invoices, invitations, steps = counts
    rows: list[dict[str, Any]] = []
    if requests:
        rows += _join_requests(url, requests)
    if invoices:
        rows += _overdue_invoice(url)
    if invitations:
        rows += _expired_invitations(url, invitations, origin)
    if steps:
        rows += _unanswered_steps(url)
    return rows


def _person(user: Any) -> str:
    """The name of someone who asked to join; the e-mail stays on the screen of the requests."""
    from .people import display_name

    return display_name(user) or gettext("Pessoa sem nome")


def _join_requests(url: Any, count: int) -> list[dict[str, Any]]:
    from skeleton.tenancy.admission import pending_requests

    names = [_person(item.user) for item in pending_requests().select_related("user__profile")[:NAMES]]
    more = count - len(names)
    if more > 0:
        detail = gettext("%(names)s e mais %(count)s") % {"names": ", ".join(names), "count": more}
    else:
        detail = gettext(" e ").join(names)
    title = ngettext("%(count)s pedido para entrar", "%(count)s pedidos para entrar", count)
    return [
        {
            "title": title % {"count": count},
            "detail": detail,
            "icon": "join_requests",
            "tone": "warning",
            "action": {"label": gettext("Decidir"), "url": url("web:join-requests"), "icon": "check-circle"},
        }
    ]


def _overdue_invoice(url: Any) -> list[dict[str, Any]]:
    from skeleton.billing.reporting import oldest_overdue_invoice
    from skeleton.flows.presentation import day_words

    from .templatetags.billing import money

    invoice = oldest_overdue_invoice()
    if invoice is None:
        return []
    amount = money(invoice["due"], invoice["currency"])
    return [
        {
            "title": gettext("Fatura %(number)s em atraso") % {"number": invoice["number"]},
            "detail": gettext("%(amount)s · venceu %(day)s") % {"amount": amount, "day": day_words(invoice["due_at"])},
            "icon": "billing",
            "tone": "danger",
            "badge": "past_due",
            "action": {
                "label": gettext("Pagar"),
                "url": url("billing-pay", invoice_id=invoice["id"]),
                "method": "post",
                "subject": invoice["number"],
            },
        }
    ]


def _expired() -> Any:
    """Invitations nobody used that expired lately, of who did not come in nor was invited again."""
    from skeleton.tenancy.models import Invitation, Membership

    now = timezone.now()
    answered = Membership.objects.filter(is_active=True).values("user__email")
    renewed = Invitation.objects.filter(accepted_at__isnull=True, expires_at__gt=now).values("email")
    return (
        Invitation.objects.filter(accepted_at__isnull=True, expires_at__lte=now, expires_at__gt=now - EXPIRED_FOR)
        .exclude(email__in=answered)
        .exclude(email__in=renewed)
        .order_by("-expires_at", "sysid")
    )


def _expired_invitations(url: Any, count: int, origin: str) -> list[dict[str, Any]]:
    from skeleton.flows.presentation import day_words

    if count > EXPIRED_ROWS:
        return [
            {
                "title": gettext("%(count)s convites vencidos") % {"count": count},
                "detail": gettext("As pessoas convidadas ainda não entraram"),
                "icon": "email",
                "tone": "warning",
                "action": {"label": gettext("Ver convites"), "url": url("web:access-list", resource="invitations")},
            }
        ]
    return [
        {
            "title": gettext("Convite vencido"),
            "detail": gettext("%(person)s ainda não entrou · venceu %(day)s")
            % {"person": item.name or item.email, "day": day_words(item.expires_at)},
            "icon": "email",
            "tone": "warning",
            "action": {
                "label": gettext("Reenviar"),
                "url": url("web:invitation-resend", sysid=item.pk),
                "icon": "refresh",
                "method": "post",
                "fields": {"revision": item.revision, "from": origin},
                "subject": item.name or item.email,
            },
        }
        for item in _expired()[:EXPIRED_ROWS]
    ]


def _unanswered_steps(url: Any) -> list[dict[str, Any]]:
    from skeleton.flows.responsibilities import unanswered_tasks

    found = unanswered_tasks()
    if not found:
        return []
    address = url("flows:operations")
    task, step, flow = found[0]
    where = gettext("%(step)s, em %(process)s") % {
        "step": step or gettext("Etapa"),
        "process": f"{flow} {task.instance.number}".strip(),
    }
    if len(found) == 1:
        title, detail, address = gettext("Etapa sem responsável"), where, f"{address}?task={task.pk}"
    else:
        title = gettext("Etapas sem responsável")
        detail = ngettext("%(where)s e mais %(count)s", "%(where)s e mais %(count)s", len(found) - 1)
        detail = detail % {"where": where, "count": len(found) - 1}
    return [
        {
            "title": title,
            "detail": detail,
            "icon": "flows",
            "tone": "warning",
            "action": {"label": gettext("Definir"), "url": address, "icon": "arrow-right"},
        }
    ]
