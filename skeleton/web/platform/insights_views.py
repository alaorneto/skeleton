"""The management figures of the instance (#710) at /platform/insights/: read only."""

from __future__ import annotations

from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_safe

from skeleton.system.app_registry import all_apps

from .guards import platform_page


def _overdue(rows):
    """The organizations that owe, the oldest debt first, with how many days it is late."""
    now, overdue = timezone.now(), []
    for row in rows:
        billing = row.billing or {}
        if not billing.get("overdue_amount"):
            continue
        due = parse_datetime(str(billing.get("oldest_due_at") or ""))
        row.overdue_days = (now - due).days if due is not None and timezone.is_aware(due) else None
        overdue.append(row)
    return sorted(overdue, key=lambda row: -(row.overdue_days or 0))


@platform_page(capability="inventory.read")
@require_safe
def insights(request):
    from skeleton.insights.models import OrganizationSnapshot

    rows = list(OrganizationSnapshot.all_objects.order_by("name"))
    by_currency: dict[str, dict[str, int]] = {}
    apps: dict[str, int] = {}
    for row in rows:
        billing = row.billing or {}
        if billing.get("currency"):
            totals = by_currency.setdefault(billing["currency"], {"mrr": 0, "open": 0, "overdue": 0})
            totals["mrr"] += int(billing.get("mrr") or 0)
            totals["open"] += int(billing.get("open_amount") or 0)
            totals["overdue"] += int(billing.get("overdue_amount") or 0)
        for label in row.apps_effective:
            apps[label] = apps.get(label, 0) + 1
    names = {app.app_label: str(app.label) for app in all_apps()}
    return render(
        request,
        "skeleton/web/platform/insights.html",
        {
            "platform_section": "insights",
            "total": len(rows),
            "active": sum(1 for row in rows if row.is_active),
            "members": sum(row.members_active for row in rows),
            "by_currency": sorted(by_currency.items()),
            "overdue": _overdue(rows),
            "apps": [
                {"label": label, "name": names.get(label, ""), "count": count}
                for label, count in sorted(apps.items(), key=lambda item: (-item[1], item[0]))
            ],
            "refreshed_at": max((row.refreshed_at for row in rows), default=None),
        },
    )
