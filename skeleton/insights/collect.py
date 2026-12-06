"""Collect the figures of one organization and of the instance (#710).

``refresh_organization`` runs in the system context of one organization (a job, one
transaction): it counts members, external people and service accounts, reads the effective
apps, the storage, the billing summary and the registered app metrics, and writes the global
``OrganizationSnapshot`` only when something changed. ``refresh_metrics`` sums the snapshots
into ``InstanceMetric`` for one UTC day.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.utils import timezone

from skeleton.common.logging import security_event

logger = logging.getLogger("skeleton.insights")

DEFAULT_RETENTION_DAYS = 800
MIN_RETENTION_DAYS = 400
RESERVED_METRIC_PREFIXES = frozenset({"organizations", "members", "storage", "apps", "suites", "billing"})
METRIC_PREFIX_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")
METRIC_CODE_RE = re.compile(r"^[a-z0-9_.]{1,120}\Z")
_collectors: dict[str, Callable[[UUID], dict[str, int]]] = {}


def register_instance_metric(code_prefix: str, collector: Callable[[UUID], dict[str, int]]) -> None:
    """An app adds metrics ``<code_prefix>.<name>`` summed over the organizations (in each one's context)."""
    if not isinstance(code_prefix, str) or not METRIC_PREFIX_RE.fullmatch(code_prefix):
        raise ValueError(f"Invalid metric prefix: {code_prefix!r}.")
    if code_prefix in RESERVED_METRIC_PREFIXES:
        raise ValueError(f"Reserved metric prefix: {code_prefix!r}.")
    existing = _collectors.get(code_prefix)
    if existing is not None and existing is not collector:
        raise ValueError(f"Metrics of {code_prefix} are already registered.")
    _collectors[code_prefix] = collector


def _metric_code(prefix: str, name: Any) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError(f"Invalid metric name: {name!r}.")
    code = name if name.startswith(prefix + ".") else f"{prefix}.{name}"
    if not _is_valid_app_metric_code(code):
        raise ValueError(f"Invalid metric code: {code!r}.")
    return code


def _is_valid_app_metric_code(code: Any) -> bool:
    if not isinstance(code, str) or not METRIC_CODE_RE.fullmatch(code):
        return False
    return code.split(".", 1)[0] not in RESERVED_METRIC_PREFIXES


def suite_metric_code(suite_id: str) -> str | None:
    """``suites.<id>.organizations`` (#1151), with the hyphens of the suite id as underscores.

    None when the code would not fit a metric code (a suite id longer than 99 characters).
    """
    code = f"suites.{suite_id.replace('-', '_')}.organizations"
    return code if METRIC_CODE_RE.fullmatch(code) else None


def _active_suites(states: dict[str, Any]) -> list[dict[str, Any]]:
    """The suites on in the organization of the context, with their effective optional members."""
    from skeleton.system.suites import suite_states

    return [
        {
            "suite_id": suite["suite_id"],
            "optional": sorted(
                member["app_label"] for member in suite["members"] if member["optional"] and member["effective"]
            ),
        }
        for suite in suite_states(states)
        if suite["effective"]
    ]


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return start, start + timedelta(days=1)


def collect_organization(organization: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """The figures of the organization of the context (read only)."""
    from skeleton.accounts.models import AccountType
    from skeleton.billing.reporting import day_totals, organization_billing_summary
    from skeleton.files.quota import quota_for, usage_for
    from skeleton.system.applications import application_states
    from skeleton.system.limits import MEMBERS, limit_status
    from skeleton.tenancy.models import ExternalAccess, Membership

    now = now or timezone.now()
    states = application_states()
    memberships = Membership.objects.filter(is_active=True)
    quota, _ = quota_for(organization.pk)
    today = now.astimezone(UTC).date()
    daily = {}
    for day in (today - timedelta(days=1), today):
        start, end = _day_bounds(day)
        daily[day.isoformat()] = day_totals(start=start, end=end)
    app_metrics: dict[str, int] = {}
    for prefix, collector in sorted(_collectors.items()):
        try:
            items = list((collector(organization.pk) or {}).items())
        except Exception as error:  # noqa: BLE001 - isolate failing app metric collector
            security_event(
                "insights.collector_failed",
                level=logging.ERROR,
                source=f"insights:{prefix}",
                exc_info=error,
                error_class=type(error).__name__[:128],
            )
            continue
        for name, value in items:
            try:
                code = _metric_code(prefix, name)
                amount = int(value)
            except (TypeError, ValueError):
                security_event(
                    "insights.metric_invalid",
                    level=logging.WARNING,
                    source=f"insights:{prefix}",
                    reason_code="invalid_metric",
                )
                continue
            app_metrics[code] = amount
    return {
        "name": organization.name,
        "slug": organization.slug,
        "is_active": bool(organization.is_active and organization.deleted_at is None),
        "organization_created_at": organization.created_at,
        "members_active": memberships.filter(user__account_type=AccountType.HUMAN).count(),
        "members_limit": limit_status(MEMBERS).limit,
        "external_people": ExternalAccess.objects.filter(is_active=True).count(),
        "service_accounts": memberships.filter(user__account_type=AccountType.SERVICE).count(),
        "apps_effective": sorted(
            label for label, state in states.items() if state["effective"] and not state["library"]
        ),
        "suites_active": _active_suites(states),
        "storage_bytes_used": int(usage_for(organization.pk).bytes_used),
        "storage_quota_bytes": quota,
        "storage_location_code": _location_code(organization.pk),
        "bundle_code": _bundle_code(organization.pk),
        "billing": organization_billing_summary(now=now),
        "daily": daily,
        "app_metrics": app_metrics,
    }


def _bundle_code(organization_id: Any) -> str:
    """The code of the organization's base package (#714, #1032).

    The add-ons are not in the snapshot: ``OrganizationSnapshot`` has no free field for them
    (``billing``, ``daily`` and ``app_metrics`` have their own shape), and adding one needs a
    migration of ``sk_insights`` and a new field of the platform API.
    """
    from skeleton.system.bundles import bundle_of

    bundle = bundle_of(organization_id)
    return bundle.code if bundle is not None else ""


def _location_code(organization_id: Any) -> str:
    from skeleton.files.locations import location_for

    location = location_for(organization_id)
    return location.code if location is not None else ""


def refresh_organization(**_: Any) -> str:
    """Job (system context of one organization): rewrite its snapshot only when a value changed."""
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Organization

    from .models import OrganizationSnapshot

    organization = Organization.all_objects.get(pk=current_context().organization_id)
    values = collect_organization(organization)
    now = timezone.now()
    row = OrganizationSnapshot.all_objects.filter(subject_organization_id=organization.pk).first()
    if row is None:
        OrganizationSnapshot(subject_organization=organization, refreshed_at=now, **values).save()
        return "created"
    changed = {name for name, value in values.items() if getattr(row, name) != value}
    if not changed:
        return "unchanged"
    for name in changed:
        setattr(row, name, values[name])
    row.refreshed_at = now
    row.data_version += 1
    row.save(update_fields={*changed, "refreshed_at", "data_version"})
    return "updated"


def refresh_metrics(day: date) -> int:
    """Sum the snapshots into the metrics of ``day`` (UTC); returns how many rows were written."""
    from skeleton.tenancy.models import Organization

    from .models import InstanceMetric, OrganizationSnapshot

    org_active = {
        org_id: bool(is_active and deleted_at is None)
        for org_id, is_active, deleted_at in Organization.all_objects.values_list("pk", "is_active", "deleted_at")
    }
    now = timezone.now()
    snapshots = list(OrganizationSnapshot.all_objects.all())
    _, end = _day_bounds(day)
    values: dict[tuple[str, str], int] = {}

    def add(code: str, amount: int, currency: str = "") -> None:
        values[(code, currency)] = values.get((code, currency), 0) + int(amount)

    for row in snapshots:
        currently_active = org_active.get(row.subject_organization_id, False)
        if row.is_active != currently_active:
            row.is_active = currently_active
            row.refreshed_at = now
            row.data_version += 1
            row.save(update_fields={"is_active", "refreshed_at", "data_version"})
        if row.organization_created_at >= end:
            continue
        add("organizations.total", 1)
        if row.organization_created_at.astimezone(UTC).date() == day:
            add("organizations.created", 1)
        add("storage.bytes", row.storage_bytes_used)
        if row.is_active:
            add("organizations.active", 1)
            add("members.total", row.members_active)
            for label in row.apps_effective:
                add(f"apps.{label}.organizations", 1)
            for suite in row.suites_active or []:
                code = suite_metric_code(str(suite.get("suite_id", "")))
                if code is not None:
                    add(code, 1)
            for code, amount in (row.app_metrics or {}).items():
                if _is_valid_app_metric_code(code):
                    add(code, amount)
        billing = row.billing or {}
        if billing:
            currency = billing.get("currency", "")
            if row.is_active:
                add("billing.mrr", billing.get("mrr", 0), currency)
            add("billing.open", billing.get("open_amount", 0), currency)
            add("billing.overdue", billing.get("overdue_amount", 0), currency)
            if row.is_active:
                if billing.get("subscription_status"):
                    add(f"billing.subscriptions.{billing['subscription_status']}", 1)
                if billing.get("access_state"):
                    add(f"billing.access.{billing['access_state']}", 1)
        for code, by_currency in ((row.daily or {}).get(day.isoformat()) or {}).items():
            for currency, amount in by_currency.items():
                add(code, amount, currency)
    existing = {(row.code, row.currency): row for row in InstanceMetric.all_objects.filter(day=day)}
    written = 0
    for (code, currency), value in sorted(values.items()):
        row = existing.pop((code, currency), None)
        if row is None:
            InstanceMetric(day=day, code=code, currency=currency, value=value).save()
            written += 1
        elif row.value != value:
            row.value = value
            row.save(update_fields={"value"})
            written += 1
    for row in existing.values():
        if row.value != 0:
            row.value = 0
            row.save(update_fields={"value"})
            written += 1
    return written


def retention_days() -> int:
    return max(int(getattr(settings, "SKELETON_INSIGHTS_RETENTION_DAYS", DEFAULT_RETENTION_DAYS)), MIN_RETENTION_DAYS)


def daily(**_: Any) -> dict[str, int]:
    """Global job at 00:20 UTC: close the previous day, rewrite today and apply the retention."""
    from .models import InstanceMetric

    today = timezone.now().astimezone(UTC).date()
    written = refresh_metrics(today - timedelta(days=1)) + refresh_metrics(today)
    cutoff = today - timedelta(days=retention_days())
    deleted, _ = InstanceMetric.all_objects.filter(day__lt=cutoff).delete()
    return {"written": written, "deleted": deleted}


def hourly_metrics(**_: Any) -> int:
    """Global job: today's metrics from the latest snapshots."""
    return refresh_metrics(timezone.now().astimezone(UTC).date())
