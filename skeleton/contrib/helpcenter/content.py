"""What the help center shows to one person (#1284): audiences, articles, pages and sources.

The articles come from the core's catalog (``skeleton.system.help``): every installed app's
``runtime.help``, read once per process. This module decides, per request, which of them the
person sees and prepares the values the pages draw:

- **The person's articles** (#1328). The pages show one catalog per person, the same at
  ``/help/`` and in every organization: the core's ``person_help_catalog`` (``member`` articles
  of the apps effective in her organizations, ``organization_admin`` ones where she administers,
  ``platform`` ones with a platform role). An organization only adds what is its own: the
  sources below and the actions of the ``help_actions`` slot.
- **HelpService** keeps its contract: inside an organization, only the apps effective there and
  the audiences the person has there (:func:`organization_catalog`).
- **Article page.** The Markdown is rendered by the core's closed dialect with heading anchors;
  the table of contents comes from the same headings, so each entry points at an existing id.
- **Sources.** Other apps may add articles kept in their own tables (a knowledge base of the
  organization) with :func:`register_article_source`. A source runs in the request's tenant
  context with the person as actor, inside a savepoint; if it fails only its group is left out.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from django.utils.safestring import mark_safe
from django.utils.translation import ngettext

from skeleton.common.markdown import Heading, headings, render_html
from skeleton.system.help import HelpArticle, HelpCatalog, effective_help_catalog, help_catalog, person_help_catalog

from .search import index_for

logger = logging.getLogger("skeleton_helpcenter")
AUDIENCES = ("member", "organization_admin", "platform")
ADMIN_CAPABILITIES = frozenset({"apps.manage", "members.manage"})
RELATED_LIMIT = 5
_SOURCE_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")
MAX_SOURCE_HITS = 10


def organization_audiences(*, actor: Any) -> tuple[str, ...]:
    """The audiences the person reads in the current organization, by capability."""
    from skeleton.service_api.access import AccessService

    capabilities = set(AccessService().capabilities(actor=actor))
    if capabilities & ADMIN_CAPABILITIES:
        return ("member", "organization_admin")
    return ("member",)


def organization_catalog(*, actor: Any) -> HelpCatalog:
    """HelpService's catalog: the apps effective in the current organization, the person's audiences there."""
    return effective_help_catalog(audiences=organization_audiences(actor=actor))


def person_catalog(*, actor: Any) -> HelpCatalog:
    """The pages' catalog (#1328): the person's articles, the same in every organization and at ``/help/``."""
    return person_help_catalog(actor)


@dataclass(frozen=True)
class ArticlePage:
    article: HelpArticle
    html: str
    toc: tuple[Heading, ...]
    previous: HelpArticle | None
    next: HelpArticle | None
    related: tuple[HelpArticle, ...]


def article_page(catalog: HelpCatalog, key: str) -> ArticlePage | None:
    """The article with its table of contents, its neighbours in the category and related articles."""
    article = catalog.article(key)
    if article is None:
        return None
    siblings = [item for item in catalog.articles if item.category == article.category]
    position = siblings.index(article)
    related = _related(catalog, article)
    return ArticlePage(
        article=article,
        # render_html escapes everything typed in the article: the HTML is only the dialect's tags.
        html=mark_safe(render_html(article.body, anchors=True)),  # noqa: S308
        toc=tuple(item for item in headings(article.body) if item.level >= 2),
        previous=siblings[position - 1] if position > 0 else None,
        next=siblings[position + 1] if position + 1 < len(siblings) else None,
        related=related,
    )


def _related(catalog: HelpCatalog, article: HelpArticle) -> tuple[HelpArticle, ...]:
    """Articles sharing a keyword or a route with this one, then the same app's, at most five."""
    keywords, routes = set(article.keywords), set(article.routes)
    scored = []
    for position, other in enumerate(catalog.articles):
        if other.key == article.key:
            continue
        score = 2 * len(keywords & set(other.keywords)) + 2 * len(routes & set(other.routes))
        score += 1 if other.app_label == article.app_label else 0
        if score:
            scored.append((-score, position, other))
    scored.sort(key=lambda item: (item[0], item[1]))
    return tuple(item[2] for item in scored[:RELATED_LIMIT])


def contextual(catalog: HelpCatalog, route_key: str) -> tuple[HelpArticle, ...]:
    """The articles that explain the page named by ``route_key`` (a URL name, never an address)."""
    if not route_key:
        return ()
    return tuple(article for article in catalog.articles if route_key in article.routes)


def origin(request: Any, catalog: HelpCatalog) -> str:
    """The ``from`` route of the request when the catalog knows it; anything else is ignored."""
    value = request.GET.get("from", "")
    return value if isinstance(value, str) and value in catalog.route_keys else ""


def search(catalog: HelpCatalog, query: str, *, limit: int = 30) -> tuple[HelpArticle, ...]:
    """The person's articles matching ``query``, best first (see :mod:`skeleton.contrib.helpcenter.search`)."""
    index = index_for(help_catalog())
    allowed = frozenset(article.key for article in catalog.articles)
    return tuple(
        article
        for article in (catalog.article(hit.key) for hit in index.search(query, allowed=allowed, limit=limit))
        if article is not None
    )


