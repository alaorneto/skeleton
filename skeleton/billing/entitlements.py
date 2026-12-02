"""The billing entitlement policy (#396), registered in the core hooks of ``skeleton.common.entitlements``.

What an organization may use comes from its packages (#1034) and its billing standing:

- **Apps:** an app that is in some live package (``AppBundle.apps``, base package or add-on) is
  paid. The organization is entitled to it while one of its packages in force brings it
  (``product_packages.package_apps``). An app in no package is free and never closed by billing.
  The platform offers the packages' apps to every organization and the package decides who
  may use them; the activation stays when a package leaves, so contracting it again opens it.
- **Access:** the account's ``access_state``, kept by the dunning job (#399).
- **Storage:** unlimited (``None``) while the base package sells MB above its storage allowance
  and the subscription is paying (``extras.billing_extras``, #1037): the MB above it are billed.
  With GB contracted (#1085) and the packages setting an allowance, the allowance plus them.
  Otherwise ``NO_OPINION``: the packages' allowance applies (``skeleton.files.quota``). The
  platform's ``StorageQuota`` wins either way.
- **Limits:** not here: the packages are one source of the core's organization limits (#1032);
  billing's source ``billing`` (``extras.member_limit_source``) reads ``extra_members`` here.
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
    # The base package sells members above its members allowance and the subscription pays (#1037).
    extra_members: bool = False
    # Members and bytes contracted above the packages' allowance (#1085).
    contracted_members: int = 0
    contracted_bytes: int = 0
    # The organization's caps on the automatic excess (#1086); ``None``: no cap.
    members_cap: int | None = None
    storage_capped: bool = False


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
    from skeleton.system.product_packages import (
        included_members,
        included_storage_bytes,
        organization_packages,
        package_apps,
    )

    from .engine import GB, account, clock, contracted, current_subscription
    from .extras import billing_extras

    paid = paid_apps()
    if current_context().organization_id != organization_id:
        # The billing rows of another organization are not readable here: fail closed on paid apps.
        return Summary(paid, frozenset(), AccessLevel.ACTIVE, NO_OPINION)
    billing_account = account()
    access = AccessLevel(billing_account.access_state) if billing_account else AccessLevel.ACTIVE
    packages = organization_packages(organization_id)
    entitled = frozenset(package_apps(packages))
    # Members and MB above the packages' allowance are billed instead of refused (#1037), only
    # when the packages set that allowance; otherwise the allowance (or the default) applies.
    subscription = current_subscription()
    now = clock()
    extra_member, extra_mb = billing_extras(subscription, at=now)
    quantities = contracted(subscription, at=now)
    contracted_bytes = quantities["storage"] * GB
    allowance = included_storage_bytes(packages)
    storage: int | None | object = NO_OPINION
    storage_cap = subscription.storage_overage_cap_bytes if subscription is not None else None
    members_cap = subscription.members_overage_cap if subscription is not None else None
    if extra_mb is not None and allowance is not None:
        # The excess is billed; the organization's cap, when it set one, stops it (#1086).
        storage = None if storage_cap is None else allowance + contracted_bytes + storage_cap
    elif contracted_bytes and allowance is not None:
        storage = allowance + contracted_bytes
    extra_members = extra_member is not None and included_members(packages) is not None
    return Summary(
        paid,
        entitled,
        access,
        storage,
        extra_members,
        quantities["members"],
        contracted_bytes,
        members_cap if extra_members else None,
        extra_mb is not None and allowance is not None and storage_cap is not None,
    )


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

    def storage_capped(self, organization_id: UUID) -> bool:
        summary = _summary(organization_id)
        return summary is not None and summary.storage_capped

    def may_use_exempt_routes(self, organization_id: UUID, user: Any) -> bool:
        from skeleton.access.capabilities import BILLING_MANAGE, has_capability

        if current_context().organization_id != organization_id or user is None or not user.is_authenticated:
            return False
        return has_capability(user, BILLING_MANAGE)


POLICY = BillingPolicy()
