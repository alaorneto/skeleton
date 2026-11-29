"""What ``skeleton.tenancy`` registers in ``skeleton/common`` (#976), which never imports tenancy (rule R1).

- the owner membership check of ``SecuredRecord.clean`` (``skeleton.common.membership``);
- the language and time zone defaults of the context organization (``skeleton.common.locale``).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID


def owner_has_active_membership(using: str, organization_id: UUID, user_id: UUID) -> bool:
    """Active membership of an active person in an active organization, none of them deleted."""
    from .models import Membership

    return (
        Membership.all_objects.using(using)
        .filter(
            organization_id=organization_id,
            user_id=user_id,
            is_active=True,
            deleted_at__isnull=True,
            user__is_active=True,
            user__deleted_at__isnull=True,
            organization__is_active=True,
            organization__deleted_at__isnull=True,
        )
        .exists()
    )


def organization_defaults() -> tuple[Any, Any] | None:
    """The raw language and time zone defaults of the context organization (RLS applies)."""
    from .organization_settings import current_settings

    record = current_settings()
    if record is None:
        return None
    return record.default_language, record.default_timezone


def register_common_seams() -> None:
    from skeleton.common.locale import register_organization_defaults
    from skeleton.common.membership import register_owner_membership_check

    register_owner_membership_check(owner_has_active_membership)
    register_organization_defaults(organization_defaults)
