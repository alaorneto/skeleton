"""Managing a calendar and taking it out to calendar clients (#1111).

The calendar is a library: it has no member pages. What its pages did — rename, share, delete,
download the ``.ics`` and issue subscription links — is here, so the app built on the calendar
offers it on its own screens.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext

from skeleton.service_api import service_method
from skeleton.tenancy.context import current_context

from .service_support import _readable_calendar
from .service_types import CalendarInfo, CalendarSharing, FeedLink, calendar_info

FEED_SCOPE = "calendar.feed"
LINK_SCOPE = "calendar.link"  # A feed token bound to one calendar (#669).
FEED_LIFETIME = timedelta(days=365)


def _require_access_manage(actor: Any) -> None:
    from skeleton.service_api import Forbidden
    from skeleton.service_api.access import AccessService

    if "access.manage" not in AccessService().capabilities(actor=actor):
        raise Forbidden()


def _clean_name(name: Any) -> str:
    from skeleton.service_api import InvalidInput

    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 150
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
    ):
        raise InvalidInput({"name": [gettext("Informe um nome sem quebras de linha nem caracteres de controle.")]})
    return name.strip()


def _subjects(value: Any, field: str) -> frozenset[UUID]:
    from skeleton.service_api import InvalidInput, as_uuid

    if not isinstance(value, tuple):
        raise InvalidInput({field: [gettext("Informe uma tupla de identificadores.")]})
    return frozenset(as_uuid(item, field=field) for item in value)


def _revision(value: Any) -> int:
    from skeleton.service_api import InvalidInput

    if type(value) is not int:
        raise InvalidInput({"expected_revision": [gettext("Informe a revisão lida.")]})
    return value


def _sharing(actor: Any, calendar: Any) -> CalendarSharing:
    from .services import calendar_sharing

    current = calendar_sharing(actor=actor, calendar=calendar)
    return CalendarSharing(
        calendar_id=calendar.pk,
        revision=calendar.revision,
        reader_group_ids=tuple(sorted(current.reader_group_ids, key=str)),
        writer_group_ids=tuple(sorted(current.writer_group_ids, key=str)),
        reader_user_ids=tuple(sorted(current.reader_user_ids, key=str)),
        writer_user_ids=tuple(sorted(current.writer_user_ids, key=str)),
    )


class CalendarManagementMethods:
    """Methods of ``CalendarService`` that replace the former calendar pages (#1111)."""

    __slots__ = ()

    @service_method(read_only=False, since="0.19.0")
    def rename_calendar(self, *, actor: Any, calendar_id: UUID, name: str, expected_revision: int) -> CalendarInfo:
        """Rename a calendar the actor writes.

        Autorização: leitura do calendário e escrita nele (``update``; no calendário pessoal de
        outra pessoa, só com delegação de escrita).
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        sem escrita; Conflict("managed_calendar") para calendário gerenciado por uma app (muda só
        na app dona); Conflict("stale_revision") com a revisão desatualizada; InvalidInput para
        nome vazio, longo (mais de 150) ou com caracteres de controle.
        Efeitos: grava o nome (auditado) na transação do chamador.
        """
        from .services import rename_calendar

        calendar = _readable_calendar(actor, calendar_id)
        clean = _clean_name(name)
        revision = _revision(expected_revision)
        renamed = rename_calendar(actor=actor, calendar_id=calendar.pk, name=clean, expected_revision=revision)
        return calendar_info(renamed, writable=True)

    @service_method(read_only=False, since="0.19.0")
    def delete_calendar(self, *, actor: Any, calendar_id: UUID, expected_revision: int) -> None:
        """Delete (soft) a calendar without events.

        Autorização: leitura do calendário e ``delete`` nele.
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        sem ``delete``; Conflict("managed_calendar") para calendário gerenciado por uma app;
        Conflict("stale_revision") com a revisão desatualizada; Conflict("live_references") com
        eventos no calendário; InvalidInput para o calendário pessoal padrão.
        Efeitos: exclusão lógica (auditada) na transação do chamador.
        """
        from .services import delete_calendar

        calendar = _readable_calendar(actor, calendar_id)
        delete_calendar(actor=actor, calendar_id=calendar.pk, expected_revision=_revision(expected_revision))

    @service_method(read_only=True, since="0.19.0")
    def calendar_sharing(self, *, actor: Any, calendar_id: UUID) -> CalendarSharing:
        """Groups and people that read or write a calendar by record grant.

        Autorização: leitura do calendário e a capacidade ``access.manage``.
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        sem a capacidade.
        Efeitos: nenhum.
        """
        calendar = _readable_calendar(actor, calendar_id)
        _require_access_manage(actor)
        return _sharing(actor, calendar)

    @service_method(read_only=False, since="0.19.0")
    def set_calendar_sharing(
        self,
        *,
        actor: Any,
        calendar_id: UUID,
        expected_revision: int,
        reader_group_ids: tuple[UUID, ...] = (),
        writer_group_ids: tuple[UUID, ...] = (),
        reader_user_ids: tuple[UUID, ...] = (),
        writer_user_ids: tuple[UUID, ...] = (),
    ) -> CalendarSharing:
        """Share a shared calendar exactly as given: whom it leaves out loses the grant.

        Writers also read. Groups and people must belong to the current organization.
        Autorização: leitura do calendário e a capacidade ``access.manage`` (cada concessão passa
        pela gestão de acesso do núcleo).
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        sem a capacidade; Conflict("managed_calendar") para calendário gerenciado por uma app;
        Conflict("stale_revision") com a revisão desatualizada; InvalidInput para calendário
        pessoal, o mesmo grupo ou pessoa nas duas listas, mais de 50 grupos e pessoas, identificador inválido, grupo de outra organização ou
        pessoa que não é membro ativo.
        Efeitos: concede e revoga (auditado) na transação do chamador; vale na próxima requisição.
        """
        from skeleton.service_api import Conflict, InvalidInput

        from .models import Calendar
        from .services import Sharing, set_calendar_sharing

        calendar = _readable_calendar(actor, calendar_id)
        _require_access_manage(actor)
        revision = _revision(expected_revision)
        sharing = Sharing(
            reader_group_ids=_subjects(reader_group_ids, "reader_group_ids"),
            writer_group_ids=_subjects(writer_group_ids, "writer_group_ids"),
            reader_user_ids=_subjects(reader_user_ids, "reader_user_ids"),
            writer_user_ids=_subjects(writer_user_ids, "writer_user_ids"),
        )
        # One level for each group or person (#959): writing already includes reading.
        for field, readers, writers in (
            ("reader_group_ids", sharing.reader_group_ids, sharing.writer_group_ids),
            ("reader_user_ids", sharing.reader_user_ids, sharing.writer_user_ids),
        ):
            if readers & writers:
                raise InvalidInput({field: [gettext("Quem escreve também lê: informe cada um numa lista só.")]})
        with transaction.atomic(using=current_context().using):
            locked = Calendar.objects.select_for_update().get(pk=calendar.pk)
            if locked.revision != revision:
                raise Conflict("stale_revision", gettext("O calendário mudou."))
            set_calendar_sharing(actor=actor, calendar=locked, sharing=sharing)
            return _sharing(actor, locked)

    @service_method(read_only=True, since="0.19.0")
    def export_calendar(self, *, actor: Any, calendar_id: UUID, busy_only: bool = False) -> str:
        """The calendar as iCalendar (RFC 5545) text, for a download the app offers (``text/calendar``, UTF-8).

        Masked for the actor as everywhere: a private event of someone else goes as "Ocupado";
        ``busy_only`` exports only busy blocks. Managed events carry nothing of their source.
        Autorização: leitura do calendário (e, evento a evento, a mesma visibilidade das leituras).
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização;
        InvalidInput para ``busy_only`` que não seja booleano.
        Efeitos: nenhum (até ``MAX_COMPONENTS`` componentes; o corte é registrado sem dados).
        """
        from skeleton.service_api import InvalidInput

        from .ics import calendar_bytes, calendar_components, capped
        from .policies import readable_events

        if type(busy_only) is not bool:
            raise InvalidInput({"busy_only": [gettext("Informe verdadeiro ou falso.")]})
        calendar = _readable_calendar(actor, calendar_id)
        events = readable_events(actor).filter(calendar=calendar)
        body = calendar_bytes(calendar.name, capped(calendar_components(actor, events, busy_only=busy_only)))
        return body.decode("utf-8")

    @service_method(read_only=False, since="0.19.0")
    def issue_calendar_link(self, *, actor: Any, calendar_id: UUID) -> FeedLink:
        """Issue the actor's own subscription link to one calendar (#669), valid for a year.

        The link opens only that calendar; each request rereads whether the person still reads it
        (an unreadable calendar answers 404 like an unknown link, and reading it again brings the
        link back). Show the address once and never store or log it.
        Autorização: a própria pessoa autenticada, que lê o calendário; política de MFA.
        Erros: NotFound para calendário inexistente, ilegível ou de outra organização; Forbidden
        para conta de serviço, sem MFA exigida pela política ou quando a requisição vem de um token.
        Efeitos: grava o token (só o digest do segredo) na transação do chamador.
        """
        from django.urls import reverse
        from django.utils import timezone

        from skeleton.service_api.tokens import FeedTokenService

        from .policies import TABLE_KEY

        calendar = _readable_calendar(actor, calendar_id)
        issued = FeedTokenService().issue_for_record(
            actor=actor,
            name=(gettext("Calendário: %(name)s") % {"name": calendar.name})[:150],
            scope=LINK_SCOPE,
            expires_at=timezone.now() + FEED_LIFETIME,
            table_key=TABLE_KEY,
            record_id=calendar.pk,
        )
        path = reverse("skeleton_calendar_me:calendar-feed", kwargs={"token": issued.text})
        return FeedLink(path=path, expires_at=issued.expires_at)

    @service_method(read_only=False, since="0.19.0")
    def issue_personal_feed(self, *, actor: Any) -> FeedLink:
        """Issue the actor's feed of everything they read in all their organizations, valid for a year.

        Each request rereads every organization of the person with the current authorization, so
        the feed never outlives a revocation. Show the address once and never store or log it.
        Autorização: a própria pessoa autenticada; política de MFA.
        Erros: Forbidden para conta de serviço, sem MFA exigida pela política ou quando a
        requisição vem de um token.
        Efeitos: grava o token (só o digest do segredo) na transação do chamador.
        """
        from django.urls import reverse
        from django.utils import timezone

        from skeleton.service_api.tokens import FeedTokenService

        issued = FeedTokenService().issue(
            actor=actor, name=gettext("Feed do calendário"), scope=FEED_SCOPE, expires_at=timezone.now() + FEED_LIFETIME
        )
        return FeedLink(
            path=reverse("skeleton_calendar_me:feed", kwargs={"token": issued.text}), expires_at=issued.expires_at
        )
