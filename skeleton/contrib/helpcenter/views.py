"""The pages of the help center (#1284), the same views in an organization and on the platform.

The core mounts these URL modules at ``/o/<org>/help/`` (``help_urls``, namespace ``help``) and
``/platform/help/`` (``platform_help_urls``, namespace ``platform:help``), with its own guard
around each view: login, the tenant context and this app effective there, or the platform guard.
The views only choose what the person sees (:mod:`skeleton.contrib.helpcenter.content`). The search
is a POST with CSRF: the term never goes to a URL nor to a log.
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
    platform = organization_id is None
    catalog = content.visible_catalog(actor=request.user, platform=platform)
    args: tuple[Any, ...]
    if platform:
        urls = {"home": reverse("platform:help:home"), "search": reverse("platform:help:search")}
        namespace, args = "platform:help", ()
    else:
        urls = {
            "home": reverse("help:home", kwargs={"organization_id": organization_id}),
            "search": reverse("help:search", kwargs={"organization_id": organization_id}),
        }
        namespace, args = "help", (organization_id,)
    return {
        "catalog": catalog,
        "platform": platform,
        "organization_id": organization_id,
        "help_urls": urls,
        "help_namespace": namespace,
        "help_args": args,
        "template": "skeleton_helpcenter/platform_page.html"
        if platform
        else "skeleton_helpcenter/organization_page.html",
        "platform_section": "help",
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
            "sources": () if values["platform"] else content.source_groups(actor=request.user),
        }
    )
    return _render(request, "home", values)


@require_safe
def category(request: Any, category_id: str, organization_id: Any = None) -> Any:
    values = _scope(request, organization_id)
    found = values["catalog"].category(category_id)
    if found is None:
        raise Http404
    values.update(
        {
            "category": found,
            "articles": tuple(item for item in values["catalog"].articles if item.category == found.id),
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
    sources = () if values["platform"] or not query.strip() else content.source_groups(actor=request.user, term=query)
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
