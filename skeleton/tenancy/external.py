"""Invitations and admission of external people to the portal (#532).

An external invitation is issued for one record of an app (``app_label`` and an opaque
``subject_ref``) by someone with ``external.manage`` or by the app itself after authorizing its own
act; only the token digest is stored, and the token appears once, in the emailed link. On
acceptance, in ``system_context(reason="external:validated")``, the account whose **verified**
email is the invited one gets (or gets back) its ``ExternalAccess``, the invitation is marked, and
the admission handler the app registered (``register_external_admission``) links the access to its
record, in the same transaction: a failing handler undoes everything. Every refusal of a token
(unknown, expired, used, revoked, another organization, another email) answers the same.

An invitation by phone (#1422) names a number in E.164 instead of an email. The link and, on
acceptance, a short-lived one-time code go out through the channel the inviting app declared
(``register_external_phone_channel``), after the commit, with ready values; the core keeps only
the digests. The account that asked for the code proves the number with it, within a limit of
wrong attempts and of codes per number, account and IP. A wrong, expired, spent, foreign or never
requested code has one single answer (``WrongPhoneCode``), so the page asks again without telling
which one it was; an invitation that is not live keeps the neutral refusal. The accepting account gets the number as its verified phone.

An invitation by email is also the permission to create the account of the invited address while
the public sign-up is off (#1490), as a member invitation is: ``remember_invitation`` keeps in the
anonymous session only identifiers and the digest, ``pending_invitation`` validates them again at
every use, and the sign-up spends them. The token was sent only to that address, so having it is
the same proof of possession an email confirmation gives. A phone invitation proves no email and
opens nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.accounts.emails import normalize_email

# The email invitation an anonymous person opened (#1490): identifiers and the digest, never the token.
SESSION_KEY = "skeleton_external_invitation"
ACCEPT_ATTEMPTS_PER_HOUR = 20
# The one-time code of a phone invitation (#1422): six digits, short-lived, few wrong attempts, and
# few codes per number, account and IP in an hour.
PHONE_CODE_DIGITS = 6
PHONE_CODE_TTL_MINUTES = 10
PHONE_CODE_ATTEMPTS = 5
PHONE_CODES_PER_HOUR = 5
PHONE_E164 = re.compile(r"\+[1-9][0-9]{7,14}")
_handlers: dict[str, Callable[[UUID, UUID, UUID], None]] = {}
_phone_channels: dict[str, Callable[[ExternalPhoneMessage], None]] = {}
_portal_cards: dict[str, tuple[Any, str]] = {}


class InvalidExternalInvitation(ValidationError):
    def __init__(self) -> None:
        super().__init__("Invalid invitation.", code="invalid_invitation")


class WrongPhoneCode(InvalidExternalInvitation):
    """No acceptance with this code: wrong, expired, spent, past the attempts or another account's (#1490).

    One answer for all of them, so the page may ask again without telling which one it was.
    """


class ExternalDisabled(ValidationError):
    def __init__(self) -> None:
        super().__init__(gettext("O portal externo está desligado nesta organização."), code="external_disabled")


class TooManyAttempts(ValidationError):
    def __init__(self) -> None:
        super().__init__(gettext("Muitas tentativas. Tente de novo mais tarde."), code="too_many_attempts")


@dataclass(frozen=True)
class ExternalProof:
    sysid: UUID
    organization_id: UUID
    email: str
    app_label: str
    subject_ref: UUID
    token_digest: str
    phone: str = field(default="", repr=False)
    # The public name, shown only to who holds the link (#1490); the session never keeps it.
    organization_name: str = ""


@dataclass(frozen=True)
class ExternalPhoneMessage:
    """What the app's phone channel delivers (#1422): the invitation link or the one-time code.

    ``kind`` is ``"invitation"`` (``url`` is the link) or ``"code"`` (``code`` is the one-time
    code); ``text`` is a ready Portuguese message with it. The number, the link, the code and the
    text are secrets of the delivery: never log, store or put them in an event, an error or a URL.
    """

    organization_id: UUID
    app_label: str
    invitation_id: UUID
    kind: str
    expires_at: datetime
    phone: str = field(repr=False)
    text: str = field(repr=False)
    url: str = field(default="", repr=False)
    code: str = field(default="", repr=False)


def register_external_phone_channel(app_label: str, sender: Callable[[ExternalPhoneMessage], None]) -> None:
    """``sender(message)`` delivers the link and the code of the app's phone invitations, after the commit.

    It runs in the system context of the invitation's organization (``actor=None`` for the app's
    services), in a transaction of its own.
    """
    if not isinstance(app_label, str) or not app_label or not callable(sender):
        raise ValueError("register_external_phone_channel(app_label, sender) requires a label and a callable.")
    existing = _phone_channels.get(app_label)
    if existing is not None and existing is not sender:
        raise ValueError(f"{app_label} already registered an external phone channel.")
    _phone_channels[app_label] = sender


def register_portal_card(app_label: str, *, description: Any, icon: str = "apps") -> None:
    """What the app offers in the portal, in a few words of the person, and a concept of the icon map (#1490)."""
    from skeleton.common.icons import CONCEPT_ICONS

    if not isinstance(app_label, str) or not app_label or not description or icon not in CONCEPT_ICONS:
        raise ValueError("register_portal_card(app_label, description=, icon=) requires a text and a concept icon.")
    _portal_cards[app_label] = (description, icon)


def portal_card(app_label: str) -> tuple[Any, str]:
    return _portal_cards.get(app_label, ("", "apps"))


def valid_phone(value: Any) -> bool:
    """A number in E.164: ``+``, the country code and up to 15 digits in all, nothing else."""
    return isinstance(value, str) and PHONE_E164.fullmatch(value) is not None


def masked_phone(phone: str) -> str:
    """The last four digits only, to tell the person which number the code goes to."""
    return f"•••• {phone[-4:]}" if len(phone) >= 4 else "••••"


def register_external_admission(app_label: str, handler: Callable[[UUID, UUID, UUID], None]) -> None:
    """``handler(access_id, user_id, subject_ref)`` links an accepted access to the app's record, in the acceptance."""
    if not isinstance(app_label, str) or not app_label or not callable(handler):
        raise ValueError("register_external_admission(app_label, handler) requires a label and a callable.")
    existing = _handlers.get(app_label)
    if existing is not None and existing is not handler:
        raise ValueError(f"{app_label} already registered an external admission handler.")
    _handlers[app_label] = handler


def _digest(token: Any) -> str:
    if not isinstance(token, str) or not 32 <= len(token) <= 128:
        raise InvalidExternalInvitation()
    return hashlib.sha256(token.encode()).hexdigest()


def policy() -> Any:
    """The current organization's portal policy (a default, unsaved, when there is no row)."""
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import ExternalAccessPolicy

    found = ExternalAccessPolicy.objects.first()
    if found is not None:
        return found
    organization_id = current_context().organization_id
    if organization_id is None:
        from skeleton.common.exceptions import MissingTenantContext

        raise MissingTenantContext("The portal policy belongs to an organization.")
    return ExternalAccessPolicy(organization_id=organization_id)


def configure_policy(*, user: Any, enabled: bool, invitation_ttl_hours: int, expected_revision: int) -> Any:
    """Turn the portal on or off and set the invitation lifetime, with CAS from the virtual revision 0."""
    from skeleton.access.capabilities import EXTERNAL_MANAGE, require_capability
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.models import ExternalAccessPolicy

    require_capability(user, EXTERNAL_MANAGE)
    if type(enabled) is not bool or type(invitation_ttl_hours) is not int or not 1 <= invitation_ttl_hours <= 720:
        raise ValidationError({"invitation_ttl_hours": gettext("Use de 1 a 720 horas.")})
    with transaction.atomic():
        current = ExternalAccessPolicy.objects.select_for_update().first()
        revision = current.revision if current else 0
        if expected_revision != revision:
            raise ConcurrentUpdate("The portal policy changed.")
        current = current or policy()
        current.enabled, current.invitation_ttl_hours = enabled, invitation_ttl_hours
        current.save()
        return current


def _message(organization: Any, email: str, url: str, hours: int) -> EmailMultiAlternatives:
    from django.template.loader import render_to_string
    from django.utils import translation

    from skeleton.common.locale import preferences_for
    from skeleton.tenancy.email_brand import attach_logo, email_brand, template_context

    brand = email_brand()
    preferences = preferences_for(None)
    context = {
        **template_context(brand),
        "organization_name": brand["name"] or organization.name,
        "url": url,
        "hours": hours,
    }
    with translation.override(preferences.language), timezone.override(preferences.timezone):
        subject = render_to_string("skeleton/tenancy/external_invitation/subject.txt", context)
        text = render_to_string("skeleton/tenancy/external_invitation/body.txt", context)
        html = render_to_string("skeleton/tenancy/external_invitation/body.html", context)
    message = EmailMultiAlternatives(
        " ".join(subject.split())[:200], text.strip() + "\n", settings.DEFAULT_FROM_EMAIL, [email]
    )
    message.attach_alternative(html, "text/html")
    attach_logo(message, brand)
    return message


def issue(
    *,
    actor: Any,
    email: str = "",
    app_label: str,
    subject_ref: UUID,
    idempotency_key: str = "",
    request: Any = None,
    by_app: bool = False,
    phone: str = "",
) -> Any:
    """Invite an external person for ``(app_label, subject_ref)``; a live invitation for it is revoked.

    ``by_app`` means the calling app is ``app_label`` and authorized its own act; otherwise the
    actor needs ``external.manage``. A repeated ``idempotency_key`` returns the same invitation
    without a new email or message. Exactly one of ``email`` and ``phone`` (E.164, #1422); a phone
    invitation needs the app's phone channel, which delivers the link after the commit.
    """
    from skeleton.access.capabilities import EXTERNAL_MANAGE, require_capability
    from skeleton.accounts.services import normalized_email
    from skeleton.common.mail import schedule_mail
    from skeleton.system.applications import require_application_enabled
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import ExternalInvitation, Organization

    from .site import shareable_url

    if not by_app:
        require_capability(actor, EXTERNAL_MANAGE)
    if bool(email) == bool(phone):
        raise ValidationError({"__all__": gettext("Informe o email ou o telefone da pessoa, só um deles.")})
    if phone and not valid_phone(phone):
        raise ValidationError({"phone": gettext("Informe o telefone no formato internacional, como +5511912345678.")})
    if phone and app_label not in _phone_channels:
        raise ValidationError({"phone": gettext("A app não declarou um canal para enviar o convite por telefone.")})
    require_application_enabled(app_label)
    current = policy()
    if not current.enabled:
        raise ExternalDisabled()
    if idempotency_key:
        existing = ExternalInvitation.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing
    organization_id = current_context().organization_id
    organization = Organization.objects.get(pk=organization_id, is_active=True)
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        for live in ExternalInvitation.objects.select_for_update().filter(
            app_label=app_label, subject_ref=subject_ref, accepted_at__isnull=True
        ):
            live.delete()  # The previous invitation of the same record stops validating.
        invitation = ExternalInvitation(
            organization=organization,
            email=normalized_email(email) if email else "",
            phone=phone,
            app_label=app_label,
            subject_ref=subject_ref,
            token_digest=_digest(token),
            expires_at=timezone.now() + timedelta(hours=current.invitation_ttl_hours),
            idempotency_key=idempotency_key,
        )
        invitation.save()
        path = reverse("external-invitation", kwargs={"organization_id": organization_id, "token": token})
        url = shareable_url(request, organization_id, path)
        if url is None:
            raise ValidationError("Invitation email requires a request or SKELETON_PUBLIC_URL.")
        if phone:
            _schedule_phone(
                ExternalPhoneMessage(
                    organization_id=organization.pk,
                    app_label=app_label,
                    invitation_id=invitation.pk,
                    kind="invitation",
                    expires_at=invitation.expires_at,
                    phone=phone,
                    text=_invitation_text(organization, url, current.invitation_ttl_hours),
                    url=url,
                )
            )
            return invitation
        message = _message(organization, invitation.email, url, current.invitation_ttl_hours)
        schedule_mail(message, request=request, target_sysid=invitation.pk)
        return invitation


def _organization_name(organization: Any) -> str:
    """The public name of the context organization, the same the invitation's message shows."""
    from skeleton.tenancy.organization_settings import current_settings

    record = current_settings()
    return (record.display_name if record is not None else "") or organization.name


def _invitation_text(organization: Any, url: str, hours: int) -> str:
    from django.utils.translation import ngettext

    return " ".join(
        (
            gettext("%(name)s convidou você para acessar o portal:") % {"name": _organization_name(organization)},
            url,
            ngettext("O convite expira em %(hours)d hora.", "O convite expira em %(hours)d horas.", hours)
            % {"hours": hours},
        )
    )


def _code_text(organization: Any, code: str) -> str:
    return gettext(
        "Seu código para entrar no portal de %(name)s é %(code)s. Ele vale por %(minutes)d minutos. Não o"
        " compartilhe com ninguém."
    ) % {"name": _organization_name(organization), "code": code, "minutes": PHONE_CODE_TTL_MINUTES}


def _schedule_phone(message: ExternalPhoneMessage) -> None:
    """Deliver through the app's phone channel after the commit; a failure is logged without data.

    The channel runs in the system context of the invitation's organization, in a transaction of its
    own, so the app reaches its own provider settings and meters the delivery like a job does.
    """
    import logging

    from skeleton.common.context import current_context
    from skeleton.common.logging import security_event
    from skeleton.tenancy.context import system_context

    sender = _phone_channels[message.app_label]
    context = current_context()

    def deliver() -> None:
        try:
            with system_context(reason="external:phone_delivery", organization_id=message.organization_id):
                with transaction.atomic():
                    sender(message)
        except Exception as error:  # noqa: BLE001 - any channel failure is logged as a security event
            security_event(
                "external.phone_delivery_failed",
                level=logging.ERROR,
                context_snapshot=context,
                error_class=type(error).__name__,
                reason_code=message.kind,
                target_sysid=str(message.invitation_id),
            )

    transaction.on_commit(deliver)


def validate(organization_id: Any, token: Any) -> ExternalProof:
    """The proof of a live invitation of an open portal; anything else is ``InvalidExternalInvitation``."""
    return _validate_digest(organization_id, _digest(token))


def _validate_digest(organization_id: Any, digest: str, *, invitation_id: Any = None) -> ExternalProof:
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import ExternalInvitation, Organization

    with system_context(reason="external:validated", organization_id=organization_id):
        organization = Organization.objects.filter(pk=organization_id, is_active=True).first()
        rows = ExternalInvitation.objects.filter(
            token_digest=digest, accepted_at__isnull=True, expires_at__gt=timezone.now()
        )
        if invitation_id is not None:
            rows = rows.filter(pk=invitation_id)
        invitation = rows.first()
        if organization is None or invitation is None or not policy().enabled:
            raise InvalidExternalInvitation()
        return ExternalProof(
            invitation.pk,
            organization.pk,
            invitation.email,
            invitation.app_label,
            invitation.subject_ref,
            digest,
            phone=invitation.phone,
            organization_name=_organization_name(organization),
        )


def remember_invitation(request: Any, proof: ExternalProof) -> None:
    """Keep the invitation an anonymous person opened, to create the account with its email (#1490).

    Only the identifiers and the digest: never the token, the email or a name. One invitation at a
    time: the last link opened replaces a member invitation, and the other way round.
    """
    request.session.pop("skeleton_invitation", None)
    if not proof.email:
        request.session.pop(SESSION_KEY, None)  # A phone invitation proves no email address.
        return
    request.session[SESSION_KEY] = {
        "organization": str(proof.organization_id),
        "invitation": str(proof.sysid),
        "digest": proof.token_digest,
    }


def forget_invitation(request: Any) -> None:
    request.session.pop(SESSION_KEY, None)


def pending_invitation(request: Any) -> ExternalProof | None:
    """The live email invitation this session opened, validated again now; ``None`` closes the sign-up.

    Accepted, expired, revoked, replaced or with the portal off since: the reference is dropped.
    """
    reference = request.session.get(SESSION_KEY)
    if not isinstance(reference, dict) or set(reference) != {"organization", "invitation", "digest"}:
        return None
    try:
        proof = _validate_digest(
            UUID(reference["organization"]),
            reference["digest"],
            invitation_id=UUID(reference["invitation"]),
        )
    except (InvalidExternalInvitation, ValueError, TypeError, AttributeError):
        forget_invitation(request)
        return None
    return proof if proof.email else None


def _throttle(user: Any, ip: str | None) -> None:
    from skeleton.common.ratelimit import hit

    keys = [f"external:accept:user:{user.pk}"]
    if ip:
        keys.append(f"external:accept:ip:{ip}")
    for key in keys:
        if not hit(key, limit=ACCEPT_ATTEMPTS_PER_HOUR, window_s=3600).allowed:
            raise TooManyAttempts()


def accept(
    *,
    user: Any,
    organization_id: Any,
    token: Any = None,
    ip: str | None = None,
    proof: ExternalProof | None = None,
    verified_signup: bool = False,
) -> Any:
    """Accept an external invitation with the account whose verified email is the invited one.

    ``verified_signup`` is only for the account being created from ``proof`` (#1490): allauth writes
    its verified address right after, in the same request.
    """
    from allauth.account.models import EmailAddress

    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    _throttle(user, ip)
    if proof is None:
        proof = validate(organization_id, token)
    if proof.phone or not proof.email:
        raise InvalidExternalInvitation()  # A phone invitation is accepted only with its code.
    if not user.is_active or user.deleted_at or normalize_email(user.email) != proof.email:
        raise InvalidExternalInvitation()
    if (
        not verified_signup
        and not EmailAddress.objects.filter(user=user, email__iexact=proof.email, verified=True).exists()
    ):
        raise InvalidExternalInvitation()
    with system_context(reason="external:validated", organization_id=organization_id):
        with transaction.atomic():
            organization = Organization.objects.select_for_update(no_key=True).get(pk=organization_id, is_active=True)
            invitation = _live_invitation(proof)
            if invitation is None or not policy().enabled:
                raise InvalidExternalInvitation()
            return _admit(user, organization, invitation)


def _live_invitation(proof: ExternalProof) -> Any:
    from skeleton.tenancy.models import ExternalInvitation

    return (
        ExternalInvitation.objects.select_for_update()
        .filter(pk=proof.sysid, token_digest=proof.token_digest, accepted_at__isnull=True)
        .filter(expires_at__gt=timezone.now())
        .first()
    )


def _admit(user: Any, organization: Any, invitation: Any) -> Any:
    """Create or reactivate the access, mark the invitation and run the app's handler, in one transaction."""
    from skeleton.common.entitlements import check_limit
    from skeleton.tenancy.models import ExternalAccess

    access = ExternalAccess.objects.select_for_update().filter(user=user).first()
    if access is None or not access.is_active:
        check_limit(organization.pk, "external_people", 1)  # The plan's external people.
    if access is None:
        access = ExternalAccess(organization=organization, user=user, app_label=invitation.app_label)
        access.save()
    elif not access.is_active:
        access.is_active = True
        access.save(update_fields={"is_active"})
    invitation.accepted_at, invitation.accepted_by, invitation.access = timezone.now(), user.pk, access
    invitation.save(update_fields={"accepted_at", "accepted_by", "access"})
    handler = _handlers.get(invitation.app_label)
    if handler is not None:
        handler(access.pk, user.pk, invitation.subject_ref)
    return access


def _phone_key(organization_id: Any, phone: str) -> str:
    """A rate-limit key for the number that never holds the number (an HMAC of the instance)."""
    from django.utils.crypto import salted_hmac

    return salted_hmac("skeleton.external.phone", f"{organization_id}:{phone}").hexdigest()[:32]


def _code_digest(invitation_id: Any, code: str) -> str:
    """The stored form of a one-time code: an HMAC of the instance bound to the invitation."""
    from django.utils.crypto import salted_hmac

    return salted_hmac("skeleton.external.phone_code", f"{invitation_id}:{code}", algorithm="sha256").hexdigest()


def _phone_throttle(scope: str, keys: list[str], limit: int) -> None:
    from skeleton.common.ratelimit import hit

    for key in keys:
        if not hit(f"external:phone:{scope}:{key}", limit=limit, window_s=3600).allowed:
            raise TooManyAttempts()


def _phone_proof(user: Any, organization_id: Any, token: Any) -> ExternalProof:
    proof = validate(organization_id, token)
    if not proof.phone or not user.is_active or user.deleted_at:
        raise InvalidExternalInvitation()
    return proof


def send_phone_code(*, user: Any, organization_id: Any, token: Any, ip: str | None = None) -> None:
    """Send a new one-time code to the invited number, for this account (#1422); the previous one stops.

    Limited per account, IP and number; the code is kept only as its digest and delivered by the
    app's channel after the commit. Every refusal is ``InvalidExternalInvitation`` (or
    ``TooManyAttempts`` over a limit).
    """
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    _phone_throttle("send", [f"user:{user.pk}", *([f"ip:{ip}"] if ip else [])], PHONE_CODES_PER_HOUR)
    proof = _phone_proof(user, organization_id, token)
    _phone_throttle("send", [f"number:{_phone_key(organization_id, proof.phone)}"], PHONE_CODES_PER_HOUR)
    if proof.app_label not in _phone_channels:
        raise InvalidExternalInvitation()
    code = "".join(secrets.choice("0123456789") for _ in range(PHONE_CODE_DIGITS))
    with system_context(reason="external:validated", organization_id=organization_id):
        with transaction.atomic():
            organization = Organization.objects.get(pk=organization_id, is_active=True)
            invitation = _live_invitation(proof)
            if invitation is None or not policy().enabled:
                raise InvalidExternalInvitation()
            invitation.code_digest = _code_digest(invitation.pk, code)
            invitation.code_expires_at = timezone.now() + timedelta(minutes=PHONE_CODE_TTL_MINUTES)
            invitation.code_attempts = 0
            invitation.code_requested_by = user.pk
            invitation.save(update_fields={"code_digest", "code_expires_at", "code_attempts", "code_requested_by"})
            _schedule_phone(
                ExternalPhoneMessage(
                    organization_id=organization.pk,
                    app_label=invitation.app_label,
                    invitation_id=invitation.pk,
                    kind="code",
                    expires_at=invitation.code_expires_at,
                    phone=invitation.phone,
                    text=_code_text(organization, code),
                    code=code,
                )
            )


def accept_phone(*, user: Any, organization_id: Any, token: Any, code: Any, ip: str | None = None) -> Any:
    """Accept a phone invitation with the one-time code sent to the number for this account (#1422).

    A wrong code counts an attempt on the invitation (committed even though the acceptance is
    refused); past ``PHONE_CODE_ATTEMPTS`` the code stops working. The code is spent on success.
    The accepting account gets the number as its verified phone. Every refusal is
    ``InvalidExternalInvitation`` (or ``TooManyAttempts`` over a limit).
    """
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    _throttle(user, ip)
    proof = _phone_proof(user, organization_id, token)
    _phone_throttle("verify", [f"number:{_phone_key(organization_id, proof.phone)}"], ACCEPT_ATTEMPTS_PER_HOUR)
    well_formed = isinstance(code, str) and len(code) == PHONE_CODE_DIGITS and code.isascii() and code.isdigit()
    with system_context(reason="external:validated", organization_id=organization_id):
        with transaction.atomic():
            organization = Organization.objects.select_for_update(no_key=True).get(pk=organization_id, is_active=True)
            invitation = _live_invitation(proof)
            if invitation is None or not policy().enabled:
                raise InvalidExternalInvitation()
            # Compared before anything is decided, so every refusal of a code does the same work.
            matches = hmac.compare_digest(
                _code_digest(invitation.pk, code if well_formed else ""), invitation.code_digest
            )
            if not _code_is_live(invitation, user):
                raise WrongPhoneCode()
            if not well_formed or not matches:
                invitation.code_attempts += 1
                invitation.save(update_fields={"code_attempts"})
            else:
                invitation.code_digest, invitation.code_expires_at = "", None
                invitation.save(update_fields={"code_digest", "code_expires_at"})
                access = _admit(user, organization, invitation)
                _verify_phone(user, invitation.phone)
                return access
    # A wrong code: refused after the block, so the attempt it counted is kept.
    raise WrongPhoneCode()


def _code_is_live(invitation: Any, user: Any) -> bool:
    return (
        bool(invitation.code_digest)
        and invitation.code_requested_by == user.pk
        and invitation.code_expires_at is not None
        and invitation.code_expires_at > timezone.now()
        and invitation.code_attempts < PHONE_CODE_ATTEMPTS
    )


def phone_code_sent(*, user: Any, proof: ExternalProof) -> bool:
    """Whether this account has a code it can still type, so a reload shows the field again (#1490)."""
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import ExternalInvitation

    with system_context(reason="external:validated", organization_id=proof.organization_id):
        invitation = ExternalInvitation.objects.filter(pk=proof.sysid, accepted_at__isnull=True).first()
        return invitation is not None and _code_is_live(invitation, user)


def public_name(organization_id: Any) -> str:
    """The name the organization shows to outsiders, for a portal page opened by whoever may see it."""
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Organization

    with system_context(reason="external:validated", organization_id=organization_id):
        organization = Organization.objects.filter(pk=organization_id, is_active=True).first()
        return _organization_name(organization) if organization is not None else ""


def has_external_access(user: Any) -> bool:
    """Whether the person has an active external access somewhere: her own rows, by self-discovery."""
    from skeleton.tenancy.models import ExternalAccess

    if not getattr(user, "is_authenticated", False):
        return False
    return _active_rows(ExternalAccess, user).exists()


def _active_rows(model: Any, user: Any) -> Any:
    rows = model.all_objects.filter(user_id=user.pk, is_active=True, deleted_at__isnull=True)
    return rows.filter(organization__is_active=True, organization__deleted_at__isnull=True)


def only_external(user: Any) -> bool:
    """Whether the person has a portal and no organization of their own, so the login goes to the portal (#1490).

    Reads only the person's own rows (the self-discovery policies of both tables). Someone who
    administers the platform is never sent to the portal.
    """
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.tenancy.models import Membership

    if not getattr(user, "is_authenticated", False) or is_platform_admin(user):
        return False
    return has_external_access(user) and not _active_rows(Membership, user).exists()


def _verify_phone(user: Any, phone: str) -> None:
    """The account's verified phone becomes the number the code proved."""
    from skeleton.accounts.models import UserProfile

    profile = UserProfile.objects.select_for_update().filter(user=user).first()
    if profile is None:
        profile = UserProfile(user=user)
    profile.phone, profile.phone_verified_at = phone, timezone.now()
    if profile._state.adding:
        profile.save()
    else:
        profile.save(update_fields={"phone", "phone_verified_at"})


def _require_manager(user: Any) -> None:
    from skeleton.access.capabilities import EXTERNAL_MANAGE, require_capability

    require_capability(user, EXTERNAL_MANAGE)


def _locked(model: Any, sysid: Any, expected_revision: Any) -> Any:
    from skeleton.common.exceptions import ConcurrentUpdate

    found = model.objects.select_for_update().filter(pk=sysid).first()
    if found is None:
        raise PermissionDenied("Record unavailable.")
    if type(expected_revision) is not int or found.revision != expected_revision:
        raise ConcurrentUpdate("The record changed.")
    return found


@transaction.atomic
def revoke_invitation(*, user: Any, invitation_id: Any, expected_revision: Any, by_app: bool = False) -> None:
    from skeleton.tenancy.models import ExternalInvitation

    if not by_app:
        _require_manager(user)
    invitation = _locked(ExternalInvitation, invitation_id, expected_revision)
    if invitation.accepted_at is not None:
        raise InvalidExternalInvitation()
    invitation.delete()


@transaction.atomic
def resend_invitation(
    *, user: Any, invitation_id: Any, expected_revision: Any, request: Any = None, by_app: bool = False
) -> Any:
    """Revoke the invitation and send a new one (new token) to the same address for the same record."""
    from skeleton.tenancy.models import ExternalInvitation

    if not by_app:
        _require_manager(user)
    invitation = _locked(ExternalInvitation, invitation_id, expected_revision)
    if invitation.accepted_at is not None:
        raise InvalidExternalInvitation()
    return issue(
        actor=user,
        email=invitation.email,
        phone=invitation.phone,
        app_label=invitation.app_label,
        subject_ref=invitation.subject_ref,
        request=request,
        by_app=by_app,
    )


@transaction.atomic
def revoke_access(*, user: Any, access_id: Any, expected_revision: Any, by_app: bool = False) -> Any:
    """Turn an external access off; the portal closes on the next request and nothing is deleted."""
    from skeleton.tenancy.models import ExternalAccess

    if not by_app:
        _require_manager(user)
    access = _locked(ExternalAccess, access_id, expected_revision)
    if access.is_active:
        access.is_active = False
        access.save(update_fields={"is_active"})
    return access
