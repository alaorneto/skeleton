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


def former_member(email, *, user):
    """The membership here of someone who already belonged to the organization, or ``None`` (#1485).

    Only what the organization already knows about its own people: an address that never had a
    membership here, an inactive account and a service account all give ``None``, so the invitation
    never tells whether an address has an account in the instance. Requires what bringing the
    person back requires; without it, the answer is ``None`` too.
    """
    from skeleton.access.capabilities import INVITATIONS_MANAGE, MEMBERS_MANAGE, has_capability
    from skeleton.accounts.models import AccountType
    from skeleton.accounts.services import normalized_email
    from skeleton.tenancy.models import Membership

    if not (has_capability(user, INVITATIONS_MANAGE) and has_capability(user, MEMBERS_MANAGE)):
        return None
    return (
        Membership.objects.with_deleted()
        .select_related("user__profile")
        .filter(
            user__email=normalized_email(email),
            user__is_active=True,
            user__deleted_at__isnull=True,
            user__account_type=AccountType.HUMAN,
        )
        .first()
    )


def _invitable_groups(groups, *, user):
    """The groups an invitation may carry (#1485): chosen by who manages access, never an administrative one.

    A group that carries a role with capabilities is refused: administration is given to a person
    the organization already has, never to whoever opens a link.
    """
    from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
    from skeleton.tenancy.context import current_context

    chosen = list({group.pk: group for group in groups}.values())
    if not chosen:
        return []
    require_capability(user, ACCESS_MANAGE)
    for group in chosen:
        if group.organization_id != current_context().organization_id or group.deleted_at is not None:
            raise ValidationError({"groups": gettext("O grupo precisa estar ativo nesta organização.")})
    privileged = privileged_groups([group.pk for group in chosen])
    if privileged:
        names = ", ".join(sorted(group.name for group in chosen if group.pk in privileged))
        raise ValidationError(
            {
                "groups": gettext(
                    "%(groups)s dá poderes de administração. Coloque a pessoa nele depois que ela entrar."
                )
                % {"groups": names}
            }
        )
    return chosen


def privileged_groups(group_ids):
    """Of these groups, the ones that carry a role with administrative capabilities."""
    from skeleton.access.capabilities import privileged_role
    from skeleton.access.models import GroupRole

    links = GroupRole.objects.filter(group_id__in=list(group_ids), role__deleted_at__isnull=True).select_related("role")
    return {link.group_id for link in links if privileged_role(link.role)}


def _release_groups(invitation):
    from skeleton.tenancy.models import InvitationGroup

    InvitationGroup.objects.filter(invitation=invitation).delete()


def _enter_groups(invitation, membership):
    """On acceptance, the person enters the groups of the invitation that still may be given."""
    from skeleton.access.models import GroupMember
    from skeleton.tenancy.models import InvitationGroup

    links = list(
        InvitationGroup.objects.filter(invitation=invitation, group__deleted_at__isnull=True).select_related("group")
    )
    privileged = privileged_groups([link.group_id for link in links])
    for link in links:
        # A group that became administrative after the invitation is skipped, never handed out.
        if link.group_id in privileged:
            continue
        if not GroupMember.objects.filter(group=link.group, membership=membership).exists():
            GroupMember(organization_id=invitation.organization_id, group=link.group, membership=membership).save()
    _release_groups(invitation)


def issue_invitation(*, user, email, role, name="", groups=(), request=None):
    from skeleton.access.capabilities import INVITATIONS_MANAGE, require_capability
    from skeleton.access.services import organization_lock, require_unprivileged_target
    from skeleton.accounts.services import normalized_email
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Invitation, InvitationGroup

    require_capability(user, INVITATIONS_MANAGE)
    organization_id = current_context().organization_id
    if role.organization_id != organization_id or role.deleted_at:
        raise ValidationError({"role": gettext("O papel precisa estar ativo nesta organização.")})
    require_unprivileged_target(user, role=role)
    groups = _invitable_groups(groups, user=user)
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
        for group in groups:
            InvitationGroup(organization=organization, invitation=invitation, group=group).save()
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
            _enter_groups(invitation, membership)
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
    _release_groups(invitation)
    invitation.delete()


def _take_over(invitation, *, user, revision):
    """Lock an invitation still open, revoke it and say its groups, for the one that replaces it."""
    from skeleton.access.capabilities import INVITATIONS_MANAGE, require_capability
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Invitation, InvitationGroup

    require_capability(user, INVITATIONS_MANAGE)
    if invitation.organization_id != current_context().organization_id:
        raise InvalidInvitation()
    locked = Invitation.objects.select_for_update().filter(pk=invitation.pk).first()
    if locked is None or locked.revision != revision:
        raise ConcurrentUpdate("Invitation revision is stale.")
    if locked.accepted_at is not None:
        raise InvalidInvitation()
    links = InvitationGroup.objects.filter(invitation=locked, group__deleted_at__isnull=True).select_related("group")
    groups = [link.group for link in links]
    # The immutable old digest is revoked; only the new message contains the new token.
    _release_groups(locked)
    locked.delete()
    return locked, groups


@transaction.atomic
def resend_invitation(invitation, *, user, revision, request):
    """A new link for the same person, role and groups; the old one stops working.

    The groups were chosen by who manages access, so only they renew an invitation that carries
    them (``_invitable_groups``).
    """
    locked, groups = _take_over(invitation, user=user, revision=revision)
    return issue_invitation(
        user=user, email=locked.email, role=locked.role, name=locked.name, groups=groups, request=request
    )


@transaction.atomic
def replace_invitation(invitation, *, user, revision, role, groups=(), request=None):
    """Invite the same person with another role and other groups (#1485): the old link stops working."""
    locked, _ = _take_over(invitation, user=user, revision=revision)
    return issue_invitation(user=user, email=locked.email, role=role, name=locked.name, groups=groups, request=request)
