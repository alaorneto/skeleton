"""AccessService: authorization questions answered by the core policies, never a parallel path (#104)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .dto import as_uuid
from .errors import Conflict, Forbidden, InvalidInput, NotFound
from .identity import _user
from .organizations import GroupSummary

GRANT_ACTIONS = ("read", "update", "delete")
MAX_RECORD_IDS = 500


@dataclass(frozen=True, slots=True)
class GroupMemberInfo:
    """One active group membership in the current organization (#1106)."""

    sysid: UUID
    group_id: UUID
    membership_id: UUID
    user_id: UUID
    revision: int


@dataclass(frozen=True, slots=True)
class RecordGrantInfo:
    """One record grant (#539): exactly one of the three subjects is set."""

    sysid: UUID
    table_key: str
    record_id: UUID
    action: str
    group_id: UUID | None
    role_id: UUID | None
    membership_user_id: UUID | None


def _grant_info(grant: Any, table_key: str) -> RecordGrantInfo:
    return RecordGrantInfo(
        sysid=grant.pk,
        table_key=table_key,
        record_id=grant.record_sysid,
        action=grant.action,
        group_id=grant.group_id,
        role_id=grant.role_id,
        membership_user_id=grant.membership.user_id if grant.membership_id else None,
    )


def _grant_record_visible(model: Any, actor: Any, identifier: UUID) -> bool:
    """Whether ``actor`` reaches the target row to manage grants (read, or manage_access when admin_reads=False, #1083)."""
    from skeleton.access.policies import authorized_queryset
    from skeleton.system.registry import get_spec

    try:
        if authorized_queryset(model, user=actor, action="read").filter(pk=identifier).exists():
            return True
    except PermissionDenied:
        pass
    if not getattr(get_spec(model._meta.label_lower), "admin_reads", True):
        try:
            return authorized_queryset(model, user=actor, action="manage_access").filter(pk=identifier).exists()
        except PermissionDenied:
            return False
    return False


def _grant_target(
    actor: Any, table_key: str, record_id: Any, action: str, group_id: Any, role_id: Any, membership_user_id: Any
) -> tuple[Any, Any, dict[str, Any]]:
    """(model, table definition, subject) of a record grant, after the read and the capability checks."""
    from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
    from skeleton.access.models import AccessGroup, Role
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    if action not in GRANT_ACTIONS:
        raise InvalidInput({"action": [gettext("Use uma de: %(value1)s.") % {"value1": ", ".join(GRANT_ACTIONS)}]})
    _refuse_derived(table_key)
    model = _model(table_key)
    if model is None:
        raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
    identifier = as_uuid(record_id, field="record_id")
    if not _grant_record_visible(model, actor, identifier):
        raise NotFound()
    try:
        require_capability(actor, ACCESS_MANAGE)
    except PermissionDenied:
        raise Forbidden() from None
    given = [
        (name, value)
        for name, value in (("group", group_id), ("role", role_id), ("membership", membership_user_id))
        if value is not None
    ]
    if len(given) != 1:
        raise InvalidInput({"subject": [gettext("Informe exatamente um grupo, papel ou pessoa.")]})
    name, value = given[0]
    subject_id = as_uuid(value, field=f"{name}_id" if name != "membership" else "membership_user_id")
    if name == "group":
        subject = AccessGroup.objects.filter(pk=subject_id).first()
    elif name == "role":
        subject = Role.objects.filter(pk=subject_id).first()
    else:
        subject = Membership.objects.filter(user_id=subject_id, is_active=True).first()
    if subject is None:
        raise InvalidInput({name: [gettext("Destinatário indisponível nesta organização.")]})
    table = TableDefinition.objects.filter(model_label=model._meta.label_lower, available=True).first()
    if table is None:
        raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
    return model, table, {name: subject}


def _model(table_key: str, *, derived: bool = False) -> Any:
    """The exposed table of ``table_key``; with ``derived``, also a derived table (#564). Else ``None``."""
    from skeleton.access.derivation import access_route
    from skeleton.system.registry import get_spec

    if not isinstance(table_key, str):
        raise InvalidInput({"table_key": [gettext("Use o identificador da tabela.")]})
    try:
        spec = get_spec(table_key)
    except KeyError:
        return None
    route = access_route(spec.model)
    if route is None or (route.path and not derived):
        return None
    return spec.model


def _refuse_derived(table_key: str) -> None:
    """Access to a derived table is managed on its anchor: grants on its rows are refused (#564)."""
    if _model(table_key) is None and _model(table_key, derived=True) is not None:
        raise InvalidInput({"table_key": [gettext("O acesso a esta tabela é gerido na tabela âncora.")]})


def _action(action: str) -> str:
    from skeleton.access.policies import ACTIONS

    if action not in ACTIONS:
        raise InvalidInput({"action": [gettext("Use uma de: %(value1)s.") % {"value1": ", ".join(sorted(ACTIONS))}]})
    return action


def _decide(actor: Any, action: str, table_key: str, record_id: Any) -> tuple[bool, bool]:
    """(readable, allowed): readability decides NotFound, the action decides Forbidden."""
    from skeleton.access.policies import authorized_queryset

    action = _action(action)
    model = _model(table_key, derived=True)  # A derived table answers as its anchor decides (#564).
    if model is None:
        return False, False
    if record_id is None:
        try:
            authorized_queryset(model, user=actor, action=action)
        except PermissionDenied:
            return True, False
        return True, True
    identifier = as_uuid(record_id, field="record_id")

    def exists(name: str) -> bool:
        try:
            return authorized_queryset(model, user=actor, action=name).filter(pk=identifier).exists()
        except PermissionDenied:
            return False

    # ``allowed`` is exactly authorized_queryset of the action; reading only decides NotFound/Forbidden.
    allowed = exists(action)
    readable = allowed or (action != "read" and exists("read"))
    return readable, allowed


class AccessService(ServiceAPI):
    """Consistent with ``authorized_queryset``/``require_record_action``; no cache between calls."""

    @service_method(read_only=True, since="0.1.0")
    def can(self, *, actor: AbstractBaseUser, action: str, table_key: str, record_id: UUID | None = None) -> bool:
        """Whether the actor may perform ``action`` on the table or on one record.

        Autorização: as mesmas camadas de ``authorized_queryset`` (vínculo, TablePermission,
        visibilidade, concessões, ativação da app), recalculadas a cada chamada; numa tabela
        derivada, as da âncora com a ação mapeada, e ``manage_access`` é sempre ``False`` (#564).
        Erros: InvalidInput para ação ou identificador inválidos. Tabela desconhecida, registro
        inexistente ou de outra organização respondem ``False``, como um registro sem acesso.
        Efeitos: nenhum.
        """
        return _decide(actor, action, table_key, record_id)[1]

    @service_method(read_only=True, since="0.1.0")
    def require(self, *, actor: AbstractBaseUser, action: str, table_key: str, record_id: UUID | None = None) -> None:
        """Raise unless the actor may perform ``action``.

        Autorização: igual a ``can``.
        Erros: NotFound se o registro (ou a tabela) não existir ou não for legível, inclusive de
        outra organização; Forbidden se for legível mas a ação for negada; InvalidInput.
        Efeitos: nenhum.
        """
        readable, allowed = _decide(actor, action, table_key, record_id)
        if not readable:
            raise NotFound()
        if not allowed:
            raise Forbidden()

    @service_method(read_only=False, since="0.1.0")
    def grant_record_access(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        action: str,
        group_id: UUID | None = None,
        role_id: UUID | None = None,
        membership_user_id: UUID | None = None,
    ) -> RecordGrantInfo:
        """Grant ``action`` on one record to a group, a role or a person; repeating it is idempotent (#539).

        Autorização: a mesma das telas de gestão de acesso: leitura do registro e a capacidade
        ``access.manage`` (administrador ou papel que a carrega).
        Erros: NotFound para registro inexistente, ilegível ou de outra organização; Forbidden sem a
        capacidade; InvalidInput para tabela não exposta ou derivada (o acesso desta é gerido na
        âncora, #564), ação fora de read/update/delete, nenhum ou mais de um destinatário, ou grupo,
        papel ou pessoa de outra organização ou inativos.
        Efeitos: grava a concessão (auditada) na transação do chamador; uma concessão viva igual é
        devolvida sem gravar.
        """
        from skeleton.access.models import RecordGrant
        from skeleton.access.services import create_record_grant

        model, table, subject = _grant_target(
            actor, table_key, record_id, action, group_id, role_id, membership_user_id
        )
        record_sysid = as_uuid(record_id, field="record_id")
        existing = RecordGrant.objects.filter(table=table, record_sysid=record_sysid, action=action, **subject).first()
        if existing is not None:
            return _grant_info(existing, model._meta.label_lower)
        grant = create_record_grant(
            user=_user(actor), data={"table": table, "record_sysid": record_sysid, "action": action, **subject}
        )
        return _grant_info(grant, model._meta.label_lower)

    @service_method(read_only=False, since="0.1.0")
    def revoke_record_access(
        self,
        *,
        actor: AbstractBaseUser,
        table_key: str,
        record_id: UUID,
        action: str,
        group_id: UUID | None = None,
        role_id: UUID | None = None,
        membership_user_id: UUID | None = None,
    ) -> None:
        """Revoke the record grant of that subject and action; without one, nothing changes (#539).

        Autorização: igual a ``grant_record_access``.
        Erros: os de ``grant_record_access``.
        Efeitos: exclusão lógica da concessão; vale na requisição seguinte.
        """
        from skeleton.access.models import RecordGrant
        from skeleton.access.services import revoke_link

        _model_, table, subject = _grant_target(
            actor, table_key, record_id, action, group_id, role_id, membership_user_id
        )
        grant = RecordGrant.objects.filter(
            table=table, record_sysid=as_uuid(record_id, field="record_id"), action=action, **subject
        ).first()
        if grant is not None:
            revoke_link(grant, user=_user(actor))

    @service_method(read_only=True, since="0.4.0")
    def record_grants(self, *, actor: AbstractBaseUser, table_key: str, record_id: UUID) -> tuple[RecordGrantInfo, ...]:
        """The live record grants of one record (at most 500), oldest first (#670).

        For a sharing page: who reads or writes the record by group, role or person.
        Autorização: igual a ``grant_record_access``: leitura do registro e a capacidade
        ``access.manage``.
        Erros: NotFound para registro inexistente, ilegível ou de outra organização; Forbidden sem
        a capacidade; InvalidInput para tabela não exposta ou derivada.
        Efeitos: nenhum.
        """
        from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
        from skeleton.access.models import RecordGrant

        _refuse_derived(table_key)
        model = _model(table_key)
        if model is None:
            raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
        identifier = as_uuid(record_id, field="record_id")
        user = _user(actor)
        if not _grant_record_visible(model, user, identifier):
            raise NotFound()
        try:
            require_capability(user, ACCESS_MANAGE)
        except PermissionDenied:
            raise Forbidden() from None
        rows = (
            RecordGrant.objects.filter(table__model_label=model._meta.label_lower, record_sysid=identifier)
            .select_related("membership")
            .order_by("created_at", "sysid")[:MAX_RECORD_IDS]
        )
        return tuple(_grant_info(grant, model._meta.label_lower) for grant in rows)

    @service_method(read_only=True, since="0.1.0")
    def granted_record_ids(
        self, *, actor: AbstractBaseUser, table_key: str, record_ids: tuple[UUID, ...], action: str = "read"
    ) -> tuple[UUID, ...]:
        """Which of ``record_ids`` the actor holds an explicit record grant for (membership, group or role).

        Autorização: vínculo ativo do ator; só as concessões do próprio ator, na organização do
        contexto; não dispensa a TablePermission nem diz se o registro existe (#343). Numa tabela
        derivada (#564), as linhas cuja âncora tem concessão ao ator, entre as que ele pode tocar
        com a ação.
        Erros: InvalidInput para tabela desconhecida ou não exposta, ação fora de read/update/delete,
        identificador inválido ou mais de 500 identificadores.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import _grant_ids

        if action not in GRANT_ACTIONS:
            raise InvalidInput({"action": [gettext("Use uma de: %(value1)s.") % {"value1": ", ".join(GRANT_ACTIONS)}]})
        model = _model(table_key, derived=True)
        if model is None:
            raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
        if not isinstance(record_ids, tuple) or len(record_ids) > MAX_RECORD_IDS:
            raise InvalidInput(
                {"record_ids": [gettext("Informe até %(value1)s identificadores.") % {"value1": MAX_RECORD_IDS}]}
            )
        identifiers = [as_uuid(value, field="record_ids") for value in record_ids]
        if not identifiers:
            return ()
        from skeleton.access.derivation import is_derived

        if is_derived(model):
            # Grants live on the anchor (#564): a row is granted when its anchor is, among the rows the
            # actor may act on.
            try:
                return tuple(sorted(self._derived_grants(model, _user(actor), action, identifiers), key=str))
            except PermissionDenied:
                return ()
        try:
            granted = set(_grant_ids(model, _user(actor), action).filter(record_sysid__in=identifiers))
        except PermissionDenied:
            return ()
        return tuple(sorted(granted, key=str))

    @staticmethod
    def _derived_grants(model: Any, actor: Any, action: str, identifiers: list[UUID]) -> set[UUID]:
        """Rows of a derived table whose anchor carries a grant to the actor, among those it may act on."""
        from skeleton.access.derivation import DERIVED_ACTION_MAP, access_route
        from skeleton.access.policies import _grant_ids, authorized_queryset

        route = access_route(model)
        if route is None:
            return set()
        mapped = DERIVED_ACTION_MAP[action]
        anchors = _grant_ids(route.anchor, actor, mapped)
        rows = authorized_queryset(model, user=actor, action=action).filter(
            pk__in=identifiers, **{f"{route.path}__in": anchors}
        )
        return set(rows.values_list("sysid", flat=True))

    @service_method(read_only=True, since="0.1.0")
    def capabilities(self, *, actor: AbstractBaseUser) -> tuple[str, ...]:
        """Return the actor's organizational capabilities, sorted.

        Autorização: vínculo ativo; capacidades vêm só de papéis internos (direto ou por grupo).
        Erros: nenhum além do contrato do contexto.
        Efeitos: nenhum.
        """
        from skeleton.access.capabilities import capabilities_for

        return tuple(sorted(capabilities_for(_user(actor))))

    @service_method(read_only=True, since="0.1.0")
    def my_groups(self, *, actor: AbstractBaseUser) -> tuple[GroupSummary, ...]:
        """Return the live groups the actor belongs to in the current organization.

        Autorização: o próprio ator.
        Erros: Forbidden sem vínculo ativo.
        Efeitos: nenhum.
        """
        from skeleton.access.models import AccessGroup
        from skeleton.access.policies import group_ids

        groups = AccessGroup.objects.filter(pk__in=group_ids(_user(actor))).order_by("code", "sysid")
        return tuple(GroupSummary(group.pk, group.code, group.name) for group in groups)

    @service_method(read_only=True, since="0.15.0")
    def profile_group(self, *, actor: AbstractBaseUser, profile_id: str) -> GroupSummary | None:
        """Return the group an app's access profile keeps in this organization, or ``None`` (#1059).

        The group the reconciliation created for ``profile_id`` (``<app_label>.<name>``), so the
        app's setup can offer it by default when it grants access to a record. ``None`` until the
        profile's app is first effective here.
        Autorização: vínculo ativo do ator, como ``OrganizationService.groups``.
        Erros: InvalidInput para identificador de perfil inválido.
        Efeitos: nenhum.
        """
        from skeleton.access.models import AccessGroup
        from skeleton.access.policies import active_membership

        if (
            not isinstance(profile_id, str)
            or len(profile_id) > 64
            or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", profile_id)
        ):
            raise InvalidInput({"profile_id": [gettext("Use o identificador <app>.<perfil>.")]})
        active_membership(_user(actor))
        group = AccessGroup.objects.filter(profile_id=profile_id).first()
        return GroupSummary(group.pk, group.code, group.name) if group is not None else None

    @service_method(read_only=False, since="0.1.0")
    def grant_member_table_access(
        self, *, actor: AbstractBaseUser, table_key: str, actions: tuple[str, ...]
    ) -> tuple[str, ...]:
        """Give the built-in ``member`` role ``actions`` on an exposed table; return what was added.

        Autorização: ``access.manage`` (administrador da organização), pelo mesmo serviço de
        concessão da gestão de acesso (lock da organização e auditoria). Ações que o papel já
        tem são puladas, então repetir não muda nada.
        Erros: InvalidInput para tabela não exposta ou ação inválida; Forbidden sem
        ``access.manage``.
        Efeitos: grava ``TablePermission`` na transação do chamador.
        """
        from skeleton.access.capabilities import ACCESS_MANAGE, has_capability
        from skeleton.access.models import Role, TablePermission
        from skeleton.access.policies import table_definition
        from skeleton.access.services import grant_table_permission

        if not has_capability(_user(actor), ACCESS_MANAGE):
            raise Forbidden()
        model = _model(table_key)
        if model is None:
            raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
        if not isinstance(actions, tuple) or not actions:
            raise InvalidInput({"actions": [gettext("Informe as ações.")]})
        for action in actions:
            _action(action)
        table, role = table_definition(model), Role.objects.filter(code="member", is_builtin=True).first()
        if table is None or role is None:
            raise InvalidInput({"table_key": [gettext("Catálogo ou papel member indisponível.")]})
        granted = []
        for action in dict.fromkeys(actions):
            if not TablePermission.objects.filter(role=role, table=table, action=action).exists():
                grant_table_permission(user=_user(actor), data={"role": role, "table": table, "action": action})
                granted.append(action)
        return tuple(granted)

    @service_method(read_only=True, since="0.42.0")
    def member_table_access(self, *, actor: AbstractBaseUser, table_key: str) -> tuple[str, ...]:
        """Return the actions the built-in ``member`` role has on an exposed table, sorted (#1486).

        What ``grant_member_table_access`` would find already given, so a settings screen can say
        whether the team has access before offering to give it.
        Autorização: ``apps.manage`` ou ``access.manage``.
        Erros: Forbidden sem nenhuma das duas; InvalidInput para tabela não exposta.
        Efeitos: nenhum.
        """
        from skeleton.access.capabilities import ACCESS_MANAGE, APPS_MANAGE, capabilities_for
        from skeleton.access.models import TablePermission
        from skeleton.access.policies import table_definition

        if not {ACCESS_MANAGE, APPS_MANAGE} & capabilities_for(_user(actor)):
            raise Forbidden()
        model = _model(table_key)
        table = table_definition(model) if model is not None else None
        if table is None:
            raise InvalidInput({"table_key": [gettext("Tabela desconhecida ou não exposta.")]})
        rows = TablePermission.objects.filter(
            table=table, role__code="member", role__is_builtin=True, role__deleted_at__isnull=True
        )
        return tuple(sorted(set(rows.values_list("action", flat=True))))

    @service_method(read_only=True, since="0.18.0")
    def group_members(self, *, actor: AbstractBaseUser, group_id: UUID) -> tuple[GroupMemberInfo, ...]:
        """Return the live members of one access group in the current organization (#1106).

        Autorização: ``access.manage`` (mesma capacidade das telas de grupos).
        Erros: Forbidden sem ``access.manage``; NotFound para grupo inexistente ou de outra
        organização; InvalidInput para identificador inválido.
        Efeitos: nenhum.
        """
        from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
        from skeleton.access.models import AccessGroup, GroupMember

        try:
            require_capability(_user(actor), ACCESS_MANAGE)
        except PermissionDenied:
            raise Forbidden() from None
        group = AccessGroup.objects.filter(pk=as_uuid(group_id, field="group_id")).first()
        if group is None:
            raise NotFound()
        rows = (
            GroupMember.objects.filter(group=group)
            .select_related("membership")
            .order_by("created_at", "sysid")[:MAX_RECORD_IDS]
        )
        return tuple(
            GroupMemberInfo(
                sysid=row.pk,
                group_id=row.group_id,
                membership_id=row.membership_id,
                user_id=row.membership.user_id,
                revision=row.revision,
            )
            for row in rows
        )

    @service_method(read_only=False, since="0.18.0")
    def add_group_member(self, *, actor: AbstractBaseUser, group_id: UUID, user_id: UUID) -> GroupMemberInfo:
        """Add an active organization member to an access group; repeating is idempotent (#1106).

        Autorização: ``access.manage`` (mesma capacidade das telas de grupos), pelo serviço
        ``skeleton.access.services.add_group_member`` (lock da organização e auditoria).
        Erros: Forbidden sem ``access.manage``; NotFound para grupo inexistente ou de outra
        organização; InvalidInput para pessoa sem vínculo ativo nesta organização ou conta de
        serviço em grupo privilegiado.
        Efeitos: grava ``GroupMember`` (auditado) na transação do chamador; se a pessoa já integra
        o grupo, devolve o vínculo atual sem gravar novamente.
        """
        from django.core.exceptions import ValidationError

        from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
        from skeleton.access.models import AccessGroup, GroupMember
        from skeleton.access.services import add_group_member as _add_group_member
        from skeleton.tenancy.models import Membership

        user = _user(actor)
        try:
            require_capability(user, ACCESS_MANAGE)
        except PermissionDenied:
            raise Forbidden() from None
        group = AccessGroup.objects.filter(pk=as_uuid(group_id, field="group_id")).first()
        if group is None:
            raise NotFound()
        membership = Membership.objects.filter(
            user_id=as_uuid(user_id, field="user_id"),
            is_active=True,
            user__is_active=True,
            user__deleted_at__isnull=True,
        ).first()
        if membership is None:
            raise InvalidInput({"user_id": [gettext("Pessoa indisponível nesta organização.")]})
        existing = GroupMember.objects.filter(group=group, membership=membership).first()
        if existing is not None:
            return GroupMemberInfo(
                sysid=existing.pk,
                group_id=existing.group_id,
                membership_id=existing.membership_id,
                user_id=membership.user_id,
                revision=existing.revision,
            )
        try:
            link = _add_group_member(user=user, data={"group": group, "membership": membership})
        except ValidationError as exc:
            raise InvalidInput(
                exc.message_dict if hasattr(exc, "message_dict") else {"group_id": exc.messages}
            ) from None
        return GroupMemberInfo(
            sysid=link.pk,
            group_id=link.group_id,
            membership_id=link.membership_id,
            user_id=membership.user_id,
            revision=link.revision,
        )

    @service_method(read_only=False, since="0.18.0")
    def remove_group_member(
        self, *, actor: AbstractBaseUser, group_id: UUID, user_id: UUID, expected_revision: int
    ) -> None:
        """Remove a member from an access group with CAS and last-administrator protection (#1106).

        Autorização: ``access.manage`` (mesma capacidade das telas de grupos), pelo serviço
        ``skeleton.access.services.revoke_link`` (lock da organização, proteção do último
        administrador e auditoria).
        Erros: Forbidden sem ``access.manage``; NotFound para grupo ou associação inexistentes ou
        de outra organização; Conflict("stale_revision") quando ``expected_revision`` diverge;
        Conflict("last_administrator") se remover o último administrador; InvalidInput.
        Efeitos: exclusão lógica de ``GroupMember`` (auditada) na transação do chamador.
        """
        from skeleton.access.capabilities import ACCESS_MANAGE, require_capability
        from skeleton.access.models import AccessGroup, GroupMember
        from skeleton.access.services import LastAdministrator, organization_lock, revoke_link

        user = _user(actor)
        try:
            require_capability(user, ACCESS_MANAGE)
        except PermissionDenied:
            raise Forbidden() from None
        if type(expected_revision) is not int or expected_revision < 1:
            raise InvalidInput({"expected_revision": [gettext("Informe a revisão do vínculo no grupo.")]})
        group_uuid = as_uuid(group_id, field="group_id")
        user_uuid = as_uuid(user_id, field="user_id")
        with organization_lock(user, capability=ACCESS_MANAGE):
            group = AccessGroup.objects.filter(pk=group_uuid).first()
            if group is None:
                raise NotFound()
            link = GroupMember.objects.select_for_update().filter(group=group, membership__user_id=user_uuid).first()
            if link is None:
                raise NotFound()
            if link.revision != expected_revision:
                raise Conflict("stale_revision")
            try:
                revoke_link(link, user=user)
            except LastAdministrator:
                raise Conflict("last_administrator") from None
