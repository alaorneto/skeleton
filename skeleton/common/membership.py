"""The owner membership check of ``SecuredRecord`` (#976): a seam filled by ``skeleton.tenancy``.

``SecuredRecord.clean`` refuses an owner without an active membership in the record's
organization. Memberships live in ``skeleton.tenancy``, which ``skeleton/common`` does not import
(rule R1), so tenancy registers the check in ``AppConfig.ready()``. Without a registration the
check fails closed: it raises ``ImproperlyConfigured`` instead of accepting the owner.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

from django.core.exceptions import ImproperlyConfigured

# (database alias, organization, person) -> the person has an active membership there.
OwnerMembershipCheck = Callable[[str, UUID, UUID], bool]

_check: OwnerMembershipCheck | None = None


def register_owner_membership_check(check: OwnerMembershipCheck) -> None:
    """Register the single check (``skeleton.tenancy`` in ``ready()``); a different second one is refused."""
    global _check
    if _check is not None and _check is not check:
        raise ValueError("An owner membership check is already registered.")
    _check = check


def owner_has_active_membership(*, using: str, organization_id: UUID, user_id: UUID) -> bool:
    """Whether ``user_id`` may own records of ``organization_id``; raises while nothing is registered."""
    if _check is None:
        raise ImproperlyConfigured(
            "No owner membership check is registered: install skeleton.tenancy before validating records."
        )
    return bool(_check(using, organization_id, user_id))
