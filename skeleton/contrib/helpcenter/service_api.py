"""HelpService: the help center's articles for other apps (#1284).

An app of the organization can show help next to its own screens (a "Saiba mais" panel, the
articles about the page) or build its own documentation feature on the catalog: every method
answers with what the person may read in the current organization — only apps effective there
and only the audiences the person has (``organization_admin`` with an administrative capability).
Articles of other apps kept in their own tables join the help center through
:func:`register_article_source`.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from skeleton.service_api import NotFound, ServiceAPI, service_method
from skeleton.service_api.errors import InvalidInput
from skeleton.system.help import HelpArticle, HelpCatalog

from .content import ArticleSource, SourceArticle, register_article_source

__all__ = [
    "ArticleSource",
    "HelpArticleData",
    "HelpArticleSummary",
    "HelpCategoryData",
    "HelpHeading",
    "HelpService",
    "SourceArticle",
    "register_article_source",
]

MAX_LIMIT = 50


@dataclass(frozen=True, slots=True)
class HelpCategoryData:
    id: str
    label: str
    articles: int


@dataclass(frozen=True, slots=True)
class HelpArticleSummary:
    key: str
    app_label: str
    app_name: str
    title: str
    category: str
    summary: str
    url: str


@dataclass(frozen=True, slots=True)
class HelpHeading:
    level: int
    text: str
    anchor: str


@dataclass(frozen=True, slots=True)
class HelpArticleData:
    key: str
    app_label: str
    app_name: str
    title: str
    category: str
    summary: str
    url: str
    html: str
    toc: tuple[HelpHeading, ...]
    previous: str | None
    next: str | None
    related: tuple[str, ...]


def _catalog(actor: AbstractBaseUser) -> HelpCatalog:
    from . import content

    return content.visible_catalog(actor=actor, platform=False)


def _url(article: HelpArticle) -> str:
    from django.urls import reverse

    from skeleton.tenancy.context import current_context

    return reverse(
        "help:article",
        kwargs={
            "organization_id": current_context().organization_id,
            "app_label": article.app_label,
            "slug": article.slug,
        },
    )


def _summary(article: HelpArticle) -> HelpArticleSummary:
    return HelpArticleSummary(
        key=article.key,
        app_label=article.app_label,
        app_name=article.app_name,
        title=article.title,
        category=article.category,
        summary=article.summary,
        url=_url(article),
    )


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= MAX_LIMIT:
        raise InvalidInput({"limit": [gettext("De 1 a %(max)s.") % {"max": MAX_LIMIT}]})
    return value


class HelpService(ServiceAPI):
    """Read-only access to the help articles the actor may read in the current organization."""

    app_label = "skeleton_helpcenter"

    @service_method(read_only=True, since="0.25.0")
    def categories(self, *, actor: AbstractBaseUser) -> tuple[HelpCategoryData, ...]:
        """The categories with at least one article the actor may read, in display order.

        Autorização: vínculo ativo; só apps efetivas e audiências do ator. Erros: nenhum além do contrato.
        """
        catalog = _catalog(actor)
        return tuple(
            HelpCategoryData(
                category.id, category.label, sum(1 for item in catalog.articles if item.category == category.id)
            )
            for category in catalog.categories
        )

    @service_method(read_only=True, since="0.25.0")
    def articles(
        self, *, actor: AbstractBaseUser, category: str | None = None, app_label: str | None = None
    ) -> tuple[HelpArticleSummary, ...]:
        """The articles the actor may read, optionally of one category or one app, in display order.

        Autorização: como ``categories``. Erros: nenhum; filtro desconhecido devolve vazio.
        """
        return tuple(
            _summary(article)
            for article in _catalog(actor).articles
            if (category is None or article.category == category)
            and (app_label is None or article.app_label == app_label)
        )

    @service_method(read_only=True, since="0.25.0")
    def article(self, *, actor: AbstractBaseUser, key: str) -> HelpArticleData:
        """One article (``<app_label>/<slug>``) rendered by the core's Markdown, with its table of contents.

        Autorização: como ``categories``. Erros: NotFound para artigo inexistente, de app não
        efetiva ou de audiência que o ator não tem (a mesma resposta).
        """
        from . import content

        page = content.article_page(_catalog(actor), key) if isinstance(key, str) else None
        if page is None:
            raise NotFound()
        article = page.article
        return HelpArticleData(
            key=article.key,
            app_label=article.app_label,
            app_name=article.app_name,
            title=article.title,
            category=article.category,
            summary=article.summary,
            url=_url(article),
            html=str(page.html),
            toc=tuple(HelpHeading(item.level, item.text, item.anchor) for item in page.toc),
            previous=page.previous.key if page.previous else None,
            next=page.next.key if page.next else None,
            related=tuple(item.key for item in page.related),
        )

    @service_method(read_only=True, since="0.25.0")
    def search(self, *, actor: AbstractBaseUser, query: str, limit: int = 20) -> tuple[HelpArticleSummary, ...]:
        """The actor's articles matching ``query``, best first (title, keywords, summary, headings, text).

        Autorização: como ``categories``. Erros: InvalidInput para ``limit`` fora de 1 a 50.
        Efeitos: nenhum; o termo não é registrado.
        """
        from . import content

        if not isinstance(query, str):
            raise InvalidInput({"query": [gettext("Texto.")]})
        return tuple(_summary(article) for article in content.search(_catalog(actor), query, limit=_limit(limit)))

    @service_method(read_only=True, since="0.25.0")
    def contextual(self, *, actor: AbstractBaseUser, route_key: str) -> tuple[HelpArticleSummary, ...]:
        """The articles that explain the page named ``route_key`` (a URL name such as ``app:list``).

        Autorização: como ``categories``. Erros: nenhum; rota desconhecida devolve vazio.
        """
        from . import content

        if not isinstance(route_key, str):
            return ()
        return tuple(_summary(article) for article in content.contextual(_catalog(actor), route_key))
