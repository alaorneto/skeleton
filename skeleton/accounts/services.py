"""Identity lifecycle operations; callers cannot mass-assign identity flags.

Canonical lock order across identity lifecycle services (never invert):
    User (platform admins in sysid order when applicable, then target User)
    -> Organization (in sysid order, matching ``skeleton.assert_user_deactivation``)
    -> Membership.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext

from skeleton.common.exceptions import ConcurrentUpdate

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

    from skeleton.accounts.models import User, UserProfile
    from skeleton.tenancy.models import Organization


def normalized_email(email: str) -> str:
    from django.core.validators import validate_email

    from skeleton.accounts.emails import normalize_email

    email = normalize_email(email)
    validate_email(email)
    return email


def password_allowed(user: User) -> bool:
    return bool(
        user.is_active
        and user.deleted_at is None
        and user.local_password_allowed
        and not getattr(user, "is_service_account", False)
    )


def create_identity(
    *,
    email: str,
    password: str | None = None,
    first_name: str = "",
    last_name: str = "",
    local_password_allowed: bool = True,
    using: str = "default",
) -> User:
    """A new identity carries no platform flag nor membership, so creating one grants nothing."""
    from skeleton.accounts.models import User, UserProfile

    with transaction.atomic(using=using):
        user = User(
            email=normalized_email(email),
            first_name=first_name,
            last_name=last_name,
            local_password_allowed=local_password_allowed,
        )
        if password is None:
            user.set_unusable_password()
        else:
            from django.contrib.auth.password_validation import validate_password

            validate_password(password, user)
            user.set_password(password)
        user.save(using=using)
        UserProfile(user=user).save(using=using)
        return user


def ensure_profile(user: User, *, using: str = "default") -> UserProfile:
    from skeleton.accounts.models import UserProfile

    profile = UserProfile.all_objects.using(using).filter(user_id=user.pk).first()
    if profile is None:
        profile = UserProfile(user=user)
        profile.save(using=using)
    return profile


def update_profile(
    user: AbstractBaseUser,
    *,
    data: Mapping[str, Any],
    user_revision: int | None = None,
    profile_revision: int | None = None,
) -> tuple[User, UserProfile]:
    from skeleton.accounts.models import ColorScheme, User, UserProfile

    allowed = {"first_name", "last_name", "display_name", "timezone", "language", "color_scheme"}
    if set(data) - allowed:
        raise ValidationError(gettext("Campos de perfil não permitidos."))
    for name in ("first_name", "last_name", "display_name"):
        # Django's CharField would store str() of any value: a dict became "{'a': 1}" (#272).
        if name in data and not isinstance(data[name], str):
            raise ValidationError({name: gettext("Use um valor textual.")})
    if "timezone" in data and data["timezone"] != "":
        try:
            ZoneInfo(data["timezone"])
        except (ZoneInfoNotFoundError, TypeError, ValueError) as exc:
            raise ValidationError({"timezone": gettext("Fuso horário inválido.")}) from exc
    if "language" in data and (
        not isinstance(data["language"], str)
        or (data["language"] != "" and data["language"] not in dict(settings.LANGUAGES))
    ):
        raise ValidationError({"language": gettext("Idioma não suportado.")})
    if "color_scheme" in data and (
        not isinstance(data["color_scheme"], str) or data["color_scheme"] not in ColorScheme.values
    ):
        raise ValidationError({"color_scheme": gettext("Tema não suportado.")})
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        profile = UserProfile.objects.select_for_update().get(user=locked)
        if (user_revision is not None and locked.revision != user_revision) or (
            profile_revision is not None and profile.revision != profile_revision
        ):
            raise ConcurrentUpdate("Profile revision is stale.")
        changed_user: list[str] = []
        changed_profile: list[str] = []
        for name, value in data.items():
            target, changed = (
                (locked, changed_user) if name in {"first_name", "last_name"} else (profile, changed_profile)
            )
            if getattr(target, name) != value:
                setattr(target, name, value)
                changed.append(name)
        if changed_user:
            locked.save(update_fields=changed_user)
        if changed_profile:
            profile.save(update_fields=changed_profile)
        return locked, profile


def revoke_sessions(user: User, *, using: str = "default") -> User:
    from skeleton.accounts.models import User

    with transaction.atomic(using=using):
        locked = User.all_objects.using(using).select_for_update().get(pk=user.pk)
        locked.auth_version += 1
        locked.save(using=using, update_fields=["auth_version"])
        user.auth_version = locked.auth_version
        return locked


def deactivate_user(
    user: User, *, actor: Any, delete: bool = False, expected_revision: int | None = None, using: str = "default"
) -> User:
    """Deactivate (or soft delete) an identity for a platform administrator (#226).

    ``expected_revision`` is the revision the confirmation page displayed; a different one
    raises ``ConcurrentUpdate``.
    """
    from skeleton.access.services import assert_user_deactivation
    from skeleton.accounts.models import User
    from skeleton.accounts.platform import assert_platform_admin_remains, lock_platform_admins, require_platform_actor

    require_platform_actor(actor)
    with transaction.atomic(using=using):
        # Platform administrators first, in sysid order, then the target: no lock inversion.
        admins = lock_platform_admins(using=using)
        locked = User.all_objects.using(using).select_for_update().get(pk=user.pk)
        if expected_revision is not None and locked.revision != expected_revision:
            raise ConcurrentUpdate("The identity changed since the form was displayed.")
        assert_platform_admin_remains(admins, locked, keeps_role=False)
        assert_user_deactivation(locked, using=using)
        if delete:
            locked.delete(using=using)
        else:
            locked.is_active = False
            locked.auth_version += 1
            locked.save(using=using, update_fields=["is_active", "auth_version"])
        return locked


PLATFORM_USER_FIELDS = ("first_name", "last_name", "is_active", "is_staff", "is_superuser")


def update_platform_user(
    user: User, *, actor: Any, data: Mapping[str, Any], expected_revision: int | None, using: str = "default"
) -> User:
    """Platform-side identity edit with CAS; email changes stay in the verified allauth flow.

    Deactivating keeps the last-administrator guard, demoting or deactivating the last
    platform administrator raises ``LastPlatformAdministrator``, and any change to an access
    flag increments ``auth_version`` so existing sessions are revoked.
    """
    from skeleton.access.services import assert_user_deactivation
    from skeleton.accounts.models import User
    from skeleton.accounts.platform import (
        PLATFORM_FLAGS,
        assert_platform_admin_remains,
        is_platform_admin,
        lock_platform_admins,
        require_platform_actor,
    )

    require_platform_actor(actor)
    unknown = set(data) - set(PLATFORM_USER_FIELDS) - {"email"}
    if unknown:
        raise ValidationError(gettext("Campo não permitido."))
    with transaction.atomic(using=using):
        touches_role = bool(set(data) & {"is_active", *PLATFORM_FLAGS})
        admins = lock_platform_admins(using=using) if touches_role else []
        previous = User.all_objects.using(using).select_for_update().get(pk=user.pk)
        if expected_revision != previous.revision:
            raise ConcurrentUpdate("The platform form is stale.")
        if "email" in data and normalized_email(data["email"]) != previous.email:
            raise PermissionDenied(gettext("O email só muda pelo fluxo de verificação da conta."))
        if previous.is_active and data.get("is_active", True) is False:
            assert_user_deactivation(previous, using=using)
        changed = {key for key in PLATFORM_USER_FIELDS if key in data and getattr(previous, key) != data[key]}
        if not changed:
            return previous
        for key in changed:
            setattr(previous, key, data[key])
        if touches_role:
            assert_platform_admin_remains(admins, previous, keeps_role=is_platform_admin(previous))
        if changed & {"is_active", *PLATFORM_FLAGS}:
            previous.auth_version += 1
            changed.add("auth_version")
        previous.save(using=using, update_fields=changed)
        return previous


class MFAResetRefused(ValidationError):
    """The identity cannot have its MFA reset (own identity, service account, deleted, no MFA)."""


def mfa_methods(user: User, *, using: str = "default") -> list[str]:
    """The MFA types the identity has, for display only: never the authenticator data."""
    from allauth.mfa.models import Authenticator

    types = Authenticator.objects.using(using).filter(user_id=user.pk).values_list("type", flat=True)
    return sorted(set(types))


def _mail_mfa_reset(user: User) -> None:
    """Tell the person after the commit; the emergency command has no request for allauth's mail."""
    from allauth.account.adapter import get_adapter
    from allauth.core import context as allauth_context
    from django.core.mail import EmailMessage
    from django.template.loader import render_to_string

    from skeleton.common.mail import schedule_mail

    prefix, context = "mfa/email/mfa_reset", {"user": user, "email": user.email}
    if allauth_context.request is not None:
        get_adapter().send_mail(prefix, user.email, context)
        return
    subject = " ".join(render_to_string(f"{prefix}_subject.txt", context).split())
    body = render_to_string(f"{prefix}_message.txt", context)
    schedule_mail(EmailMessage(subject, body, to=[user.email]), target_sysid=user.pk)


def reset_mfa(user: User, *, actor: Any, expected_revision: int | None, using: str = "default") -> int:
    """Remove every MFA authenticator of an identity that lost them (#736); returns how many.

    Only the platform administrator, acting as the request actor, resets another identity;
    ``actor=None`` is the emergency command inside a system context. ``mfa_reset_at`` and
    ``auth_version`` change in one save, so the audit triggers record a single event and every
    session of the person ends, including those that already passed the second factor. The
    person is told by email after the commit; nothing of the authenticators is logged or mailed.
    """
    from allauth.mfa.models import Authenticator
    from django.utils import timezone

    from skeleton.accounts.models import AccountType, User
    from skeleton.accounts.platform import require_platform_actor
    from skeleton.common.logging import security_event
    from skeleton.tenancy.context import current_context

    require_platform_actor(actor)
    with transaction.atomic(using=using):
        locked = User.all_objects.using(using).select_for_update().get(pk=user.pk)
        if expected_revision is not None and locked.revision != expected_revision:
            raise ConcurrentUpdate("The identity changed since the confirmation was displayed.")
        if actor is not None and locked.pk == actor.pk:
            raise MFAResetRefused(gettext("Use a página de MFA da sua conta para trocar o seu próprio MFA."))
        if locked.account_type != AccountType.HUMAN:
            raise MFAResetRefused(gettext("Contas de serviço não têm MFA."))
        if locked.deleted_at is not None:
            raise MFAResetRefused(gettext("A identidade foi removida."))
        authenticators = Authenticator.objects.using(using).filter(user_id=locked.pk)
        count = authenticators.count()
        if not count:
            raise MFAResetRefused(gettext("Esta identidade não tem MFA cadastrado."))
        authenticators.delete()
        locked.mfa_reset_at = timezone.now()
        locked.auth_version += 1
        locked.save(using=using, update_fields=["mfa_reset_at", "auth_version"])
        user.auth_version, user.revision = locked.auth_version, locked.revision
        _mail_mfa_reset(locked)
        context, target = current_context(), str(locked.pk)
        transaction.on_commit(
            lambda: security_event("mfa_reset", context_snapshot=context, target_sysid=target), using=using
        )
        return count


def restore_user(user: User, *, actor: Any, using: str = "default") -> User:
    """Restore a deleted identity for a platform administrator; ``restore()`` applies the CAS."""
    from skeleton.accounts.platform import require_platform_actor

    require_platform_actor(actor)
    with transaction.atomic(using=using):
        user.restore(using=using)
        return user


def set_local_password(user: User, password: str, *, using: str = "default") -> User:
    from django.contrib.auth.password_validation import validate_password

    from skeleton.accounts.models import User

    with transaction.atomic(using=using):
        locked = User.all_objects.using(using).select_for_update().get(pk=user.pk)
        if not password_allowed(locked):
            raise PermissionDenied(gettext("O login com senha local não está disponível."))
        validate_password(password, locked)
        locked.set_password(password)
        locked.auth_version += 1
        locked.save(using=using, update_fields=["password", "auth_version"])
        user.password = locked.password
        user.auth_version = locked.auth_version
        user.revision = locked.revision
    return user


def bootstrap_identity(
    *, email: str, organization: str, name: str, password: str | None = None, using: str = "default"
) -> tuple[User, Organization]:
    from allauth.account.models import EmailAddress

    from skeleton.accounts.models import User
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    email = normalized_email(email)
    with transaction.atomic(using=using):
        with system_context(reason="bootstrap:identity", using=using):
            user = User.all_objects.using(using).select_for_update().filter(email=email).first()
            if user is not None:
                from skeleton.accounts.platform import is_platform_admin

                if not is_platform_admin(user):
                    raise ValidationError(
                        gettext(
                            "Esta conta já existe e não é administradora da plataforma (ou está inativa). Use outro"
                            " e-mail."
                        )
                    )
            else:
                if not password:
                    raise ValidationError(gettext("Informe uma senha para a nova conta."))
                user = create_identity(email=email, password=password, using=using)
                user.is_staff = user.is_superuser = True
                user.save(using=using, update_fields=["is_staff", "is_superuser"])
            EmailAddress.objects.using(using).get_or_create(
                user=user, email=email, defaults={"verified": True, "primary": True}
            )
            ensure_profile(user, using=using)
            org = Organization.all_objects.using(using).filter(slug=organization).first()
            if org and (org.deleted_at or not org.is_active):
                raise ValidationError(
                    gettext(
                        "Já existe uma organização com este identificador, mas ela está inativa ou excluída. Use outro"
                        " identificador."
                    )
                )
        if org is None:
            org = create_organization(owner=user, slug=organization, name=name, using=using)
        else:
            from skeleton.access.models import Role
            from skeleton.access.services import provision_membership

            with system_context(reason="bootstrap:membership", organization_id=org.pk, using=using):
                role = Role.objects.using(using).get(code="organization_admin")
                provision_membership(organization=org, user=user, role=role)
    return user, org


def create_service_account(*, actor: User, name: str) -> User:
    """An organization creates a non-interactive member for its integrations (#44).

    Requires ``integrations.manage`` under ``organization_lock``. The identity is global (it is a
    ``User`` so owners, policies and audit keep working) but bound to this organization only: a
    synthetic ``@service.invalid`` email, an unusable password, ``local_password_allowed=False``
    and exactly one membership, with no role. Every login path refuses it.
    """
    from uuid import uuid4

    from skeleton.access.capabilities import INTEGRATIONS_MANAGE
    from skeleton.access.services import organization_lock
    from skeleton.accounts.models import SERVICE_EMAIL_DOMAIN, AccountType, User, UserProfile
    from skeleton.tenancy.models import Membership

    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150:
        raise ValidationError({"name": gettext("Informe um nome de até 150 caracteres.")})
    with organization_lock(actor, capability=INTEGRATIONS_MANAGE) as organization:
        user = User(
            email=f"svc-{uuid4().hex}@{SERVICE_EMAIL_DOMAIN}",
            first_name=name.strip(),
            account_type=AccountType.SERVICE,
            service_organization=organization,
            local_password_allowed=False,
        )
        user.set_unusable_password()
        user.save()
        UserProfile(user=user).save()
        membership = Membership(organization=organization, user=user, is_active=True)
        membership.save()
        from skeleton.events.core_events import membership_changed

        membership_changed(membership, was_active=False)
        return user


def deactivate_service_account(*, actor: User, user: User) -> User:
    """Deactivate a service account of the current organization; sessions and tokens stop at once.

    Same capability and lock as creation. Idempotent and deactivation only, so it takes no
    revision. Revokes the membership's roles, groups and grants,
    deactivates the membership and the identity, and increments ``auth_version``. Another
    organization's account, or a human, is reported as unavailable.
    """
    from skeleton.access.capabilities import INTEGRATIONS_MANAGE
    from skeleton.access.services import organization_lock, revoke_membership_links
    from skeleton.accounts.models import AccountType, User
    from skeleton.tenancy.models import Membership

    # Canonical lock order (#863): lock target User before Organization to match deactivate_user().
    with transaction.atomic():
        locked = User.all_objects.select_for_update().filter(pk=user.pk).first()
        with organization_lock(actor, capability=INTEGRATIONS_MANAGE) as organization:
            membership = Membership.objects.select_for_update().filter(user_id=user.pk).first()
            if (
                locked is None
                or locked.account_type != AccountType.SERVICE
                or locked.service_organization_id != organization.pk
                or membership is None
            ):
                raise ValidationError({"user": gettext("Conta de serviço indisponível.")})
            # Webhooks that act as this account stop now, in the same transaction (#313).
            from skeleton.integrations.webhooks.services import disable_endpoints_of_principal

            disable_endpoints_of_principal(locked.pk)
            revoke_membership_links(membership)
            if membership.is_active:
                from skeleton.events.core_events import membership_changed

                membership.is_active = False
                membership.save(update_fields={"is_active"})
                membership_changed(membership, was_active=True)
            if locked.is_active:
                locked.is_active = False
                locked.auth_version += 1
                locked.save(update_fields=["is_active", "auth_version"])
            return locked


# Moved to their owning packages (#303); importable from here for one minor version.
from skeleton.access.administration import (  # noqa: E402, F401
    AdministratorSummary,
    OrganizationOverview,
    designate_organization_admin,
    organization_overview,
)
from skeleton.tenancy.services import create_organization, update_organization  # noqa: E402, F401
