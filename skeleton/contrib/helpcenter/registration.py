"""What the help center registers in the core (#1284): the center, a search provider and two slots."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_lazy

LABEL = "skeleton_helpcenter"
HELP_ACTIONS = f"{LABEL}.help_actions"
ARTICLE_PANELS = f"{LABEL}.article_panels"
SEARCH_PROVIDER = f"{LABEL}.articles"


def _global_search(*, actor: Any, term: str, limit: int) -> Any:
    """Help articles in the global search of an organization, with the help center's own filters."""
    from django.urls import reverse

    from skeleton.system.search_providers import ProviderHit, ProviderResults
    from skeleton.tenancy.context import current_context

    from . import content

    organization_id = current_context().organization_id
    catalog = content.person_catalog(actor=actor)
    found = content.search(catalog, term, limit=limit + 1)
    hits = tuple(
        ProviderHit(
            label=article.title,
            url=reverse(
                "help:article",
                kwargs={"organization_id": organization_id, "app_label": article.app_label, "slug": article.slug},
            ),
            detail=article.summary,
        )
        for article in found[:limit]
    )
    return ProviderResults(hits=hits, has_more=len(found) > limit)


def register() -> None:
    from skeleton.system.help import HelpCenter, register_help_center
    from skeleton.system.search_providers import SearchProvider, register_search_provider
    from skeleton.system.slots import Slot, declare_slot

    register_help_center(
        HelpCenter(
            owner_app=LABEL,
            urls="skeleton.contrib.helpcenter.help_urls",
            account_urls="skeleton.contrib.helpcenter.account_help_urls",
        )
    )
    register_search_provider(
        SearchProvider(
            name=SEARCH_PROVIDER,
            owner_app=LABEL,
            label=gettext_lazy("Artigos de ajuda"),
            search=_global_search,
            order=900,
        )
    )
    declare_slot(
        Slot(
            name=HELP_ACTIONS,
            owner_app=LABEL,
            kind="action",
            subject=("organization_id",),
            label=gettext_lazy("Ações do Suporte"),
            description=gettext_lazy(
                "Botões no fim da página inicial e ao lado da busca, como abrir um chamado de suporte."
            ),
            limit=4,
        )
    )
    declare_slot(
        Slot(
            name=ARTICLE_PANELS,
            owner_app=LABEL,
            kind="panel",
            subject=("organization_id",),
            label=gettext_lazy("Painéis dos artigos"),
            description=gettext_lazy('Quadros abaixo de cada artigo, como "Isso ajudou?" ou um chamado relacionado.'),
            limit=3,
        )
    )
