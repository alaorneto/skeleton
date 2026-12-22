from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.web.undo import undo_message

from .tenant_page import tenant_page


@tenant_page()
@require_http_methods(["GET", "POST"])
def global_search(request, organization_id):
    """Search page: the groups of ``skeleton.records.search.global_search`` as links (#584, #1245).

    The term comes only by ``POST`` (with CSRF) and the result is the answer to that very request,
    without a redirect: what the person typed never reaches the address bar, the browser history,
    the server log or the ``Referer`` of the click on a result. ``GET`` shows the empty form,
    whatever its query string, so no link can carry a term.
    """
    from skeleton.records.search import MAX_LIMIT, parse_page_request
    from skeleton.records.search import global_search as run_search

    context = {
        "title": gettext("Busca"),
        "organization_id": organization_id,
        "term": "",
        "searched": False,
        "error": "",
        "groups": [],
    }
    if request.method != "POST":
        return render(request, "skeleton/web/search.html", context)
    try:
        term, limit, only = parse_page_request(request.POST)
        found = run_search(user=request.user, term=term, limit=limit, only=only)
    except ValidationError as exc:
        context.update(term=request.POST.get("q", ""), error=exc.messages[0])
        return render(request, "skeleton/web/search.html", context, status=400)
    groups = []
    for group in found:
        # More of a group: the provider's own screen when it gave one; else the same page again by
        # POST with the largest limit; beyond that, only the table's list, opened without the term.
        capped = group.has_more and not group.more_url and limit >= MAX_LIMIT
        groups.append(
            {
                "key": group.key,
                "label": group.label,
                "hits": group.hits,
                "more_url": group.more_url,
                "expand": group.has_more and not group.more_url and limit < MAX_LIMIT,
                "capped": capped,
                "list_url": reverse("web:records", kwargs={"organization_id": organization_id, "table_key": group.key})
                if capped and group.table_key
                else "",
            }
        )
    context.update(
        term=term,
        searched=True,
        groups=groups,
        max_limit=MAX_LIMIT,
        total=sum(len(group["hits"]) for group in groups),
        partial=any(group.has_more for group in found),
    )
    return render(request, "skeleton/web/search.html", context)


@tenant_page()
@require_http_methods(["POST"])
def global_search_palette(request, organization_id):
    """The results of the command palette (Ctrl K, #1257): the groups of the search page, few per group.

    Only ``POST`` with CSRF, like the search page (#1245): the term never reaches an address, a log or a
    ``Referer``. The answer is a fragment (the list of options) that ``site.js`` puts in the dialog.
    """
    from skeleton.records.search import global_search as run_search
    from skeleton.records.search import parse_page_request

    context = {"organization_id": organization_id, "groups": [], "error": ""}
    try:
        term, _limit, _only = parse_page_request(request.POST)
        context["term"] = term
        context["groups"] = run_search(user=request.user, term=term, limit=PALETTE_LIMIT)
    except ValidationError as exc:
        context["error"] = exc.messages[0]
    return render(request, "skeleton/web/components/palette-results.html", context)


# Results per group in the palette: enough to choose, few enough for the arrow keys (#1257).
PALETTE_LIMIT = 5


def _recent_next_url(request, organization_id):
    from skeleton.common.links import is_local_path

    candidate = request.POST.get("next", "")
    if is_local_path(candidate):
        return candidate
    return reverse("web:search", kwargs={"organization_id": organization_id})


