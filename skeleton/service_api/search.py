"""SearchService: the global search over the marked tables (#583) and the providers of apps (#1245)."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from django.contrib.auth.base_user import AbstractBaseUser

from .base import ServiceAPI, service_method


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One result: a readable record, or what the provider of an app found.

    ``sysid`` identifies the record and is ``None`` in a provider's group. ``label`` is the title
    (the table's title field, never ``__str__``, or the provider's own). Since 0.24.0: ``url``,
    the path of the result's page on the same origin (the record's page, or the app's own screen),
    and ``detail``, the second line a provider gives (a code, a state; empty for a table).
    """

    sysid: UUID | None
    label: str
    url: str = ""
    detail: str = ""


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
        cada registro (``authorized_queryset``); cada provedor só roda com a app dona efetiva e o
        portão dele satisfeito, e autoriza pela API de serviços da própria app. Tabela ilegível e
        provedor recusado não geram grupo.
        Erros: InvalidInput para ``query`` fora de 2 a 200 caracteres ou ``limit`` fora de 1 a 20;
        Forbidden para ator divergente ou pessoa externa; ContextRequired sem organização no
        contexto. A falha de um provedor nunca é erro da busca: o grupo dele fica de fora.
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
                        SearchHit(sysid=hit.sysid, label=hit.label, url=hit.url, detail=hit.detail)
                        for hit in group.hits
                    ),
                    has_more=group.has_more,
                    key=group.key,
                )
                for group in groups
            ),
        )
