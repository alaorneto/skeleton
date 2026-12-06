"""IdentityService: who is acting and the minimal identity of fellow members (#102)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .dto import as_uuid
from .errors import InvalidInput, NotFound

PEOPLE_LIMIT = 200


def _user(actor: AbstractBaseUser | None) -> Any:
    """The actor as the core policies type it (the concrete User model)."""
    return actor


def _kind(user: Any) -> IdentityKind:
    return IdentityKind.SERVICE if getattr(user, "is_service_account", False) else IdentityKind.PERSON


class IdentityKind(StrEnum):
    PERSON = "person"
    SERVICE = "service"  # Service accounts (#44).


@dataclass(frozen=True, slots=True)
class UserProfileInfo:
    """The actor's own identity and preferences; ``revision`` is the profile revision for CAS."""

    sysid: UUID
    email: str
    display_name: str
    language: str
    timezone: str
    kind: IdentityKind
    revision: int
    first_name: str = ""
    last_name: str = ""
    user_revision: int = 0
    profile_sysid: UUID | None = None
    profile_display_name: str = ""
    # What applies in the current context: profile, then organization, then instance (#170).
    effective_language: str = ""
    effective_timezone: str = ""
    # "" follows the operating system, else "light" or "dark" (#666, since 0.4.0).
    color_scheme: str = ""


@dataclass(frozen=True, slots=True)
class DisplayTimezone:
    """Where to show times to the actor (#1079): the IANA ``name`` and its readable ``label``."""

    name: str
    label: str


@dataclass(frozen=True, slots=True)
class PersonSummary:
    """Another member as an app may show them; ``email`` only for holders of ``members.view``."""

    sysid: UUID
    display_name: str
    email: str | None
    kind: IdentityKind


def _display_name(user: Any, profile: Any) -> str:
    name = (getattr(profile, "display_name", "") or "").strip()
    if name:
        return name
    full = f"{user.first_name} {user.last_name}".strip()
    return full or user.email.split("@", 1)[0]


def _profile(user: Any) -> Any:
    from skeleton.accounts.models import UserProfile

    return UserProfile.objects.get(user_id=user.pk)


def _me(user: Any) -> UserProfileInfo:
    from skeleton.accounts.models import User
    from skeleton.common.locale import preferences_for

    user = User.objects.get(pk=user.pk)
    profile = _profile(user)
    user.profile = profile  # preferences_for reads it from here, not from the database again (#1168).
    effective = preferences_for(user)
    return UserProfileInfo(
        sysid=user.pk,
        email=user.email,
        display_name=_display_name(user, profile),
        language=profile.language,
        timezone=profile.timezone,
        kind=_kind(user),
        revision=profile.revision,
        first_name=user.first_name,
        last_name=user.last_name,
        user_revision=user.revision,
        profile_sysid=profile.pk,
        profile_display_name=profile.display_name,
        effective_language=effective.language,
        effective_timezone=effective.timezone,
        color_scheme=profile.color_scheme,
    )


