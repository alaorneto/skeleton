"""Single-use, email-bound invitations with transactional membership provisioning."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext

from skeleton.accounts.emails import normalize_email


class InvalidInvitation(ValidationError):
    def __init__(self):
        super().__init__("Invalid invitation.", code="invalid_invitation")


@dataclass(frozen=True)
class InvitationProof:
    sysid: UUID
    organization_id: UUID
    email: str
    role_id: UUID
    token_digest: str
    # Shown only to the invited person on the invitation and sign-up pages (#1076); the session
    # keeps only the identifiers, never these.
    name: str = ""
    organization_name: str = ""


def _digest(token):
    if not isinstance(token, str) or len(token) > 128 or len(token) < 32:
        raise InvalidInvitation()
    return hashlib.sha256(token.encode()).hexdigest()


def validate_invitation(organization_id, token):
    return _validate_reference(organization_id, _digest(token))


def _validate_reference(organization_id, digest, invitation_id=None):
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Invitation, Organization

    # Invitation discovery is a narrow infrastructure lookup, never a tenant endpoint.
    with system_context(reason="invitation:validated", organization_id=organization_id):
        organization = Organization.objects.filter(pk=organization_id, is_active=True).first()
        candidates = Invitation.objects.filter(
            organization_id=organization_id,
            token_digest=digest,
            accepted_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        if invitation_id is not None:
            candidates = candidates.filter(pk=invitation_id)
        invitation = candidates.first()
        if organization is None or invitation is None or invitation.role.deleted_at:
            raise InvalidInvitation()
        return InvitationProof(
            invitation.pk,
            organization.pk,
            invitation.email,
            invitation.role_id,
            digest,
            name=invitation.name,
            organization_name=organization.name,
        )


def pending_invitation(request):
    reference = request.session.get("skeleton_invitation")
    if not isinstance(reference, dict) or set(reference) != {"organization", "invitation", "digest"}:
        return None
    try:
        return _validate_reference(UUID(reference["organization"]), reference["digest"], UUID(reference["invitation"]))
    except (InvalidInvitation, ValueError, TypeError):
        request.session.pop("skeleton_invitation", None)
        return None


def _invitation_message(organization, email, url):
    """Invitation email from templates, branded, in the organization's default language (#173).

    The invited person may not have an account yet, so the organization default (then the
    instance) chooses the language and time zone, never the inviter's profile.
    """
    from django.template.loader import render_to_string
    from django.utils import translation

    from skeleton.common.locale import preferences_for
    from skeleton.tenancy.email_brand import attach_logo, email_brand, template_context

    brand = email_brand()
    preferences = preferences_for(None)
    context = {**template_context(brand), "organization_name": brand["name"] or organization.name, "url": url}
    with translation.override(preferences.language), timezone.override(preferences.timezone):
        subject = render_to_string("skeleton/tenancy/invitation/subject.txt", context)
        text = render_to_string("skeleton/tenancy/invitation/body.txt", context)
        html = render_to_string("skeleton/tenancy/invitation/body.html", context)
    message = EmailMultiAlternatives(
        " ".join(subject.split())[:200], text.strip() + "\n", settings.DEFAULT_FROM_EMAIL, [email]
    )
    message.attach_alternative(html, "text/html")
    attach_logo(message, brand)
    return message


def pending_invitations(*, exclude_email=None):
    """Distinct invited emails of the current organization still waiting (#698): seats reserved.

    Pending is not accepted, not revoked (soft-deleted) and not expired. One email counts once,
    however many invitations it has, and an email of someone already active here counts none.
    """
    from skeleton.tenancy.models import Invitation, Membership

    members = Membership.objects.filter(is_active=True).values("user__email")
    rows = Invitation.objects.filter(accepted_at__isnull=True, expires_at__gt=timezone.now()).exclude(email__in=members)
    if exclude_email:
        rows = rows.exclude(email=exclude_email)
    return rows.values("email").distinct().count()


def _require_seat(email):
    """Refuse an invitation that would promise a seat the organization does not have (#698).

    Active people + pending invitations of other emails + this one must fit in the limit. Runs
    under the organization lock, like every admission, so two invitations for the last seat
    have one winner. Inviting an email already pending reserves nothing more.
    """
    from skeleton.system.limits import MEMBERS, limit_status

    status = limit_status(MEMBERS)
    if status.limit is None:
        return
    if status.used + pending_invitations(exclude_email=email) + 1 > status.limit:
        message = gettext("A organização atingiu o limite de %(limit)s membros.") % {"limit": status.limit}
        raise ValidationError({"email": ValidationError(message, code="quota_exceeded")})


def pending_invitation_exists(email):
    """Whether the current organization already waits on an invitation to ``email`` (#1076).

    Pending is not accepted, not revoked and not expired: a revoked or expired invitation never
    blocks a new one. Called under the organization lock, so two concurrent invitations to the
    same address have one winner.
    """
    from skeleton.tenancy.models import Invitation

    return Invitation.objects.filter(email=email, accepted_at__isnull=True, expires_at__gt=timezone.now()).exists()


def issue_invitation(*, user, email, role, name="", request=None):
    from skeleton.access.capabilities import INVITATIONS_MANAGE, require_capability
    from skeleton.access.services import organization_lock, require_unprivileged_target
    from skeleton.accounts.services import normalized_email
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Invitation

    require_capability(user, INVITATIONS_MANAGE)
    organization_id = current_context().organization_id
    if role.organization_id != organization_id or role.deleted_at:
        raise ValidationError({"role": gettext("O papel precisa estar ativo nesta organização.")})
    require_unprivileged_target(user, role=role)
    if not isinstance(name, str):
        raise ValidationError({"name": gettext("Use um valor textual.")})
    name = " ".join(name.split())
    token = secrets.token_urlsafe(32)
    email = normalized_email(email)
    with transaction.atomic(), organization_lock() as organization:
        if pending_invitation_exists(email):
            # One valid link per address (#1076): resend or revoke the pending one instead.
            raise ValidationError(
                {"email": ValidationError(gettext("Já existe um convite pendente para este e-mail."), code="pending")}
            )
        _require_seat(email)
        invitation = Invitation(
            organization=organization,
            email=email,
            name=name,
            role=role,
            token_digest=_digest(token),
            expires_at=timezone.now() + timedelta(days=7),
        )
        invitation.save()
        path = reverse("invitation", kwargs={"organization_id": organization_id, "token": token})
        from .site import shareable_url

        # The organization's own address when enabled (#487), else the request host or the public URL.
        url = shareable_url(request, organization_id, path)
        if url is None:
            raise ValidationError("Invitation email requires a request or SKELETON_PUBLIC_URL.")
        message = _invitation_message(organization, invitation.email, url)
        from skeleton.common.mail import schedule_mail

        schedule_mail(message, request=request, target_sysid=invitation.pk)
        return invitation


def accept_invitation(*, user, organization_id, token=None, proof=None, verified_signup=False):
    from allauth.account.models import EmailAddress

    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import Invitation, Organization

    proof = (
        validate_invitation(organization_id, token)
        if proof is None
        else _validate_reference(organization_id, proof.token_digest, proof.sysid)
    )
    if not user.is_active or user.deleted_at or normalize_email(user.email) != proof.email:
        raise InvalidInvitation()
    if (
        not verified_signup
        and not EmailAddress.objects.filter(user=user, email__iexact=proof.email, verified=True).exists()
    ):
        raise InvalidInvitation()
    with system_context(reason="invitation:validated", organization_id=organization_id):
        with transaction.atomic():
            organization = Organization.objects.select_for_update(no_key=True).get(pk=organization_id, is_active=True)
            invitation = (
                Invitation.objects.select_for_update()
                .filter(
                    pk=proof.sysid,
                    token_digest=proof.token_digest,
                    accepted_at__isnull=True,
                    expires_at__gt=timezone.now(),
                )
                .first()
            )
            if invitation is None:
                raise InvalidInvitation()
            role = Role.objects.get(pk=invitation.role_id)
            membership = provision_membership(organization=organization, user=user, role=role)
            updated = Invitation.objects.filter(
                pk=invitation.pk, revision=invitation.revision, accepted_at__isnull=True
            ).update(accepted_at=timezone.now(), accepted_by=user.pk)
            if updated != 1:
                raise InvalidInvitation()
            return membership


@transaction.atomic
def revoke_invitation(invitation, *, user):
    """Soft-delete an invitation of the current organization; its token stops validating (#265).

    The surfaces already require the capability and compare the revision; the service checks
    the capability and the organization itself, so no caller depends on the surface for them.
    """
    from skeleton.access.capabilities import INVITATIONS_MANAGE, require_capability
    from skeleton.tenancy.context import current_context

    require_capability(user, INVITATIONS_MANAGE)
    if invitation.organization_id != current_context().organization_id:
        raise InvalidInvitation()
    invitation.delete()


@transaction.atomic
def resend_invitation(invitation, *, user, revision, request):
    from skeleton.access.capabilities import INVITATIONS_MANAGE, require_capability
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Invitation

    require_capability(user, INVITATIONS_MANAGE)
    if invitation.organization_id != current_context().organization_id:
        raise InvalidInvitation()
    locked = Invitation.objects.select_for_update().get(pk=invitation.pk)
    if locked.revision != revision:
        raise ConcurrentUpdate("Invitation revision is stale.")
    if locked.accepted_at is not None:
        raise InvalidInvitation()
    # The immutable old digest is revoked; only the new message contains the new token.
    locked.delete()
    return issue_invitation(user=user, email=locked.email, role=locked.role, name=locked.name, request=request)
