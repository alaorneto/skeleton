"""The billing entitlement policy (#396), registered in the core hooks of ``skeleton.common.entitlements``.

What an organization may use comes from its packages (#1034) and its billing standing:

- **Apps:** an app that is in some live package (``AppBundle.apps``, base package or add-on) is
  paid. The organization is entitled to it while one of its packages in force brings it
  (``product_packages.package_apps``). An app in no package is free and never closed by billing.
  The platform offers the packages' apps to every organization and the package decides who
  may use them; the activation stays when a package leaves, so contracting it again opens it.
- **Access:** the account's ``access_state``, kept by the dunning job (#399).
- **Storage:** ``NO_OPINION``: the packages' allowance applies (``skeleton.files.quota``).
- **Limits:** not here: the packages are one source of the core's organization limits (#1032).
- **Exempt routes:** the billing pages, for who holds ``billing.manage`` (#404).

With billing off (``SKELETON_BILLING_ENABLED``) every answer allows everything. The summary is
memoized for the current request and dropped by every billing write (``engine.forget``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from skeleton.common.entitlements import NO_OPINION, AccessLevel
from skeleton.tenancy.context import current_context, request_cache

from .engine import MEMO_KEY, billing_enabled


@dataclass(frozen=True)
class Summary:
    paid_apps: frozenset[str]
    entitled: frozenset[str]
    access: AccessLevel
    storage: int | None | object


def _summary(organization_id: UUID) -> Summary | None:
    if not billing_enabled():
        return None
    cache = request_cache()
    key = (MEMO_KEY, current_context().using, organization_id)
    if cache is not None and key in cache:
        return cache[key]
    summary = _load(organization_id)
    if cache is not None:
        cache[key] = summary
    return summary


def paid_apps() -> frozenset[str]:
    """Apps of every live package, base or add-on: global, no organization data."""
    from skeleton.system.models import AppBundle
    from skeleton.system.product_packages import bundle_apps

    return frozenset(label for bundle in AppBundle.objects.all() for label in bundle_apps(bundle))


def _load(organization_id: UUID) -> Summary:
    from skeleton.system.product_packages import organization_packages, package_apps

    from .engine import account

    paid = paid_apps()
    if current_context().organization_id != organization_id:
        # The billing rows of another organization are not readable here: fail closed on paid apps.
        return Summary(paid, frozenset(), AccessLevel.ACTIVE, NO_OPINION)
    billing_account = account()
    access = AccessLevel(billing_account.access_state) if billing_account else AccessLevel.ACTIVE
    entitled = frozenset(package_apps(organization_packages(organization_id)))
    # The packages' allowance applies (#1032); billing's MB above it is #1037.
    return Summary(paid, entitled, access, NO_OPINION)


class BillingPolicy:
    def entitled_apps(self, organization_id: UUID, app_labels: tuple[str, ...]) -> dict[str, bool]:
        summary = _summary(organization_id)
        if summary is None:
            return dict.fromkeys(app_labels, True)
        return {label: label not in summary.paid_apps or label in summary.entitled for label in app_labels}

    def organization_access(self, organization_id: UUID) -> AccessLevel:
        summary = _summary(organization_id)
        return AccessLevel.ACTIVE if summary is None else summary.access

    def storage_quota(self, organization_id: UUID) -> int | None | object:
        summary = _summary(organization_id)
        return NO_OPINION if summary is None else summary.storage

    def may_use_exempt_routes(self, organization_id: UUID, user: Any) -> bool:
        from skeleton.access.capabilities import BILLING_MANAGE, has_capability

        if current_context().organization_id != organization_id or user is None or not user.is_authenticated:
            return False
        return has_capability(user, BILLING_MANAGE)


POLICY = BillingPolicy()
