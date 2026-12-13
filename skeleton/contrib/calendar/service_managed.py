"""Events managed by another app (#537, #929)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext

from skeleton.service_api import service_method
from skeleton.tenancy.context import current_context

from .service_support import (
    MAX_INVITES,
    _managed_by,
    _managed_calendar,
    _portal_app,
    _put_from_portal,
    _readable_ids,
    _require_source,
)
from .service_types import (
    EventInfo,
    event_info,
)


class ManagedEventMethods:
    """Methods of ``CalendarService`` on events another app manages."""

    __slots__ = ()

    @service_method(read_only=False, since="0.1.0", allow_system=True, allow_external=True)
    def put_managed_event(
        self,
        *,
        actor: Any,
        source_app: str,
        source_key: str,
        calendar_id: UUID,
        data: dict[str, Any],
        attendee_user_ids: tuple[UUID, ...] = (),
        source_path: str = "",
    ) -> EventInfo:
        """Create or update the event that projects a record of ``source_app`` (idempotent, silent).

        Only the app that owns the record passes its own label (the API is in process: checked by
        code review). The title names the kind of appointment, never a third party; the details
        stay in the source app, reached by ``source_path``.
        Autorização: update no calendário (``can_write``); em ``system_context`` da organização
        (``actor=None``), aceito, e o organizador é o dono do calendário. No portal (desde 0.6.0,
        #741), só de dentro de um método ``allow_external`` de ``source_app`` e só num calendário
        gerenciado por ela (``source_app`` do calendário); o organizador é o dono do calendário, a
        pessoa externa é o ator da auditoria e os participantes ficam como estão
        (``attendee_user_ids`` vazio).
        Erros: NotFound para calendário inexistente, ilegível, de outra organização ou, no portal,
        não gerenciado pela app; Forbidden se for só legível ou, no portal, para app de origem que
        não é a que chama ou evento da chave fora de um calendário dela;
        Forbidden("external_not_allowed") no portal fora de um método ``allow_external`` de app;
        InvalidInput para ``description``, campo desconhecido, app de origem desconhecida, inativa
        ou o próprio calendário, chave inválida, caminho fora de ``apps/<source_app>/``, horários
        inválidos, participante que não é membro ativo ou participantes no portal.
        Efeitos: cria ou atualiza o único evento vivo da chave (privado por padrão, sem
        recorrência) e deixa os participantes exatamente em ``attendee_user_ids``, todos
        ``accepted``, sem notificar ninguém; repetir com os mesmos dados não muda revisão nem
        ``sequence``; outro ``calendar_id`` exclui o evento antigo e cria outro.
        """
        from skeleton.service_api import InvalidInput, as_uuid

        from . import services

        portal = _portal_app(source_app)
        _require_source(source_app, source_key)
        if not isinstance(source_path, str):
            raise InvalidInput({"source_path": [gettext("Use um caminho relativo.")]})
        if portal is not None:
            return _put_from_portal(portal, source_key, calendar_id, data, attendee_user_ids, source_path)
        calendar = _managed_calendar(actor, calendar_id)
        if not isinstance(attendee_user_ids, tuple) or len(attendee_user_ids) > MAX_INVITES:
            raise InvalidInput(
                {"attendee_user_ids": [gettext("Informe até %(value1)s pessoas.") % {"value1": MAX_INVITES}]}
            )
        identifiers = tuple(as_uuid(value, field="attendee_user_ids") for value in attendee_user_ids)
        event = services.put_managed_event(
            actor=actor,
            calendar=calendar,
            source_app=source_app,
            source_key=source_key,
            source_path=source_path,
            data=dict(data) if isinstance(data, dict) else data,
            attendee_user_ids=identifiers,
        )
        return event_info(actor, event)

    @service_method(read_only=False, since="0.1.0", allow_system=True, allow_external=True)
    def remove_managed_event(self, *, actor: Any, source_app: str, source_key: str) -> None:
        """Delete the event of ``(source_app, source_key)`` with its attendees; idempotent and silent.

        Autorização: update no calendário do evento; em ``system_context`` da organização, aceito.
        No portal (desde 0.6.0, #741), só de dentro de um método ``allow_external`` de
        ``source_app`` e só num calendário gerenciado por ela.
        Erros: Forbidden se o evento for só legível ou, no portal, para app de origem que não é a
        que chama; Forbidden("external_not_allowed") no portal fora de um método
        ``allow_external`` de app; InvalidInput para app de origem desconhecida, inativa ou a
        próprio calendário, ou chave inválida. Sem evento (ou ilegível, ou no portal fora de um
        calendário da app): nada muda.
        Efeitos: exclusão lógica do evento e dos participantes, sem notificação.
        """
        from skeleton.service_api import Forbidden

        from . import services
        from .policies import can_write

        portal = _portal_app(source_app)
        _require_source(source_app, source_key)
        with transaction.atomic(using=current_context().using):
            event = services.managed_event_row(source_app, source_key, lock=True)
            if event is None:
                return
            if portal is not None:
                if not _managed_by(event.calendar, portal):
                    return
            elif actor is not None:
                if not _readable_ids(actor, event):
                    return
                if not can_write(actor, event.calendar):
                    raise Forbidden()
            services.remove_event_rows(event)

    @service_method(read_only=True, since="0.1.0", allow_system=True, allow_external=True)
    def managed_event(self, *, actor: Any, source_app: str, source_key: str) -> EventInfo | None:
        """The live event of ``(source_app, source_key)`` as the actor may see it, or ``None``.

        Autorização: leitura do calendário ou convite; em ``system_context`` da organização, aceito.
        No portal (desde 0.6.0, #741), só de dentro de um método ``allow_external`` de
        ``source_app``, e só o evento num calendário gerenciado por ela.
        Erros: Forbidden no portal para app de origem que não é a que chama;
        Forbidden("external_not_allowed") no portal fora de um método ``allow_external`` de app;
        InvalidInput para app de origem desconhecida, inativa ou o próprio calendário, ou chave
        inválida.
        Efeitos: nenhum.
        """
        from . import services

        portal = _portal_app(source_app)
        _require_source(source_app, source_key)
        event = services.managed_event_row(source_app, source_key)
        if event is None:
            return None
        if portal is not None:
            return event_info(None, event) if _managed_by(event.calendar, portal) else None
        if actor is not None and not _readable_ids(actor, event):
            return None
        return event_info(actor, event)
