"""MFA keyring and the policy that says who must enrol MFA (#740).

Rules, each one only tightening the others (none loosens another):

- ``SKELETON_REQUIRE_PLATFORM_ADMIN_MFA``: every full platform administrator; pinned on in production.
- ``SKELETON_REQUIRE_ADMIN_MFA``: whoever holds a platform role or an administrative capability in
  the organization of the request.
- ``SKELETON_REQUIRE_MFA``: every person.
- ``OrganizationSettings.mfa_policy`` of the organization of the request: ``admins`` adds whoever
  holds an administrative capability there, ``all`` every member. Never applied to the portal of
  external people, who are not members.

Service accounts never enrol MFA. A TOTP authenticator satisfies every rule.
"""

from dataclasses import dataclass
from typing import Any

from django.conf import settings

from skeleton.common.crypto import multifernet

MFA_POLICIES = frozenset({"", "admins", "all"})


def cipher():
    """The MFA keyring; same MultiFernet tokens as before the common module (no data migration)."""
    return multifernet("MFA_ENCRYPTION_KEYS", purpose="MFA")


def has_totp(user: Any) -> bool:
    from allauth.mfa.models import Authenticator

    return Authenticator.objects.filter(user=user, type=Authenticator.Type.TOTP).exists()


@dataclass(frozen=True, slots=True)
class EnrollmentCount:
    """How many people a rule reaches in the organization and how many of them have no TOTP yet."""

    people: int
    missing: int


def enrollment_counts() -> dict[str, EnrollmentCount]:
    """``admins`` and ``all`` of the context organization, for who decides the policy (#1485).

    Counts only: the page never says who has not enrolled. "admins" is who holds any capability,
    the same reach of ``mfa_demand``.
    """
    from allauth.mfa.models import Authenticator

    from skeleton.access.capabilities import BUILTIN_ROLES, memberships_holding
    from skeleton.tenancy.models import Membership

    from .models import AccountType

    people = dict(
        Membership.objects.filter(
            is_active=True, user__is_active=True, user__deleted_at__isnull=True, user__account_type=AccountType.HUMAN
        ).values_list("pk", "user_id")
    )
    enrolled = set(
        Authenticator.objects.filter(user_id__in=list(people.values()), type=Authenticator.Type.TOTP).values_list(
            "user_id", flat=True
        )
    )
    admins = memberships_holding(frozenset().union(*(role.capabilities for role in BUILTIN_ROLES.values())))

    def count(users: list[Any]) -> EnrollmentCount:
        return EnrollmentCount(len(users), sum(user not in enrolled for user in users))

    return {
        "admins": count([user for membership, user in people.items() if membership in admins]),
        "all": count(list(people.values())),
    }


def _person(user: Any) -> bool:
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False) is True
        and not getattr(user, "is_service_account", False)
    )


def _platform_rule(user: Any) -> bool:
    """The instance-wide rules that need no organization."""
    if getattr(settings, "SKELETON_REQUIRE_MFA", False):
        return True
    from skeleton.accounts.platform import is_platform_admin

    return bool(getattr(settings, "SKELETON_REQUIRE_PLATFORM_ADMIN_MFA", False) and is_platform_admin(user))


def mfa_required(user: Any) -> bool:
    """Privileged surfaces: an administrative rule applies and the person has no TOTP.

    Callers already know the person is privileged (a platform role or an organization
    capability); the platform administrator's rule and the every-person rule apply on their own.
    """
    if not _person(user):
        return False
    if not (getattr(settings, "SKELETON_REQUIRE_ADMIN_MFA", False) or _platform_rule(user)):
        return False
    return not has_totp(user)


def organization_mfa_policy(organization_id: Any) -> str:
    """The stored policy of the context organization ("" without a row); reuses the request's read."""
    from skeleton.tenancy.organization_settings import current_settings

    record = current_settings()
    return (
        record.mfa_policy if record is not None and str(record.organization_id) == str(organization_id) else ""
    ) or ""


def mfa_demand(user: Any) -> str | None:
    """Which kind of rule demands MFA of ``user`` here, whatever they enrolled, or ``None``.

    ``platform``: a rule that holds on every page (every person, the platform administrator, a
    platform role). ``organization``: a rule that comes from the organization of the request (its
    policy, or the administrative rule over a capability held there).
    """
    if not _person(user):
        return None
    if _platform_rule(user):
        return "platform"
    admin_rule = bool(getattr(settings, "SKELETON_REQUIRE_ADMIN_MFA", False))
    if admin_rule:
        from skeleton.accounts.platform import platform_capabilities

        if platform_capabilities(user):
            return "platform"
    from skeleton.tenancy.context import current_context

    context = current_context()
    if context.organization_id is None or context.external:
        return None
    policy = organization_mfa_policy(context.organization_id)
    if policy == "all":
        return "organization"
    if (admin_rule or policy == "admins") and has_any_capability_here(user):
        return "organization"
    return None


def has_any_capability_here(user: Any) -> bool:
    from skeleton.access.capabilities import has_any_capability

    return has_any_capability(user)


def mfa_demanded(user: Any) -> bool:
    """Whether some rule demands MFA of ``user`` in the current context, whatever they enrolled."""
    return mfa_demand(user) is not None


def mfa_enrollment_pending(user: Any) -> bool:
    """A rule demands MFA in the current context and the person has not enrolled TOTP yet."""
    return mfa_demanded(user) and not has_totp(user)


def rotate_authenticators(*, using: str = "default", dry_run: bool = False) -> list[str]:
    """Re-encrypt allauth's TOTP and recovery-code secrets with the first MFA key (#904).

    Runs inside the caller's system context and transaction. Every row is decrypted before the
    first write; an unknown data layout fails closed (``ValueError``), a missing old key raises
    ``InvalidToken``. Returns the IDs of the rotated authenticators.
    """
    from copy import deepcopy

    from allauth.mfa.models import Authenticator

    encryption = cipher()
    updates = []
    for authenticator in Authenticator.objects.using(using).select_for_update().order_by("pk"):
        data = deepcopy(authenticator.data)
        if authenticator.type == Authenticator.Type.TOTP:
            if set(data) != {"secret"} or not isinstance(data["secret"], str):
                raise ValueError(f"Unknown TOTP data layout for authenticator {authenticator.pk}.")
            paths = ["secret"]
        elif authenticator.type == Authenticator.Type.RECOVERY_CODES:
            if (
                "seed" not in data
                or set(data) - {"seed", "used_mask", "viewed_at", "migrated_codes"}
                or not isinstance(data["seed"], str)
            ):
                raise ValueError(f"Unknown recovery-code data layout for authenticator {authenticator.pk}.")
            paths = ["seed"]
            if "migrated_codes" in data and not isinstance(data["migrated_codes"], list):
                raise ValueError(f"Unknown migrated recovery-code layout for authenticator {authenticator.pk}.")
        else:
            raise ValueError(f"Unsupported authenticator type for {authenticator.pk}.")
        try:
            for key in paths:
                data[key] = encryption.rotate(data[key].encode()).decode()
            if "migrated_codes" in data:
                data["migrated_codes"] = [
                    encryption.rotate(value.encode()).decode() for value in data["migrated_codes"]
                ]
        except (AttributeError, TypeError) as exc:
            raise ValueError(f"Unable to decrypt authenticator {authenticator.pk}.") from exc
        updates.append((authenticator, data))
    if not dry_run:
        for authenticator, data in updates:
            authenticator.data = data
            authenticator.save(using=using, update_fields=["data"])
    return [str(authenticator.pk) for authenticator, _ in updates]
