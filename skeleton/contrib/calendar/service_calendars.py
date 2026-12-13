"""Calendars: personal, shared and claimed ones and their links (#929)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils.translation import gettext

from skeleton.access.policies import authorized_queryset
from skeleton.service_api import service_method
from skeleton.tenancy.context import current_context

from .models import Calendar
from .service_support import (
    _readable_calendar,
    _require_source_app,
)
from .service_types import (
    CalendarInfo,
    CalendarLinks,
    calendar_info,
)


class CalendarMethods:
    """Methods of ``CalendarService`` on calendars."""

    __slots__ = ()

    @service_method(read_only=False, since="0.1.0")
    def my_calendars(self, *, actor: Any) -> tuple[CalendarInfo, ...]:
        """Calendars the actor reads in the current organization, the default personal one first.

        Autorização: TablePermission read em skeleton_calendar.calendar e visibilidade dos registros.
        Erros: Forbidden sem a permissão de tabela; Unavailable com a app desativada.
        Efeitos: cria o calendário pessoal padrão do ator na primeira chamada, para qualquer ator
        com TablePermission de leitura, inclusive conta de serviço.
        """
        from .services import ensure_personal_calendar

        ensure_personal_calendar(actor)
        from .policies import can_write

        rows = authorized_queryset(Calendar, user=actor, action="read").order_by("-is_default", "name", "sysid")
        return tuple(calendar_info(calendar, writable=can_write(actor, calendar)) for calendar in rows)

    @service_method(read_only=True, since="0.1.0")
    def calendars(self, *, actor: Any) -> tuple[CalendarInfo, ...]:
        """Every calendar the actor reads in the current organization, without creating any (#539).

        Autorização: TablePermission read em skeleton_calendar.calendar e visibilidade dos registros.
        Erros: Forbidden sem a permissão de tabela; Unavailable com a app desativada.
        Efeitos: nenhum (``my_calendars`` é quem cria o calendário pessoal padrão).
        """
        from skeleton.service_api import Forbidden

        from .policies import can_write

        try:
            rows = authorized_queryset(Calendar, user=actor, action="read").order_by("-is_default", "name", "sysid")
            return tuple(calendar_info(calendar, writable=can_write(actor, calendar)) for calendar in rows)
        except PermissionDenied:
            raise Forbidden() from None

    @service_method(read_only=False, since="0.1.0")
    def create_shared_calendar(
        self,
        *,
        actor: Any,
        name: str,
        owner_user_id: UUID,
        timezone: str,
        writer_group_ids: tuple[UUID, ...] = (),
        reader_group_ids: tuple[UUID, ...] = (),
        idempotency_key: str,
        writer_user_ids: tuple[UUID, ...] = (),
        reader_user_ids: tuple[UUID, ...] = (),
        source_app: str = "",
        source_path: str = "",
    ) -> CalendarInfo:
        """Create a private shared calendar owned by a member, with writing delegated to groups (#539).

        For example the calendar of the appointments of one professional, written by the support
        team: the groups in ``writer_group_ids`` get ``read`` and ``update``, those in
        ``reader_group_ids`` only ``read``, by record grants of the core; ``writer_user_ids`` and
        ``reader_user_ids`` (#670) do the same for people. With ``source_app`` (#670) the calendar
        is **managed** by that app (its page there is ``source_path``, inside
        ``apps/<source_app>/``): only that app renames it, changes its access or deletes it.
        Autorização: ``create`` em skeleton_calendar.calendar e a capacidade ``access.manage``
        (a gestão de acesso do núcleo).
        Erros: Forbidden sem uma das duas; InvalidInput para nome, fuso, dono que não é membro ativo,
        grupo de outra organização, pessoa que não é membro ativo, mais de 20 grupos e pessoas,
        chave inválida, app de origem desconhecida, inativa ou o próprio calendário, ou caminho fora
        de ``apps/<source_app>/``.
        Efeitos: cria o calendário e as concessões na transação do chamador; a mesma
        ``idempotency_key`` do mesmo ator devolve o calendário já criado.
        """
        import uuid

        from skeleton.access.policies import has_table_permission
        from skeleton.service_api import Forbidden, InvalidInput, as_uuid
        from skeleton.service_api.access import AccessService
        from skeleton.service_api.organizations import OrganizationService

        from .policies import TABLE_KEY

        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 200:
            raise InvalidInput({"idempotency_key": [gettext("Chave de 1 a 200 caracteres.")]})
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 150
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
        ):
            raise InvalidInput({"name": [gettext("Informe um nome sem quebras de linha nem caracteres de controle.")]})
        if not has_table_permission(Calendar, user=actor, action="create") or (
            "access.manage" not in AccessService().capabilities(actor=actor)
        ):
            raise Forbidden()
        groups = {"update": writer_group_ids, "read": reader_group_ids}
        people = {"update": writer_user_ids, "read": reader_user_ids}
        subjects = (*groups.values(), *people.values())
        if not all(isinstance(value, tuple) for value in subjects) or sum(len(value) for value in subjects) > 20:
            raise InvalidInput({"writer_group_ids": [gettext("Informe até 20 grupos e pessoas.")]})
        if source_app:
            _require_source_app(source_app)
        if not isinstance(source_path, str):
            raise InvalidInput({"source_path": [gettext("Use um caminho relativo.")]})
        organization_id = current_context().organization_id
        sysid = uuid.uuid5(
            uuid.NAMESPACE_URL, f"skeleton-calendar:shared:{organization_id}:{actor.pk}:{idempotency_key}"
        )
        existing = Calendar.objects.filter(pk=sysid).first()
        if existing is not None:
            return calendar_info(existing, writable=True)
        owner = as_uuid(owner_user_id, field="owner_user_id")
        if not OrganizationService().member_refs(actor=actor, user_ids=(owner,)):
            raise InvalidInput({"owner_user_id": [gettext("O dono precisa ser membro ativo desta organização.")]})
        with transaction.atomic(using=current_context().using):
            calendar = Calendar(  # type: ignore[misc]  # The organization is set: this runs in a tenant context.
                sysid=sysid,
                organization_id=organization_id,
                owner_id=owner,
                visibility=Calendar.Visibility.PRIVATE,
                kind=Calendar.Kind.SHARED,
                name=name,
                timezone=timezone,
                source_app=source_app,
                source_path=source_path,
            )
            calendar.save()
            access = AccessService()
            for action, group_ids in groups.items():
                for group_id in dict.fromkeys(group_ids):
                    for granted in ("read", "update") if action == "update" else ("read",):
                        access.grant_record_access(
                            actor=actor, table_key=TABLE_KEY, record_id=calendar.pk, action=granted, group_id=group_id
                        )
            for action, user_ids in people.items():
                for user_id in dict.fromkeys(user_ids):
                    for granted in ("read", "update") if action == "update" else ("read",):
                        access.grant_record_access(
                            actor=actor,
                            table_key=TABLE_KEY,
                            record_id=calendar.pk,
                            action=granted,
                            membership_user_id=user_id,
                        )
        return calendar_info(calendar, writable=True)

    @service_method(read_only=False, since="0.4.0", allow_system=True)
    def claim_calendar(
        self, *, actor: Any, calendar_id: UUID, source_app: str, source_path: str = "", expected_revision: int
    ) -> CalendarInfo:
        """Mark a shared calendar the app created before the marker as managed by it (#670).

        For an app that created calendars with ``create_shared_calendar`` before ``source_app``
        existed: it marks them as its own, without a data migration of its own. Only the app
        that created the calendar passes its own label (the API is in process: checked by code
        review). Repeating the call with the same app and path returns the calendar unchanged,
        whatever ``expected_revision``; the same app with another path updates the path.
        Autorização: ``update`` no calendário e a capacidade ``access.manage``; em
        ``system_context`` da organização (``actor=None``), aceito.
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        sem ``update`` ou sem a capacidade; Conflict("managed_calendar") para calendário de outra
        app; Conflict("stale_revision") com a revisão desatualizada; InvalidInput para calendário
        pessoal, app de origem desconhecida, inativa ou o próprio calendário, ou caminho fora de
        ``apps/<source_app>/``.
        Efeitos: grava a origem (auditada) na transação do chamador.
        """
        from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound, as_uuid
        from skeleton.service_api.access import AccessService

        from .policies import can_write

        _require_source_app(source_app)
        if not isinstance(source_path, str):
            raise InvalidInput({"source_path": [gettext("Use um caminho relativo.")]})
        identifier = as_uuid(calendar_id, field="calendar_id")
        with transaction.atomic(using=current_context().using):
            if actor is None:
                calendar = Calendar.objects.select_for_update().filter(pk=identifier).first()
                if calendar is None:
                    raise NotFound()
            else:
                readable = _readable_calendar(actor, identifier)
                if not can_write(actor, readable) or "access.manage" not in AccessService().capabilities(actor=actor):
                    raise Forbidden()
                calendar = Calendar.objects.select_for_update().get(pk=readable.pk)
            if calendar.kind != Calendar.Kind.SHARED:
                raise InvalidInput(
                    {"calendar_id": [gettext("Só um calendário compartilhado é gerenciado por uma app.")]}
                )
            if calendar.source_app and calendar.source_app != source_app:
                raise Conflict("managed_calendar", gettext("Este calendário é gerenciado por outra app."))
            if calendar.source_app == source_app and calendar.source_path == source_path:
                return calendar_info(calendar, writable=actor is None or can_write(actor, calendar))
            if type(expected_revision) is not int or calendar.revision != expected_revision:
                raise Conflict("stale_revision", gettext("O calendário mudou."))
            calendar.source_app, calendar.source_path = source_app, source_path
            calendar.save(update_fields={"source_app", "source_path"})
        return calendar_info(calendar, writable=actor is None or can_write(actor, calendar))

    @service_method(read_only=True, since="0.4.0")
    def calendar_links(self, *, actor: Any, calendar_id: UUID) -> CalendarLinks:
        """Deprecated (#1111): the calendar has no member pages any more; removed in a later version.

        ``calendar_path`` is the page of a managed calendar in its source app (relative to the
        organization), empty otherwise; ``subscription_path`` is always empty. Offer the download
        with ``export_calendar`` and the subscription with ``issue_calendar_link`` on the app's
        own screens.
        Autorização: leitura do calendário.
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização.
        Efeitos: nenhum (emite ``DeprecationWarning``).
        """
        import warnings

        warnings.warn(
            "CalendarService.calendar_links is deprecated: use export_calendar and issue_calendar_link.",
            DeprecationWarning,
            stacklevel=3,
        )
        calendar = _readable_calendar(actor, calendar_id)
        return CalendarLinks(calendar_path=calendar.source_path, subscription_path="")
