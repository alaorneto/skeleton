"""Help of the instance (#1278): the articles apps declare and the one help center that shows them.

Two contracts, both public to apps (``skeleton.system.import_boundary.PUBLIC_CORE_NAMES``):

- **Articles.** An app declares ``runtime.help`` in its manifest (format in
  :mod:`skeleton.system.packaging.help_articles`). :func:`help_catalog` reads every installed
  app's articles once per process, as immutable values: code never changes at runtime. An app
  whose articles fail the rules is left out of the catalog and reported by check ``E071``; the app
  itself loads normally. :func:`person_help_catalog` keeps the articles one person reads, the
  same wherever she opens the Ajuda (#1328): ``member`` articles of the apps effective in her
  organizations, ``organization_admin`` ones of the organizations she administers and
  ``platform`` ones when she holds a platform role (:mod:`skeleton.system.help_scope`).
  :func:`effective_help_catalog` keeps, inside an organization, only the apps effective there.
- **Help center.** One app registers the help center with :func:`register_help_center` in
  ``AppConfig.ready()``. The core mounts the center's URL modules at the fixed routes
  ``/o/<org>/help/`` and ``/help/`` (``skeleton.web.help``; ``/platform/help/`` redirects to
  ``/help/``) and shows the **Ajuda** button in the header of every page whose person has some
  article to read, except inside an organization where the center is not effective. The core
  never imports the center: it only knows its label and the names of its URL modules. A second,
  different registration is refused and reported by check ``E072``.

The catalog holds data only: Markdown of the closed dialect (rendered by
``skeleton.common.markdown.render_html``), never HTML, paths or code.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

logger = logging.getLogger("skeleton.system.help")
AUDIENCES = ("member", "organization_admin", "platform")


@dataclass(frozen=True)
class HelpCategory:
    """A category of the catalog; shared by every app that declares the same ``id``."""

    id: str
    label: str
    order: int


@dataclass(frozen=True)
class HelpArticle:
    """One article of an app; ``key`` is ``<app_label>/<slug>``, stable while the slug is."""

    key: str
    app_label: str
    app_name: str
    slug: str
    title: str
    category: str
    summary: str
    keywords: tuple[str, ...]
    audience: str
    routes: tuple[str, ...]
    order: int
    body: str


@dataclass(frozen=True)
class HelpCatalog:
    """Categories and articles in display order (category order, then article order and title)."""

    categories: tuple[HelpCategory, ...]
    articles: tuple[HelpArticle, ...]

    def article(self, key: str) -> HelpArticle | None:
        return next((article for article in self.articles if article.key == key), None)

    def category(self, identifier: str) -> HelpCategory | None:
        return next((category for category in self.categories if category.id == identifier), None)

    @property
    def route_keys(self) -> frozenset[str]:
        return frozenset(route for article in self.articles for route in article.routes)

    def only(self, *, apps: frozenset[str] | None = None, audiences: tuple[str, ...] = AUDIENCES) -> HelpCatalog:
        """The same catalog with only the articles of ``apps`` and ``audiences``, and their categories."""
        return self._keep(lambda article: (apps is None or article.app_label in apps) and article.audience in audiences)

    def _keep(self, wanted: Any) -> HelpCatalog:
        articles = tuple(article for article in self.articles if wanted(article))
        used = {article.category for article in articles}
        return HelpCatalog(tuple(category for category in self.categories if category.id in used), articles)


@dataclass(frozen=True)
class HelpCenter:
    """The help center of the instance, registered by its owner app.

    ``urls`` and ``account_urls`` are dotted names of URL modules of the owner app; the core
    mounts them under ``/o/<org>/help/`` (namespace ``help``) and ``/help/`` (namespace
    ``account_help``, #1328), outside any organization. Each must name one route ``home``: the
    target of the header button. With ``account_urls``, ``/platform/help/`` redirects to ``/help/``;
    a center with only ``platform_urls`` keeps it mounted under ``/platform/help/`` as before.
    """

    owner_app: str
    urls: str
    platform_urls: str = ""
    account_urls: str = ""


_CACHE: dict[str, Any] = {"catalog": None, "problems": None}
_centers: list[HelpCenter] = []
_rejected: list[str] = []


def _load() -> tuple[HelpCatalog, MappingProxyType]:
    from skeleton.system.app_registry import all_apps
    from skeleton.system.packaging.help_articles import HelpPackageError, read_help_directory

    categories: dict[str, HelpCategory] = {}
    articles: list[HelpArticle] = []
    problems: dict[str, str] = {}
    for manifest in all_apps():
        if not manifest.help_root:
            continue
        try:
            package = read_help_directory(manifest.help_root)
        except HelpPackageError as error:
            problems[manifest.app_label] = f"{error.code}: {error}"
            logger.warning("help.invalid", extra={"app_label": manifest.app_label, "code": error.code})
            continue
        for category in package.categories:
            # The first app (by label) names a shared category; the lowest order wins.
            known = categories.get(category.id)
            if known is None:
                categories[category.id] = HelpCategory(category.id, category.label, category.order)
            elif category.order < known.order:
                categories[category.id] = HelpCategory(category.id, known.label, category.order)
        for entry in package.articles:
            articles.append(
                HelpArticle(
                    key=f"{manifest.app_label}/{entry.slug}",
                    app_label=manifest.app_label,
                    app_name=str(manifest.label),
                    slug=entry.slug,
                    title=entry.title,
                    category=entry.category,
                    summary=entry.summary,
                    keywords=entry.keywords,
                    audience=entry.audience,
                    routes=entry.routes,
                    order=entry.order,
                    body=entry.body,
                )
            )
    ordered = sorted(categories.values(), key=lambda category: (category.order, category.label, category.id))
    rank = {category.id: index for index, category in enumerate(ordered)}
    articles.sort(key=lambda article: (rank[article.category], article.order, article.title, article.key))
    return HelpCatalog(tuple(ordered), tuple(articles)), MappingProxyType(problems)


def help_catalog() -> HelpCatalog:
    """Every valid article of every installed app, read once per process."""
    if _CACHE["catalog"] is None:
        _CACHE["catalog"], _CACHE["problems"] = _load()
    return _CACHE["catalog"]


def help_problems() -> MappingProxyType:
    """``{app_label: reason}`` of the apps whose articles were left out (check E071)."""
    help_catalog()
    return _CACHE["problems"]


def forget() -> None:
    """Tests only: read the articles again on the next call."""
    _CACHE["catalog"] = _CACHE["problems"] = None


def effective_help_catalog(*, audiences: tuple[str, ...] = AUDIENCES) -> HelpCatalog:
    """The catalog for the current context: in an organization, only apps effective there.

    Outside an organization (the platform's help) every installed app is kept: the platform
    administrator reads the documentation of whatever the instance offers.
    """
    from skeleton.tenancy.context import current_context

    catalog = help_catalog()
    if current_context().organization_id is None:
        return catalog.only(audiences=audiences)
    from skeleton.system.applications import application_states

    states = application_states()
    effective = frozenset(label for label, state in states.items() if state.get("effective"))
    return catalog.only(apps=effective, audiences=audiences)


def person_help_catalog(user: Any, *, organization_ids: Any = None) -> HelpCatalog:
    """The articles ``user`` reads (#1328), the same on every page; empty without a help center.

    ``member`` articles of the apps effective in her organizations where the center is effective,
    ``organization_admin`` ones of the organizations she administers and ``platform`` ones when
    she holds a platform role (:func:`skeleton.system.help_scope.person_help_scope`).
    """
    from .help_scope import person_help_scope

    scope = person_help_scope(user, organization_ids=organization_ids)
    if scope.empty:
        return HelpCatalog((), ())
    allowed = {"member": scope.member_apps, "organization_admin": scope.admin_apps}
    return help_catalog()._keep(
        lambda article: (
            scope.platform
            if article.audience == "platform"
            else article.app_label in allowed.get(article.audience, frozenset())
        )
    )


def register_help_center(center: HelpCenter) -> HelpCenter:
    """Register in ``AppConfig.ready()``; never raises, so one app never stops the instance.

    The same object registered again changes nothing; a second, different center is left out and
    reported by check ``skeleton.E072``.
    """
    if not isinstance(center, HelpCenter):
        _reject(f"{center!r}: register_help_center takes a HelpCenter")
        return center
    if _centers and _centers[0] != center:
        _reject(f"{center.owner_app}: the help center of {_centers[0].owner_app} is already registered")
        return _centers[0]
    if not _centers:
        _centers.append(center)
        from .help_scope import register_help_scope_consumers

        register_help_scope_consumers()  # The copy is only read with a center (#1328).
    return center


def help_center() -> HelpCenter | None:
    """The registered help center, if any app registered one."""
    return _centers[0] if _centers else None


def help_center_problems() -> list[str]:
    """Problems of the registration (check E072): refused calls and a center the instance cannot serve."""
    from skeleton.system.app_registry import get_app

    problems = list(_rejected)
    center = help_center()
    if center is None:
        return problems
    try:
        manifest = get_app(center.owner_app)
    except KeyError:
        return [*problems, f"{center.owner_app}: the owner of the help center is not an installed app"]
    if manifest.library:
        problems.append(f"{center.owner_app}: a first-party library cannot serve the help center")
    from django.apps import apps

    config = next((item for item in apps.get_app_configs() if item.label == manifest.app_label), None)
    package = config.name if config is not None else ""
    for name in (center.urls, center.platform_urls, center.account_urls):
        if name and package and not name.startswith(package + "."):
            problems.append(f"{center.owner_app}: {name} is not a module of the owner app")
    if not center.urls:
        problems.append(f"{center.owner_app}: the help center needs urls")
    return problems


def _reject(problem: str) -> None:
    if problem not in _rejected:
        _rejected.append(problem)


def unregister_help_center() -> None:
    """Tests only: remove the registration (restore it at the end of the test)."""
    from .help_scope import unregister_help_scope_consumers

    _centers.clear()
    _rejected.clear()
    unregister_help_scope_consumers()
