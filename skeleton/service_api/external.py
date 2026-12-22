"""External people of the organization's portal (#532): invitations, accesses and the person's own access.

An app invites the person for one of its records (``subject_ref``) after authorizing its own act,
or a member with ``external.manage`` does; ``register_external_admission`` (re-exported here)
declares the handler that links the accepted access to the app's record, and
``register_external_phone_channel`` the channel that delivers a phone invitation (#1422), and
``register_external_signup`` the self signup the organization may open for the app (#1423). Inside the portal,
``me`` is the only way to know who the external person is: the app's services marked
``allow_external`` start from it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from skeleton.tenancy.external import ExternalPhoneMessage

from .base import ServiceAPI, service_method
from .dto import DEFAULT_PAGE_SIZE, Page, as_uuid, paginate
from .errors import Conflict, Forbidden, InvalidInput, NotFound

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

__all__ = [
    "ExternalAccessInfo",
    "ExternalAccessService",
    "ExternalInvitationInfo",
    "ExternalPhoneMessage",
    "ExternalSignupPolicyInfo",
    "register_external_admission",
    "register_external_phone_channel",
    "register_external_signup",
    "register_portal_card",
]


def register_external_admission(app_label: str, handler: Callable[[UUID, UUID, UUID], None]) -> None:
    """Declare, from the app's ``ready()``, ``handler(access_id, user_id, subject_ref)`` run on acceptance.

    It links the new access to the app's record in the same transaction; raising undoes the acceptance.
    """
    from skeleton.tenancy.external import register_external_admission as register

    register(app_label, handler)


def register_external_phone_channel(app_label: str, sender: Callable[[ExternalPhoneMessage], None]) -> None:
    """Declare, from the app's ``ready()``, ``sender(message)`` that delivers its phone invitations (#1422).

    ``message`` is an ``ExternalPhoneMessage``: the invitation link (``kind="invitation"``) when
    the app invites, and the one-time code (``kind="code"``) when the person accepts. It runs after
    the commit, with ready values, outside any tenant context: hand the message to the provider
    quickly (or to the app's own queue) and never log, store or publish the number, the link or
    the code. A failure is logged without them, and the person can ask for another code.
    """
    from skeleton.tenancy.external import register_external_phone_channel as register

    register(app_label, sender)


def register_external_signup(app_label: str, *, form: type, recognizer: Callable[..., UUID | None]) -> None:
    """Declare, from the app's ``ready()``, the self signup to the portal the organization may open (#1423).

    ``form`` is a Django ``Form`` class with the fields the person types (a birth date and a
    document number, for example). ``recognizer(user_id=..., email=..., data=...)`` gets the
    account, its verified email and the cleaned data, and answers the ``subject_ref`` of the app's
    record that person is, or ``None``. It runs in the core's system context of the organization,
    in the transaction of the admission; the admission handler then links the access. Recognize
    only by what the person proves, never by data anyone may know alone, and never store, log or
    publish ``data``.
    """
    from skeleton.tenancy.external_signup import register_external_signup as register

    register(app_label, form=form, recognizer=recognizer)


def register_portal_card(app_label: str, *, description: Any, icon: str = "apps") -> None:
    """Declare, from the app's ``ready()``, how its card reads on the portal of an organization (since 0.42.0).

    ``description`` says in a few words what the external person does there ("Marcar, ver e
    cancelar"), as a lazy translation or text; ``icon`` is a concept of the core's icon map. An app
    that declares nothing shows only its name. The card appears only when the app is active and has
    a home page (``name="home"``) in ``runtime.portal_urls``.
    """
    from skeleton.tenancy.external import register_portal_card as register

    register(app_label, description=description, icon=icon)


@dataclass(frozen=True, slots=True)
class ExternalSignupPolicyInfo:
    """Whether an app's self signup is open in the organization (#1423); revision 0 means no row yet."""

    app_label: str
    enabled: bool
    revision: int


def signup_policy_info(policy: Any) -> ExternalSignupPolicyInfo:
    return ExternalSignupPolicyInfo(policy.app_label, policy.enabled, 0 if policy._state.adding else policy.revision)


@dataclass(frozen=True, slots=True)
class ExternalAccessInfo:
    sysid: UUID
    user_id: UUID
    display_name: str
    app_label: str
    is_active: bool
    revision: int


@dataclass(frozen=True, slots=True)
class ExternalInvitationInfo:
    sysid: UUID
    email: str
    app_label: str
    subject_ref: UUID
    expires_at: datetime
    accepted: bool
    revision: int
    # The invited phone in E.164 (#1422), when the invitation is by phone; ``email`` is then empty.
    phone: str = ""


def _display_name(user: Any) -> str:
    profile = getattr(user, "profile", None)
    name = getattr(profile, "display_name", "") or ""
    return name or user.get_full_name() or ""


def access_info(access: Any) -> ExternalAccessInfo:
    return ExternalAccessInfo(
        access.pk, access.user_id, _display_name(access.user), access.app_label, access.is_active, access.revision
    )


def invitation_info(invitation: Any) -> ExternalInvitationInfo:
    return ExternalInvitationInfo(
        invitation.pk,
        invitation.email,
        invitation.app_label,
        invitation.subject_ref,
        invitation.expires_at,
        invitation.accepted_at is not None,
        invitation.revision,
        invitation.phone,
    )


def _by_app(app_label: Any) -> bool:
    """Whether the calling app is ``app_label`` (it authorized its own act); else ``external.manage`` decides."""
    from .applications import calling_app_label

    return isinstance(app_label, str) and calling_app_label() == app_label


def _manager(actor: Any) -> None:
    from skeleton.access.capabilities import EXTERNAL_MANAGE, has_capability

    if not has_capability(actor, EXTERNAL_MANAGE):
        raise Forbidden()


def _translate(function: Callable[[], Any]) -> Any:
    from django.core.exceptions import PermissionDenied, ValidationError

    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy import external

    try:
        return function()
    except external.ExternalDisabled:
        raise Conflict("external_disabled") from None
    except ConcurrentUpdate:
        raise Conflict("stale_revision") from None
    except PermissionDenied:
        raise NotFound() from None
    except ValidationError as error:
        raise InvalidInput(
            error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
        ) from None


class ExternalAccessService(ServiceAPI):
    """Invitations and accesses of the organization's external people (the portal)."""

    @service_method(read_only=False, since="0.1.0")
    def invite(
        self,
        *,
        actor: AbstractBaseUser,
        email: str | None = None,
        app_label: str,
        subject_ref: UUID,
        idempotency_key: str,
        phone: str | None = None,
    ) -> ExternalInvitationInfo:
        """Invite an external person to the portal for one record of an app; a live invitation for it is revoked.

        Exactly one of ``email`` and ``phone`` (desde 0.35.0, #1422). ``phone`` is a number in E.164
        (``+5511912345678``), personal data like the email; the invitation by phone needs the app's
        channel (``register_external_phone_channel``), and its acceptance a one-time code sent to
        the number.

        Autorização: ``external.manage``, ou a própria app ``app_label`` depois de autorizar o ato dela;
        a app precisa estar ativa.
        Erros: Forbidden; Conflict("external_disabled") com o portal desligado; Unavailable com a app
        desativada; InvalidInput para email ou telefone inválidos, os dois ou nenhum, telefone sem
        canal da app, referência ou chave inválidos.
        Efeitos: grava o convite e agenda, depois do commit, o email ou a mensagem do canal com o link
        (o token só existe nele); a mesma ``idempotency_key`` devolve o convite já emitido, sem novo envio.
        """
        from django.core.exceptions import PermissionDenied

        from skeleton.tenancy import external

        from .errors import Unavailable

        by_app = _by_app(app_label)
        if not by_app:
            _manager(actor)
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
            raise InvalidInput({"idempotency_key": ("Chave de 1 a 200 caracteres.",)})
        subject = as_uuid(subject_ref, field="subject_ref")
        if (email is None) == (phone is None):
            raise InvalidInput({"__all__": ("Informe o email ou o telefone, só um deles.",)})
        if email is not None and (not isinstance(email, str) or "@" not in email or len(email) > 254):
            raise InvalidInput({"email": ("Informe um email.",)})
        if phone is not None and not external.valid_phone(phone):
            raise InvalidInput({"phone": ("Informe o telefone no formato E.164, como +5511912345678.",)})
        try:
            from skeleton.system.applications import require_application_enabled

            require_application_enabled(app_label)
        except PermissionDenied:
            raise Unavailable() from None
        return _translate(
            lambda: invitation_info(
                external.issue(
                    actor=actor,
                    email=email or "",
                    phone=phone or "",
                    app_label=app_label,
                    subject_ref=subject,
                    idempotency_key=idempotency_key,
                    by_app=True,  # Authorized above.
                )
            )
        )

    @service_method(read_only=False, since="0.1.0")
    def revoke_invitation(self, *, actor: AbstractBaseUser, invitation_id: UUID, expected_revision: int) -> None:
        """Revoke a pending invitation, with CAS; its link stops working.

        Autorização: ``external.manage``, ou a app do convite.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); InvalidInput para convite já aceito.
        Efeitos: exclusão lógica do convite.
        """
        from skeleton.tenancy import external

        invitation = _authorized_invitation(actor, invitation_id)
        _translate(
            lambda: external.revoke_invitation(
                user=actor, invitation_id=invitation.pk, expected_revision=expected_revision, by_app=True
            )
        )

    @service_method(read_only=False, since="0.1.0")
    def resend_invitation(
        self, *, actor: AbstractBaseUser, invitation_id: UUID, expected_revision: int
    ) -> ExternalInvitationInfo:
        """Replace a pending invitation by a new one (new token and email), with CAS.

        Autorização: ``external.manage``, ou a app do convite.
        Erros: NotFound; Forbidden; Conflict("stale_revision"); Conflict("external_disabled"); InvalidInput.
        Efeitos: revoga o convite e agenda o email do novo na transação.
        """
        from skeleton.tenancy import external

        invitation = _authorized_invitation(actor, invitation_id)
        return _translate(
            lambda: invitation_info(
                external.resend_invitation(
                    user=actor, invitation_id=invitation.pk, expected_revision=expected_revision, by_app=True
                )
            )
        )

    @service_method(read_only=True, since="0.1.0")
    def accesses(
        self,
        *,
        actor: AbstractBaseUser,
        app_label: str | None = None,
        cursor: str | None = None,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Page[ExternalAccessInfo]:
        """The organization's external accesses, active first.

        Autorização: ``external.manage``.
        Erros: Forbidden; InvalidInput para cursor ou página.
        Efeitos: nenhum.
        """
        from skeleton.tenancy.models import ExternalAccess

        _manager(actor)
        rows = ExternalAccess.objects.select_related("user", "user__profile").order_by(
            "-is_active", "created_at", "sysid"
        )
        if app_label is not None:
            rows = rows.filter(app_label=app_label)
        return paginate(rows, convert=access_info, page_size=page_size, cursor=cursor)

    @service_method(read_only=True, since="0.1.0")
    def invitations(self, *, actor: AbstractBaseUser) -> tuple[ExternalInvitationInfo, ...]:
        """The pending invitations of the organization (at most 200), newest first.

        Autorização: ``external.manage``.
        Erros: Forbidden.
        Efeitos: nenhum.
        """
        from skeleton.tenancy.models import ExternalInvitation

        _manager(actor)
        rows = ExternalInvitation.objects.filter(accepted_at__isnull=True).order_by("-created_at")[:200]
        return tuple(invitation_info(row) for row in rows)

    @service_method(read_only=True, since="0.1.0")
    def access_for(self, *, actor: AbstractBaseUser, app_label: str, subject_ref: UUID) -> ExternalAccessInfo | None:
        """The access linked to an app's record by an accepted invitation, if any.

        Autorização: ``external.manage``, ou a própria app ``app_label``.
        Erros: Forbidden; InvalidInput.
        Efeitos: nenhum.
        """
        from skeleton.tenancy.models import ExternalAccess, ExternalInvitation, ExternalSignup

        if not _by_app(app_label):
            _manager(actor)
        subject = as_uuid(subject_ref, field="subject_ref")
        candidates = [
            *ExternalInvitation.objects.filter(app_label=app_label, subject_ref=subject, accepted_at__isnull=False)
            .order_by("-accepted_at")
            .values_list("accepted_at", "access_id")[:1],
            # A signup of the person the app recognized (#1423).
            *ExternalSignup.objects.filter(app_label=app_label, subject_ref=subject)
            .order_by("-created_at")
            .values_list("created_at", "access_id")[:1],
        ]
        if not candidates:
            return None
        accepted = max(candidates)[1]
        access = ExternalAccess.objects.select_related("user", "user__profile").filter(pk=accepted).first()
        return access_info(access) if access else None

    @service_method(read_only=True, since="0.35.0")
    def signup_policy(self, *, actor: AbstractBaseUser, app_label: str) -> ExternalSignupPolicyInfo:
        """Whether the self signup of ``app_label`` is open in the organization (#1423).

        Autorização: ``external.manage``.
        Erros: Forbidden; InvalidInput (app sem inscrição declarada ou desligada na organização).
        Efeitos: nenhum.
        """
        from skeleton.tenancy import external_signup

        _manager(actor)
        if not isinstance(app_label, str) or app_label not in {
            policy.app_label for policy in external_signup.signup_policies()
        }:
            raise InvalidInput({"app_label": ["Este aplicativo não oferece inscrição no portal."]})
        return signup_policy_info(external_signup.signup_policy(app_label))

    @service_method(read_only=False, since="0.35.0")
    def configure_signup(
        self, *, actor: AbstractBaseUser, app_label: str, enabled: bool, expected_revision: int
    ) -> ExternalSignupPolicyInfo:
        """Open or close the self signup of ``app_label`` in the organization's portal (#1423).

        Autorização: ``external.manage``.
        Erros: Forbidden; Conflict("stale_revision"); InvalidInput.
        Efeitos: grava a política de inscrição da app (auditada); a revisão 0 cria a linha.
        """
        from skeleton.tenancy import external_signup

        _manager(actor)
        return signup_policy_info(
            _translate(
                lambda: external_signup.configure_signup(
                    user=actor, app_label=app_label, enabled=enabled, expected_revision=expected_revision
                )
            )
        )

    @service_method(read_only=False, since="0.1.0")
    def revoke(self, *, actor: AbstractBaseUser, access_id: UUID, expected_revision: int) -> ExternalAccessInfo:
        """Turn an external access off, with CAS; the portal closes on the next request and nothing is deleted.

        Autorização: ``external.manage``, ou a app que admitiu a pessoa.
        Erros: NotFound; Forbidden; Conflict("stale_revision").
        Efeitos: desativa o acesso (auditado).
        """
        from skeleton.tenancy import external
        from skeleton.tenancy.models import ExternalAccess

        access = _authorized_target(ExternalAccess, actor, as_uuid(access_id, field="access_id"))
        return _translate(
            lambda: access_info(
                external.revoke_access(
                    user=actor, access_id=access.pk, expected_revision=expected_revision, by_app=True
                )
            )
        )

    @service_method(read_only=True, since="0.35.0", allow_system=True)
    def portal_url(self, *, actor: AbstractBaseUser | None, path: str = "") -> str:
        """The absolute address of the organization's portal, with ``path`` of a portal page (#1448).

        For an app that tells the external person, outside the core's email, that there is something
        new in the portal (a notice on another channel, from a job or a consumer). ``path`` is relative
        to ``/portal/<organization>/`` (``"apps/med_portal/"``): no scheme, no ``..``, no ``//`` and no
        query. The address is the organization's own when it has an enabled site, otherwise the
        platform's ``SKELETON_PUBLIC_URL``.
        Autorização: o contexto de uma organização (de membro ou de sistema); nenhuma permissão a mais,
        porque o endereço não abre nada sem o acesso da pessoa.
        Erros: InvalidInput para caminho inválido; Unavailable sem endereço público configurado.
        Efeitos: nenhum.
        """
        from django.utils.translation import gettext

        from skeleton.tenancy.context import current_context
        from skeleton.tenancy.site import shareable_url

        from .errors import Unavailable

        if (
            not isinstance(path, str)
            or len(path) > 300
            or path.startswith("/")
            or "//" in path
            or ".." in path.split("/")
            or any(char in path for char in "?#:\\ \t\r\n")
        ):
            raise InvalidInput({"path": [gettext("Use um caminho do portal, sem esquema nem consulta.")]})
        organization = current_context().organization_id
        url = shareable_url(None, organization, f"/portal/{organization}/{path}")
        if not url:
            raise Unavailable(gettext("O endereço público do sistema não está configurado."))
        return url

    @service_method(read_only=True, since="0.1.0", allow_external=True)
    def me(self, *, actor: AbstractBaseUser) -> ExternalAccessInfo:
        """The external person's own access, inside the portal.

        Autorização: só em contexto externo (o portal); fora dele, Forbidden.
        Erros: Forbidden fora do portal; NotFound sem acesso ativo.
        Efeitos: nenhum.
        """
        from skeleton.tenancy.context import current_context
        from skeleton.tenancy.models import ExternalAccess

        if not current_context().external:
            raise Forbidden(code="external_only")
        access = (
            ExternalAccess.objects.select_related("user", "user__profile")
            .filter(user_id=actor.pk, is_active=True)
            .first()
        )
        if access is None:
            raise NotFound()
        return access_info(access)


def _has_manager(actor: Any) -> bool:
    try:
        _manager(actor)
    except Forbidden:
        return False
    return True


def _authorized_target(model: Any, actor: Any, identifier: UUID) -> Any:
    """Authorize before lookup so nonexistent and unauthorized targets answer identically (#912)."""
    from .applications import calling_app_label

    caller_app = calling_app_label()
    if caller_app is None:
        _manager(actor)
        row = model.objects.filter(pk=identifier).first()
    elif _has_manager(actor):
        row = model.objects.filter(pk=identifier).first()
    else:
        row = model.objects.filter(pk=identifier, app_label=caller_app).first()
    if row is None:
        raise NotFound()
    return row


def _authorized_invitation(actor: Any, invitation_id: Any) -> Any:
    from skeleton.tenancy.models import ExternalInvitation

    return _authorized_target(ExternalInvitation, actor, as_uuid(invitation_id, field="invitation_id"))