def _palette_recent_response(request, organization_id, *, items, undo_notice=None):
    from django.utils.cache import patch_cache_control

    response = render(
        request,
        "skeleton/web/components/palette-recent.html",
        {
            "organization_id": organization_id,
            "recent_items": items,
            "undo_notice": undo_notice,
        },
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


@tenant_page()
@require_http_methods(["POST"])
def global_search_palette_recent(request, organization_id):
    """Recent accesses for the Ctrl K palette opened without a term (#1384): POST with CSRF only."""
    from skeleton.records.search import list_recent

    items = list_recent(request.user)
    return _palette_recent_response(request, organization_id, items=items)


@tenant_page()
@require_http_methods(["GET"])
def global_search_recent(request, organization_id):
    """Recent accesses for the search page's deferred region and no-JS fallback (#1384)."""
    from skeleton.records.search import list_recent
    from skeleton.web.fragments import is_fragment_request, render_fragment

    items = list_recent(request.user)
    search_url = reverse("web:search", kwargs={"organization_id": organization_id})
    next_url = search_url if is_fragment_request(request) else request.path
    return render_fragment(
        request,
        "skeleton/web/components/recent-list.html",
        {
            "organization_id": organization_id,
            "recent_items": items,
            "next_url": next_url,
        },
        title=gettext("Acessos recentes"),
        back_url=search_url,
    )


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_remove(request, organization_id):
    """Mark one recent access of the current user as cleared (#1384); never deletes rows by HTTP."""
    from uuid import UUID as _UUID

    from skeleton.records.search import list_recent
    from skeleton.system.recent_access import remove_recent

    concept = request.POST.get("concept", "")
    raw_ref = request.POST.get("ref", "")
    try:
        ref = _UUID(raw_ref)
        removed = remove_recent(request.user, concept=concept, ref=ref)
    except (ValueError, TypeError, ValidationError):
        return HttpResponse(status=400)
    undo_url = reverse("web:search-recent-undo", kwargs={"organization_id": organization_id})
    fields = {"scope": "item", "concept": concept, "ref": str(ref)}
    if request.headers.get("X-Requested-With") == "fetch":
        notice = {"message": gettext("Removido dos recentes."), "url": undo_url, "fields": fields} if removed else None
        return _palette_recent_response(request, organization_id, items=list_recent(request.user), undo_notice=notice)
    next_url = _recent_next_url(request, organization_id)
    if removed:
        undo_message(request, gettext("Removido dos recentes."), undo_url, fields={**fields, "next": next_url})
    return redirect(next_url)


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_clear(request, organization_id):
    """Mark every live recent access of the current user in this organization as cleared (#1384)."""
    from skeleton.system.recent_access import clear_recent

    batch = clear_recent(request.user)
    undo_url = reverse("web:search-recent-undo", kwargs={"organization_id": organization_id})
    if request.headers.get("X-Requested-With") == "fetch":
        notice = (
            {
                "message": gettext("Recentes limpos."),
                "url": undo_url,
                "fields": {"scope": "all", "batch": batch.isoformat()},
            }
            if batch is not None
            else None
        )
        return _palette_recent_response(request, organization_id, items=(), undo_notice=notice)
    next_url = _recent_next_url(request, organization_id)
    if batch is not None:
        undo_message(
            request,
            gettext("Recentes limpos."),
            undo_url,
            fields={"scope": "all", "batch": batch.isoformat(), "next": next_url},
        )
    return redirect(next_url)


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_undo(request, organization_id):
    """Restore ``cleared_at = None`` on one item or one clear batch of the current user (#1384)."""
    from datetime import datetime
    from uuid import UUID as _UUID

    from skeleton.records.search import list_recent
    from skeleton.system.recent_access import undo_recent

    scope = request.POST.get("scope", "")
    try:
        if scope == "item":
            concept = request.POST.get("concept", "")
            ref = _UUID(request.POST.get("ref", ""))
            undo_recent(request.user, scope="item", concept=concept, ref=ref)
        elif scope == "all":
            raw_batch = request.POST.get("batch", "")
            batch = datetime.fromisoformat(raw_batch)
            undo_recent(request.user, scope="all", batch=batch)
        else:
            return HttpResponse(status=400)
    except (ValueError, TypeError, ValidationError):
        return HttpResponse(status=400)
    if request.headers.get("X-Requested-With") == "fetch":
        return _palette_recent_response(request, organization_id, items=list_recent(request.user))
    return redirect(_recent_next_url(request, organization_id))
