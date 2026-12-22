"""The pages of the help center (#1284), the same views in an organization and outside one.

The core mounts these URL modules at ``/o/<org>/help/`` (``help_urls``, namespace ``help``) and
``/help/`` (``account_help_urls``, namespace ``account_help``, #1328), with its own guard around
each view: login, the tenant context and this app effective there, or login alone outside an
organization. Both show the person's articles (:mod:`skeleton.contrib.helpcenter.content`); an
organization adds its sources and the actions of the ``help_actions`` slot. The search is a POST
with CSRF: the term never goes to a URL nor to a log.
"""

from __future__ import annotations

from typing import Any

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from . import content

MAX_QUERY = 200


def _scope(request: Any, organization_id: Any = None) -> dict[str, Any]:
    account = organization_id is None
    catalog = content.person_catalog(actor=request.user)
    args: tuple[Any, ...]
    if account:
        urls = {"home": reverse("account_help:home"), "search": reverse("account_help:search")}
        namespace, args = "account_help", ()
    else:
        urls = {
            "home": reverse("help:home", kwargs={"organization_id": organization_id}),
            "search": reverse("help:search", kwargs={"organization_id": organization_id}),
        }
        namespace, args = "help", (organization_id,)
    return {
        "catalog": catalog,
        "account": account,
        "organization_id": organization_id,
        "help_urls": urls,
        "help_namespace": namespace,
        "help_args": args,
        "template": "skeleton_helpcenter/page.html",
    }


def _render(request: Any, name: str, values: dict[str, Any], status: int = 200) -> Any:
    return render(request, f"skeleton_helpcenter/{name}.html", values, status=status)


@require_safe
def home(request: Any, organization_id: Any = None) -> Any:
    values = _scope(request, organization_id)
    catalog = values["catalog"]
    route = content.origin(request, catalog)
    values.update(
        {
            "groups": content.by_category(catalog),
            "contextual": content.contextual(catalog, route),
            "start": content.start(catalog),
            "start_outside": content.start(catalog, joined=False),
            # Read by the page only when the person has no ticket to open.
            "administrators": lambda: () if values["account"] else content.administrators(actor=request.user),
            "sources": () if values["account"] else content.source_groups(actor=request.user),
        }
    )
    return _render(request, "home", values)


@require_safe
def category(request: Any, category_id: str, organization_id: Any = None) -> Any:
    values = _scope(request, organization_id)
    found = values["catalog"].category(category_id)
    if found is None:
        raise Http404
    articles = tuple(item for item in values["catalog"].articles if item.category == found.id)
    values.update(
        {
            "category": found,
            "description": content.description(articles),
            "articles": articles,
            "groups": content.by_category(values["catalog"]),
        }
    )
    return _render(request, "category", values)


@require_safe
def article(request: Any, app_label: str, slug: str, organization_id: Any = None) -> Any:
    values = _scope(request, organization_id)
    page = content.article_page(values["catalog"], f"{app_label}/{slug}")
    if page is None:
        raise Http404
    values.update(
        {
            "page": page,
            "category": values["catalog"].category(page.article.category),
            "groups": content.by_category(values["catalog"]),
        }
    )
    return _render(request, "article", values)


@require_POST
def search(request: Any, organization_id: Any = None) -> Any:
    values = _scope(request, organization_id)
    query = request.POST.get("q", "")
    query = query[:MAX_QUERY] if isinstance(query, str) else ""
    results = content.search(values["catalog"], query) if query.strip() else ()
    sources = () if values["account"] or not query.strip() else content.source_groups(actor=request.user, term=query)
    # Each result with the label of its subject (board 70): read from the catalog, no query.
    labelled = [(article, getattr(values["catalog"].category(article.category), "label", "")) for article in results]
    values.update(
        {
            "query": query,
            "results": results,
            "labelled_results": labelled,
            "sources": sources,
            "groups": content.by_category(values["catalog"]),
        }
    )
    return _render(request, "search", values)