class IdentityService(ServiceAPI):
    """Identity and profile of people; never passwords, MFA state or ``auth_version``."""

    @service_method(read_only=True, since="0.1.0", tenant=False)
    def me(self, *, actor: AbstractBaseUser) -> UserProfileInfo:
        """Return the actor's own identity and preferences.

        Autorização: o próprio ator autenticado; funciona com ou sem organização no contexto.
        Erros: Forbidden se o ator divergir do contexto.
        Efeitos: nenhum.
        """
        return _me(actor)

    @service_method(read_only=True, since="0.16.0", tenant=False)
    def display_timezone(self, *, actor: AbstractBaseUser) -> DisplayTimezone:
        """Return the time zone in which to show times to the actor in the current context.

        Autorização: o próprio ator autenticado; funciona com ou sem organização no contexto.
        Erros: Forbidden se o ator divergir do contexto.
        Efeitos: nenhum. Ordem: o fuso do perfil, o padrão da organização do contexto (só quando
        houver uma) e o fuso da instância (``SKELETON_DEFAULT_TIMEZONE``, ou UTC); um valor
        gravado inválido passa ao próximo, sem erro. ``label`` é o nome legível para a interface
        ("Horário de Brasília"); fusos sem nome próprio mostram o nome IANA.
        """
        from skeleton.accounts.models import User
        from skeleton.common.locale import preferences_for, timezone_label

        name = preferences_for(User.objects.select_related("profile").get(pk=actor.pk)).timezone
        return DisplayTimezone(name=name, label=timezone_label(name))

    @service_method(read_only=True, since="0.1.0")
    def get_person(self, *, actor: AbstractBaseUser, user_id: UUID) -> PersonSummary:
        """Return a member of the current organization.

        Autorização: o ator precisa de vínculo ativo; o email só aparece com a capacidade
        ``members.view``.
        Erros: NotFound se a pessoa não tiver vínculo ativo na organização atual, mesmo que exista.
        Efeitos: nenhum.
        """
        from skeleton.access.capabilities import MEMBERS_VIEW, has_capability
        from skeleton.access.policies import active_membership
        from skeleton.tenancy.models import Membership

        active_membership(_user(actor))
        identifier = as_uuid(user_id, field="user_id")
        membership = (
            Membership.objects.filter(
                user_id=identifier, is_active=True, user__is_active=True, user__deleted_at__isnull=True
            )
            .select_related("user", "user__profile")
            .first()
        )
        if membership is None:
            raise NotFound()
        person = membership.user
        return PersonSummary(
            sysid=person.pk,
            display_name=_display_name(person, getattr(person, "profile", None)),
            email=person.email if has_capability(_user(actor), MEMBERS_VIEW) else None,
            kind=_kind(person),
        )

    @service_method(read_only=True, since="0.1.0")
    def people(self, *, actor: AbstractBaseUser, user_ids: tuple[UUID, ...]) -> tuple[PersonSummary, ...]:
        """Return the active members of the current organization among ``user_ids``.

        Autorização: vínculo ativo do ator; o email só aparece com a capacidade ``members.view``.
        Erros: InvalidInput para mais de 200 identificadores ou identificador inválido.
        Efeitos: nenhum. Quem não tem vínculo ativo na organização atual não aparece, sem
        distinguir "não existe" de "é de outra organização"; uma consulta só.
        """
        from skeleton.access.capabilities import MEMBERS_VIEW, has_capability
        from skeleton.access.policies import active_membership
        from skeleton.tenancy.models import Membership

        active_membership(_user(actor))
        identifiers = list(dict.fromkeys(as_uuid(item, field="user_ids") for item in user_ids))
        if len(identifiers) > PEOPLE_LIMIT:
            raise InvalidInput(
                {"user_ids": [gettext("Informe no máximo %(limit)s pessoas.") % {"limit": PEOPLE_LIMIT}]}
            )
        if not identifiers:
            return ()
        memberships = Membership.objects.filter(
            user_id__in=identifiers, is_active=True, user__is_active=True, user__deleted_at__isnull=True
        ).select_related("user", "user__profile")
        show_email = has_capability(_user(actor), MEMBERS_VIEW)
        found = {membership.user_id: membership.user for membership in memberships}
        return tuple(
            PersonSummary(
                sysid=person.pk,
                display_name=_display_name(person, getattr(person, "profile", None)),
                email=person.email if show_email else None,
                kind=_kind(person),
            )
            for identifier in identifiers
            if (person := found.get(identifier)) is not None
        )

    @service_method(read_only=False, since="0.1.0", tenant=False)
    def update_my_preferences(
        self,
        *,
        actor: AbstractBaseUser,
        expected_revision: int,
        language: str | None = None,
        timezone: str | None = None,
        color_scheme: str | None = None,
    ) -> UserProfileInfo:
        """Change the actor's own language, time zone and/or colour scheme.

        Autorização: só o próprio ator; ninguém altera preferências de outra pessoa.
        Erros: InvalidInput para idioma, fuso ou tema inválido ou nada a alterar; Conflict("stale_revision")
        se ``expected_revision`` não for a revisão atual do perfil.
        Efeitos: atualiza o perfil na transação do chamador (auditado). ``color_scheme`` (desde
        0.4.0) é ``""`` (seguir o sistema), ``"light"`` ou ``"dark"``.
        """
        from skeleton.accounts.services import update_profile

        data = {
            name: value
            for name, value in (("language", language), ("timezone", timezone), ("color_scheme", color_scheme))
            if value is not None
        }
        if not data:
            raise InvalidInput({"non_field_errors": [gettext("Informe language, timezone ou color_scheme.")]})
        if type(expected_revision) is not int:
            raise InvalidInput({"expected_revision": [gettext("Use a revisão inteira do perfil.")]})
        update_profile(actor, data=data, profile_revision=expected_revision)
        return _me(actor)

    @service_method(read_only=False, since="0.1.0", tenant=False)
    def update_my_profile(
        self,
        *,
        actor: AbstractBaseUser,
        expected_user_revision: int,
        expected_revision: int,
        changes: tuple[tuple[str, str], ...],
    ) -> UserProfileInfo:
        """Change the actor's own name and profile fields with CAS on both identity and profile.

        Autorização: só o próprio ator. Campos aceitos: ``first_name``, ``last_name``,
        ``display_name``, ``timezone``, ``language`` e ``color_scheme`` (desde 0.4.0); nunca
        email, senha ou flags.
        Erros: InvalidInput para campo desconhecido ou valor inválido; Conflict("stale_revision")
        se qualquer uma das revisões não for a atual.
        Efeitos: atualiza identidade e perfil na transação do chamador (auditados).
        """
        from skeleton.accounts.services import update_profile

        data = dict(changes)
        if len(data) != len(changes):
            raise InvalidInput({"non_field_errors": [gettext("Campo repetido.")]})
        if type(expected_user_revision) is not int or type(expected_revision) is not int:
            raise InvalidInput({"expected_revision": [gettext("Use revisões inteiras.")]})
        update_profile(actor, data=data, user_revision=expected_user_revision, profile_revision=expected_revision)
        return _me(actor)