def by_category(catalog: HelpCatalog) -> list[tuple[Any, tuple[HelpArticle, ...]]]:
    return [
        (category, tuple(article for article in catalog.articles if article.category == category.id))
        for category in catalog.categories
    ]


START_LIMIT = 3
JOIN_CATEGORY = "conta-e-entrada"


def start(catalog: HelpCatalog, *, joined: bool = True) -> tuple[HelpArticle, ...]:
    """The first articles to read (#1491): for everyone, in the catalog's order, never administration.

    ``joined=False`` starts with how to enter an organization, which is what the person needs first.
    """
    items = [article for article in catalog.articles if article.audience == "member"]
    if not joined:
        items.sort(key=lambda article: article.category != JOIN_CATEGORY)
    return tuple(items[:START_LIMIT])


def description(articles: tuple[HelpArticle, ...]) -> str:
    """What a category is about, in the titles of its first articles."""
    titles = [article.title for article in articles[:3]]
    more = len(articles) - len(titles)
    if not titles:
        return ""
    text = ", ".join(titles)
    if more:
        return ngettext("%(titles)s e mais %(more)s artigo.", "%(titles)s e mais %(more)s artigos.", more) % {
            "titles": text,
            "more": more,
        }
    return f"{text}."


def administrators(*, actor: Any) -> tuple[Any, ...]:
    """Who administers the organization, when it chose to say so in the app's configuration (#1491)."""
    from skeleton.service_api.applications import ApplicationService
    from skeleton.service_api.organizations import OrganizationService

    if (
        not ApplicationService()
        .my_configuration(actor=actor, app_label="skeleton_helpcenter")
        .get("show_administrators")
    ):
        return ()
    return OrganizationService().administrators(actor=actor, limit=5)


# --- Article sources of other apps -------------------------------------------------------------


@dataclass(frozen=True)
class SourceArticle:
    """One article of a source: its title, a short summary and the source app's own page."""

    title: str
    url: str
    summary: str = ""


@dataclass(frozen=True)
class ArticleSource:
    """Articles another app keeps in its own tables, shown in the help center of an organization.

    ``search(*, actor, term, limit)`` and the optional ``featured(*, actor, limit)`` return a tuple
    of :class:`SourceArticle`; they run in the request's tenant context, with the person as actor,
    and authorize through the source app's own service API. ``url`` must be a path of the same
    site (``/o/...``); anything else is dropped.
    """

    name: str
    owner_app: str
    label: Any
    search: Callable[..., tuple[SourceArticle, ...]]
    featured: Callable[..., tuple[SourceArticle, ...]] | None = None
    order: int = 100


@dataclass(frozen=True)
class SourceGroup:
    source: ArticleSource
    articles: tuple[SourceArticle, ...] = field(default_factory=tuple)


_sources: dict[str, ArticleSource] = {}


def register_article_source(source: ArticleSource) -> ArticleSource:
    """Register in ``AppConfig.ready()``; the name is ``"<owner_app>.<slug>"`` of the registering app."""
    from django.core.exceptions import ImproperlyConfigured

    if not isinstance(source, ArticleSource):
        raise ImproperlyConfigured("register_article_source takes an ArticleSource.")
    match = _SOURCE_NAME.fullmatch(source.name)
    if match is None or match["owner"] != source.owner_app or not callable(source.search):
        raise ImproperlyConfigured(f"{source.name}: an article source is named <owner_app>.<slug> and can search.")
    known = _sources.get(source.name)
    if known is not None and known != source:
        raise ImproperlyConfigured(f"{source.name}: another article source already has this name.")
    _sources[source.name] = source
    return source


def unregister_article_source(name: str) -> None:
    """Tests only."""
    _sources.pop(name, None)


def article_sources() -> tuple[ArticleSource, ...]:
    return tuple(sorted(_sources.values(), key=lambda item: (item.order, item.name)))


def _local(url: Any) -> bool:
    return isinstance(url, str) and url.startswith("/") and not url.startswith("//") and "\\" not in url


def _effective_sources(actor: Any) -> tuple[ArticleSource, ...]:
    from skeleton.service_api.applications import ApplicationService

    service = ApplicationService()
    return tuple(source for source in article_sources() if service.is_enabled(actor=actor, app_id=source.owner_app))


def source_groups(*, actor: Any, term: str = "", limit: int = MAX_SOURCE_HITS) -> tuple[SourceGroup, ...]:
    """Each effective source's articles: its search for ``term``, else its featured ones."""
    from django.db import transaction

    from skeleton.tenancy.context import current_context

    if current_context().organization_id is None:
        return ()
    groups = []
    for source in _effective_sources(actor):
        call = source.search if term else source.featured
        if call is None:
            continue
        try:
            with transaction.atomic():
                found = call(actor=actor, term=term, limit=limit) if term else call(actor=actor, limit=limit)
        except Exception:  # noqa: BLE001 - one broken source never breaks the help center
            logger.warning("docs.source_failed", extra={"event": "docs.source_failed", "source": source.name})
            continue
        articles = tuple(item for item in (found or ())[:limit] if isinstance(item, SourceArticle) and _local(item.url))
        if articles:
            groups.append(SourceGroup(source, articles))
    return tuple(groups)
