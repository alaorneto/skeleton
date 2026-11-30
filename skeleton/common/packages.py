"""Package policy hooks: when a change of package takes effect and what follows it (#1032).

An organization has one base package and any number of add-ons (``skeleton.system.product_packages``).
Without a registered policy every change takes effect now and nothing else is called: an
installation that does not sell the platform only uses packages for apps and allowances.
Billing (a subsystem that ``skeleton.system`` must not import, rule R2) registers its policy in
``ready()``: it answers when a change takes effect (now, or at the end of the paid period), is
told of each change in the same transaction (to start, end or schedule subscription items) and
says whether it gates apps by entitlement (then billing, not the package, closes a paid app).

Pure Python, no ``skeleton.*`` import (rule R1).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

# The kinds of PackageChange.
BASE = "base"
BASE_SCHEDULED = "base_scheduled"
BASE_UNSCHEDULED = "base_unscheduled"
ADDON_ADDED = "addon_added"
ADDON_REMOVED = "addon_removed"
ADDON_REMOVAL_SCHEDULED = "addon_removal_scheduled"
ADDON_REMOVAL_UNSCHEDULED = "addon_removal_unscheduled"
CHANGE_KINDS = frozenset(
    {
        BASE,
        BASE_SCHEDULED,
        BASE_UNSCHEDULED,
        ADDON_ADDED,
        ADDON_REMOVED,
        ADDON_REMOVAL_SCHEDULED,
        ADDON_REMOVAL_UNSCHEDULED,
    }
)


@dataclass(frozen=True)
class PackageChange:
    """One change of an organization's packages, as written.

    ``bundle_id`` is the package that changed (the new base, the add-on); ``previous_bundle_id``
    the base it replaces (``None`` otherwise); ``at`` when it takes effect (the scheduled instant
    for ``*_scheduled``). ``applied_schedule`` is true when ``system.packages_due`` applies a
    change the policy had already scheduled (it is not asked again).
    """

    kind: str
    bundle_id: UUID
    previous_bundle_id: UUID | None
    at: datetime
    applied_schedule: bool = False

    def __post_init__(self) -> None:
        if self.kind not in CHANGE_KINDS:
            raise ValueError(f"Unknown package change kind: {self.kind!r}.")


class PackagePolicy(Protocol):
    def change_effective_at(
        self, organization_id: UUID, *, old_bundle_id: UUID | None, new_bundle_id: UUID, now: datetime
    ) -> datetime | None:
        """``None``: the base package changes now; a datetime: the change is scheduled for that instant."""

    def removal_effective_at(self, organization_id: UUID, *, bundle_id: UUID, now: datetime) -> datetime | None:
        """``None``: the add-on leaves now; a datetime: it leaves at that instant."""

    def after_change(self, organization_id: UUID, change: PackageChange) -> None:
        """Called in the same transaction after the change is written (billing starts or ends items)."""

    def gates_apps(self) -> bool:
        """True when the policy decides app access by entitlement (billing on).

        Then an app entering a package is activated by ``activate_for_entitlement`` and one
        leaving is not deactivated: the entitlement closes it and keeps its activation.
        """


_policy: PackagePolicy | None = None


def register_package_policy(policy: PackagePolicy) -> None:
    """Register the single package policy (in ``AppConfig.ready``); the same one again is a no-op."""
    global _policy
    if _policy is not None and _policy is not policy:
        raise RuntimeError("A package policy is already registered.")
    _policy = policy


def package_policy() -> PackagePolicy | None:
    return _policy


@contextmanager
def package_policy_override(policy: PackagePolicy | None) -> Iterator[None]:
    """Use ``policy`` (or none) for the duration of the block; tests only."""
    global _policy
    previous = _policy
    _policy = policy
    try:
        yield
    finally:
        _policy = previous


def gates_apps() -> bool:
    """Whether the registered policy gates apps by entitlement; ``False`` without a policy."""
    return _policy is not None and bool(_policy.gates_apps())
