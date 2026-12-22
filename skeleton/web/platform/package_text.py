"""What a package gives and costs, in one line, for the platform's organization pages (#1491)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.utils.translation import gettext, ngettext

from skeleton.web.templatetags.billing import megabytes, money


def allowance_text(bundle: Any) -> str:
    """``10 usuários e 500 MB`` (base package) or ``mais 5 usuários`` (add-on)."""
    from skeleton.system.models import AppBundle

    members, storage = bundle.included_members, bundle.included_storage_bytes
    if bundle.kind == AppBundle.Kind.ADDON:
        parts = [
            ngettext("mais %(n)s usuário", "mais %(n)s usuários", members) % {"n": members} if members else "",
            gettext("mais %(mb)s MB") % {"mb": megabytes(storage)} if storage else "",
        ]
        return gettext(" e ").join(part for part in parts if part) or gettext("só aplicativos")
    return gettext(" e ").join(
        (
            gettext("usuários sem limite")
            if members is None
            else ngettext("%(n)s usuário", "%(n)s usuários", members) % {"n": members},
            gettext("armazenamento padrão") if storage is None else gettext("%(mb)s MB") % {"mb": megabytes(storage)},
        )
    )


def fee_text(amount: int | None, currency: str) -> str:
    if amount is None:
        return gettext("sem preço")
    return gettext("%(price)s por mês") % {"price": money(amount, currency)} if amount else gettext("grátis")


def summaries(bundles: Iterable[Any]) -> dict[Any, str]:
    """``{bundle id: "10 usuários e 500 MB · 200,00 BRL por mês"}``, the prices in one query.

    Without billing the packages have no price to show.
    """
    from skeleton.billing.engine import billing_enabled, default_currency
    from skeleton.billing.packages import active_amounts

    rows = list(bundles)
    if not billing_enabled():
        return {row.pk: allowance_text(row) for row in rows}
    currency = default_currency()
    amounts = active_amounts([row.pk for row in rows], currency)
    return {row.pk: f"{allowance_text(row)} · {fee_text(amounts.get(row.pk), currency)}" for row in rows}
