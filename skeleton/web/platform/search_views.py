"""Search of the platform administration (#1276): the header box and the Ctrl K palette on /platform/.

Like the organization's search (#1245), the term comes only by ``POST`` with CSRF and the answer is the
response to that request: it never reaches an address, the history, a server log or a ``Referer``.
``GET`` shows the empty form, whatever its query string. Each group follows the guard of the screen it
points to: organizations, people and the "new" actions only for the platform administrator (the
screens they open are administrator-only), and "Ir para" only the tabs the person can open
(``areas.py``). Nothing here reads data inside an organization; links grant nothing, every screen
checks its guard again.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from django.db.models import Q
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from .areas import ADMIN, GROUPS, NOTICES, OVERVIEW, _allowed
from .guards import platform_page
from .helpers import _model

MIN_TERM = 2
MAX_TERM = 200
PAGE_LIMIT = 20
PALETTE_LIMIT = 5

# Shortcuts to the "new" screens, with the guard of each screen (all administrator-only today).
ACTIONS = (
    (_("Nova organização"), "organization-create", ADMIN),
    (_("Nova identidade"), "user-create", ADMIN),
    (_("Novo comunicado"), "announcement-create", ADMIN),
)


class TermError(ValueError):
    pass


def _fold(text: Any) -> str:
    """Lower case without accents, so "configuracao" finds "Configuração"."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return "".join(char for char in normalized if not unicodedata.combining(char)).casefold()


def clean_term(data: Any) -> str:
    term = " ".join(str(data.get("q", "")).split())
    if not MIN_TERM <= len(term) <= MAX_TERM:
        raise TermError(term)
    return term


def search(*, user: Any, term: str, limit: int) -> list[dict[str, Any]]:
    """The groups of hits for ``term``: ``{"key", "label", "hits": [{"label", "detail", "url"}]}``."""
    from skeleton.accounts.platform import is_platform_admin, platform_capabilities

    admin = is_platform_admin(user)
    capabilities = platform_capabilities(user)
    groups: list[dict[str, Any]] = []
    if admin:
        Organization = _model("sk_tenancy.Organization")
        organizations = Organization.objects.filter(Q(name__icontains=term) | Q(slug__icontains=term)).order_by("name")[
            :limit
        ]
        hits = [
            {
                "label": organization.name,
                "detail": f"{organization.slug} · {gettext('ativa') if organization.is_active else gettext('inativa')}",
                "url": reverse("platform:organization", args=[organization.pk]),
            }
            for organization in organizations
        ]
        if hits:
            groups.append({"key": "organizations", "label": gettext("Organizações"), "hits": hits})
        User = _model("sk_accounts.User")
        people = (
            User.objects.filter(account_type="human")
            .filter(Q(email__icontains=term) | Q(first_name__icontains=term) | Q(last_name__icontains=term))
            .order_by("email")[:limit]
        )
        hits = [
            {
                "label": person.get_full_name() or person.email,
                "detail": person.email if person.get_full_name() else "",
                "url": reverse("platform:user", args=[person.pk]),
            }
            for person in people
        ]
        if hits:
            groups.append({"key": "people", "label": gettext("Pessoas"), "hits": hits})
    folded = _fold(term)
    hits = [
        {"label": str(label), "detail": "", "url": reverse(f"platform:{url_name}")}
        for label, url_name, guard in ACTIONS
        if (admin if guard == ADMIN else guard in capabilities) and folded in _fold(label)
    ]
    if hits:
        groups.append({"key": "actions", "label": gettext("Ações"), "hits": hits[:limit]})
    hits = []
    for area in (OVERVIEW, NOTICES, *(area for group in GROUPS for area in group.areas)):
        for tab in area.tabs:
            if not _allowed(tab, admin=admin, capabilities=capabilities):
                continue
            label = str(area.label) if str(tab.label) == str(area.label) else f"{area.label} › {tab.label}"
            if folded in _fold(label):
                hits.append({"label": label, "detail": "", "url": reverse(f"platform:{tab.url_name}")})
    if hits:
        groups.append({"key": "go", "label": gettext("Ir para"), "hits": hits[:limit]})
    return groups


@platform_page(any_role=True)
@require_http_methods(["GET", "POST"])
def platform_search(request):
    context = {"platform_section": "search", "term": "", "searched": False, "error": "", "groups": []}
    if request.method != "POST":
        return render(request, "skeleton/web/platform/search-results.html", context)
    try:
        term = clean_term(request.POST)
    except TermError:
        context.update(term=request.POST.get("q", "")[:MAX_TERM], error=gettext("Use de 2 a 200 caracteres."))
        return render(request, "skeleton/web/platform/search-results.html", context, status=400)
    context.update(term=term, searched=True, groups=search(user=request.user, term=term, limit=PAGE_LIMIT))
    return render(request, "skeleton/web/platform/search-results.html", context)


@platform_page(any_role=True)
@require_http_methods(["POST"])
def platform_search_palette(request):
    context: dict[str, Any] = {"groups": [], "error": ""}
    try:
        context["groups"] = search(user=request.user, term=clean_term(request.POST), limit=PALETTE_LIMIT)
    except TermError:
        context["error"] = gettext("Use de 2 a 200 caracteres.")
    return render(request, "skeleton/web/components/palette-results.html", context)
