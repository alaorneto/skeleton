"""SearchService: global search (#583), providers (#1245), context signals (#1382) and recent accesses (#1384)."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser

from skeleton.system.search_providers import HitBadge

from .base import ServiceAPI, service_method

__all__ = ["HitBadge", "SearchGroup", "SearchHit", "SearchResults", "SearchService", "record_recent_access"]


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One result: a readable record, or what the provider of an app found.

    ``sysid`` identifies the record and is ``None`` in a provider's group. ``label`` is the title
    (the table's title field, never ``__str__``, or the provider's own). Since 0.24.0: ``url``,
    the path of the result's page on the same origin (the record's page, or the app's own screen),
    and ``detail``, the second line a provider gives (a code, a state; empty for a table). Since
    0.33.0: ``badges``, up to two ``HitBadge(text, tone)`` status pills added by context signals.
    """

    sysid: UUID | None
    label: str
    url: str = ""
    detail: str = ""
    badges: tuple[HitBadge, ...] = ()


@dataclass(frozen=True, slots=True)
class SearchGroup:
    """The best hits of one table or of one provider; ``has_more`` says the group has more to find.

    ``table_key`` is empty in a provider's group. Since 0.24.0: ``key`` names the group, the
    ``table_key`` or the provider's name (``"<app>.<slug>"``).
    """

    table_key: str
    label: str
    hits: tuple[SearchHit, ...]
    has_more: bool
    key: str = ""


@dataclass(frozen=True, slots=True)
class SearchResults:
    query: str
    groups: tuple[SearchGroup, ...]


class SearchService(ServiceAPI):
    """One term over every table marked for the global search and every provider the actor may use."""

    @service_method(read_only=True, since="0.2.0")
    def search(self, *, actor: AbstractBaseUser, query: str, limit: int = 5) -> SearchResults:
        """Search the marked tables and the providers of the current organization, in groups.

        Autorização: leitura de cada tabela (TablePermission, escopos do token e app ativa) e de
        cada registro (``authorized_queryset``); cada provedor e cada sinal só rodam com a app dona
        efetiva e o portão satisfeito, e autorizam pela API de serviços da própria app. Tabela
        ilegível e provedor recusado não geram grupo; sinal recusado não gera pílula.
        Erros: InvalidInput para ``query`` fora de 2 a 200 caracteres ou ``limit`` fora de 1 a 20;
        Forbidden para ator divergente ou pessoa externa; ContextRequired sem organização no
        contexto. A falha de um provedor ou sinal nunca é erro da busca.
        Efeitos: nenhum.
        """
        from skeleton.records.search import global_search
        from skeleton.system.search import clean_term

        groups = global_search(user=actor, term=query, limit=limit)
        return SearchResults(
            query=clean_term(query),
            groups=tuple(
                SearchGroup(
                    table_key=group.table_key,
                    label=group.label,
                    hits=tuple(
                        SearchHit(sysid=hit.sysid, label=hit.label, url=hit.url, detail=hit.detail, badges=hit.badges)
                        for hit in group.hits
                    ),
                    has_more=group.has_more,
                    key=group.key,
                )
                for group in groups
            ),
        )

    @service_method(read_only=True, since="0.33.0")
    def record_recent_access(self, *, actor: AbstractBaseUser, concept: str, ref: UUID) -> None:
        """Record that ``actor`` opened ``(concept, ref)`` on a successful GET screen (#1384).

        Autorização: o próprio ator membro no contexto de tenant da organização; pessoa externa e
        ator divergente são recusados; requisições de API/token são ignoradas sem gravar.
        Erros: InvalidInput para ``concept`` fora de ``<app>.<slug>`` ou ``ref`` que não é UUID;
        Forbidden para ator divergente ou pessoa externa; ContextRequired sem organização no contexto.
        Efeitos: agenda em ``on_commit`` o upsert em ``sk_system.RecentAccess`` num contexto próprio,
        sem zerar o ``request_memo`` da requisição e sem guardar rótulo, detalhe ou URL.
        """
        from skeleton.system.recent_access import record_recent_access as _record

        _record(actor=actor, concept=concept, ref=ref)


def record_recent_access(*, actor: AbstractBaseUser, concept: str, ref: UUID) -> None:
    """Convenience entry point delegating to ``SearchService().record_recent_access`` (#1384)."""
    SearchService().record_recent_access(actor=actor, concept=concept, ref=ref)
