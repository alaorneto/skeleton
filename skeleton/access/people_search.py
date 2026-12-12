"""The core's own provider of the global search (#1245): "Pessoas", the members of the organization.

Members are data of the core, so no app can offer them to the search. The group exists only for
whom already reads the member list of the access area: the same authorization of that page, the
capability ``members.view`` (which a request by API token never has). It finds a member by name or
e-mail, shows the e-mail as the detail and opens the membership in the access area. Name and e-mail
are data of the screen: they are never logged.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.utils.translation import gettext, gettext_lazy

from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, register_search_provider
from skeleton.system.slots import CORE_OWNER

from .capabilities import MEMBERS_VIEW, has_capability

MAX_WORDS = 5  # Words of the term that narrow the match; the rest is ignored.
_FIELDS = ("user__profile__display_name", "user__first_name", "user__last_name", "user__email")


def _name(user: Any) -> str:
    try:
        profile = user.profile
    except ObjectDoesNotExist:
        profile = None
    return (getattr(profile, "display_name", "") or "").strip() or user.get_full_name().strip()


def search_people(*, actor: Any, term: str, limit: int) -> ProviderResults:
    """Members whose name or e-mail has every word of ``term``, for whom reads the member list."""
    from django.db.models import Q
    from django.urls import reverse

    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Membership

    if not has_capability(actor, MEMBERS_VIEW):
        raise PermissionDenied("Organization capability required.")  # Default deny: the gate only hides.
    organization_id = current_context().organization_id
    # People only, as in the directory: a service account (#44) is not who one looks up by name.
    rows = Membership.objects.filter(user__account_type="human", user__deleted_at__isnull=True)
    for word in term.split()[:MAX_WORDS]:
        match = Q()
        for field in _FIELDS:
            match |= Q(**{f"{field}__icontains": word})
        rows = rows.filter(match)
    rows = rows.select_related("user", "user__profile").order_by(
        "user__first_name", "user__last_name", "user__email", "sysid"
    )
    found = list(rows[: limit + 1])
    hits = []
    for membership in found[:limit]:
        user = membership.user
        name = _name(user)
        detail = user.email if name else ""
        if not membership.is_active:
            inactive = gettext("vínculo inativo")
            detail = f"{detail} · {inactive}" if detail else inactive
        url = reverse(
            "web:access-edit",
            kwargs={"organization_id": organization_id, "resource": "memberships", "sysid": membership.pk},
        )
        hits.append(ProviderHit(label=name or user.email, url=url, detail=detail))
    has_more = len(found) > limit
    more_url = (
        reverse("web:access-list", kwargs={"organization_id": organization_id, "resource": "memberships"})
        if has_more
        else ""
    )
    return ProviderResults(hits=tuple(hits), has_more=has_more, more_url=more_url)


PEOPLE = SearchProvider(
    name=f"{CORE_OWNER}.people",
    owner_app=CORE_OWNER,
    label=gettext_lazy("Pessoas"),
    search=search_people,
    order=900,  # After the concepts of the apps and the marked tables (100 by default).
    capability=MEMBERS_VIEW,
)


def register() -> None:
    register_search_provider(PEOPLE)
