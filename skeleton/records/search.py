"""Global search (#581, #1245): one term over the marked tables and the registered providers.

Tables: for each table marked with ``TableSpec.global_search`` that the actor reads
(``readable_specs``: TablePermission, token scopes and the app enabled) it runs the table's own
full-text search (``apply_search``, #180) on top of ``authorized_queryset`` and keeps the best
``limit`` rows: one query per table, each on the GIN index the table's migration installed. No
table of its own and no copy of business data. Ranks are comparable inside one table only, so
results come grouped by table.

Providers (#1245, ``skeleton.system.search_providers``): for each provider of an effective app
whose gate the actor passes, the app's own ``search`` runs in the request's tenant context with
the actor, inside a savepoint, never in ``system_context``. What it returns is data of an app and
is checked before any surface sees it: a hit whose address is not a path on the same origin, or
whose query string repeats the term, is discarded and logged; the list is cut at ``limit``; a
refusal of the app's own authorization leaves the group out, and so does any other error, logged
by its class and code position only, never with the term. The search never fails because of an app.

Groups come in the declared ``order``, tables and providers together, then by label and key. An
external person is refused before any table or provider (``refuse_external``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.utils.translation import gettext

from skeleton.common.exceptions import ServiceRefusal
from skeleton.common.links import is_local_path
from skeleton.service_api.errors import NotFound

DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_GROUP_KEY = 100
TEXT_LIMIT = 200  # Characters of a provider's title or detail that reach a surface.
# Refusals of the app's own authorization: the provider's group simply is not there.
REFUSALS = (PermissionDenied, ServiceRefusal, NotFound, Http404)
FAILED_EVENT = "search.provider_failed"
DISCARDED_EVENT = "search.provider_discarded"
_SOURCE = "records:search"
_PAGE_PARAMETERS = frozenset({"q", "limit", "group", "csrfmiddlewaretoken"})


@dataclass(frozen=True, slots=True)
class Hit:
    """One result: a record of a table (``sysid``) or what a provider found (``sysid`` is ``None``).

    ``url`` is the path of its page on the same origin: the record's page for a table, the app's
    own screen for a provider. ``detail`` is the provider's second line.
    """

    sysid: UUID | None
    label: str
    url: str = ""
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Group:
    """The best hits of one table or of one provider.

    ``key`` names the group: the ``table_key`` or the provider's name. ``table_key`` is empty in a
    provider's group; ``more_url`` is the provider's screen where the search goes on, only with
    ``has_more``.
    """

    key: str
    label: str
    hits: tuple[Hit, ...]
    has_more: bool
    table_key: str = ""
    more_url: str = ""


def global_search_declared(
    *, capabilities: frozenset[str] | None = None, table_permissions: frozenset[tuple[str, str]] | None = None
) -> bool:
    """Whether the search has anything to offer: a marked table or a registered provider; no database access.

    With the person's ``capabilities`` and ``table_permissions`` (what the shell of a page already
    read), a provider whose gate the person does not pass does not count.
    """
    from skeleton.system.registry import all_specs
    from skeleton.system.search_providers import search_providers_declared

    if any(getattr(spec, "global_search", None) is not None for spec in all_specs()):
        return True
    return search_providers_declared(capabilities=capabilities, table_permissions=table_permissions)


def _label(spec: Any) -> str:
    return str(spec.label or spec.model._meta.verbose_name_plural)


def searchable_specs(user: Any) -> list[Any]:
    """Marked tables the actor reads, in the declared order, then by label and key."""
    from skeleton.records.services import readable_specs

    specs = [spec for spec in readable_specs(user) if spec.global_search is not None and spec.search_fields]
    return sorted(
        specs, key=lambda spec: (spec.global_search.order, _label(spec).casefold(), spec.model._meta.label_lower)
    )


def _limit(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= MAX_LIMIT:
        raise ValidationError({"limit": gettext("Use um inteiro de 1 a 20.")})
    return value


def _only(value: Any) -> str | None:
    """The key of the single group to search, or ``None`` for every group."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > MAX_GROUP_KEY:
        raise ValidationError({"group": gettext("Grupo inválido.")})
    return value


def _parse(params: Any, allowed: frozenset[str]) -> tuple[str, int]:
    from skeleton.system.search import clean_term

    if set(params) - allowed:
        raise ValidationError(gettext("Parâmetros inválidos."))
    if hasattr(params, "getlist") and any(len(params.getlist(key)) != 1 for key in params):
        raise ValidationError(gettext("Parâmetros repetidos."))
    term = clean_term(params.get("q"))
    raw = params.get("limit")
    if raw is None:
        return term, DEFAULT_LIMIT
    try:
        return term, _limit(int(raw))
    except (TypeError, ValueError):
        raise ValidationError({"limit": gettext("Use um inteiro de 1 a 20.")}) from None


def parse_request(params: Any) -> tuple[str, int]:
    """The constrained request of the REST search: only ``q`` and ``limit``, each once."""
    return _parse(params, frozenset({"q", "limit"}))


def parse_page_request(params: Any) -> tuple[str, int, str | None]:
    """The request the HTML page posts (#1245): ``q``, ``limit`` and ``group``, each once.

    ``group`` is the key of one group, sent by "Ver mais resultados" to search only that group.
    """
    term, limit = _parse(params, _PAGE_PARAMETERS)
    return term, limit, _only(params.get("group"))


def global_search(*, user: Any, term: Any, limit: int = DEFAULT_LIMIT, only: str | None = None) -> tuple[Group, ...]:
    """Best ``limit`` results of each marked table and each provider; groups without a match are left out.

    ``only`` restricts the search to the group of that key (a ``table_key`` or a provider's name);
    a key the actor has no group for gives nothing.
    """
    from skeleton.records.services import refuse_external
    from skeleton.system.search import clean_term

    refuse_external()  # Before any table or provider: the portal never searches here (#531).
    term = clean_term(term)
    limit = _limit(limit)
    only = _only(only)
    found = [*_table_groups(user, term, limit, only), *_provider_groups(user, term, limit, only)]
    found.sort(key=lambda item: item[0])
    return tuple(group for _, group in found)


_Ranked = tuple[tuple[int, str, str], Group]


def _table_groups(user: Any, term: str, limit: int, only: str | None) -> Iterator[_Ranked]:
    from skeleton.records.references import label_field, reference_label
    from skeleton.records.services import record_queryset
    from skeleton.system.search import apply_search
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    for spec in searchable_specs(user):
        key = spec.model._meta.label_lower
        if only is not None and key != only:
            continue
        name = label_field(spec.model)
        queryset = apply_search(record_queryset(spec, user=user), spec, term)
        rows = list(queryset.only("sysid", *([name] if name else []))[: limit + 1])
        if not rows:
            continue
        label = _label(spec)
        hits = tuple(
            Hit(sysid=row.pk, label=reference_label(row, user=user), url=_record_url(organization_id, key, row.pk))
            for row in rows[:limit]
        )
        group = Group(key=key, label=label, hits=hits, has_more=len(rows) > limit, table_key=key)
        yield (spec.global_search.order, label.casefold(), key), group


def _record_url(organization_id: Any, table_key: str, sysid: Any) -> str:
    """The record's page (``web:record``); empty in a project without the web surface."""
    from django.urls import NoReverseMatch, reverse

    try:
        return reverse(
            "web:record", kwargs={"organization_id": organization_id, "table_key": table_key, "sysid": sysid}
        )
    except NoReverseMatch:
        return ""


def _provider_groups(user: Any, term: str, limit: int, only: str | None) -> Iterator[_Ranked]:
    from skeleton.system.search_providers import visible_providers

    for provider in visible_providers(user):
        if only is not None and provider.name != only:
            continue
        group = _run_provider(provider, user=user, term=term, limit=limit)
        if group is not None:
            yield (provider.order, group.label.casefold(), provider.name), group


def _run_provider(provider: Any, *, user: Any, term: str, limit: int) -> Group | None:
    """The provider's group, or ``None`` when it has nothing, refuses or fails."""
    from django.db import transaction

    from skeleton.common.logging import log_internal_error

    try:
        with transaction.atomic():  # A failed query of the app never breaks the request's transaction.
            results = provider.search(actor=user, term=term, limit=limit)
            return provider_group(provider, results, term=term, limit=limit)
    except REFUSALS:
        return None  # The app's own authorization said no: no group, and nothing to log.
    except Exception as error:  # noqa: BLE001 - a provider never takes the search down
        # Class and code position only (log_internal_error): never the message, never the term.
        log_internal_error(FAILED_EVENT, error, source=_SOURCE, reason_code=provider.name)
        return None


def provider_group(provider: Any, results: Any, *, term: str, limit: int) -> Group | None:
    """The group of ``provider`` out of what its ``search`` returned; ``None`` without a valid hit.

    ``TypeError`` for anything but a ``ProviderResults`` of ``ProviderHit``: an error of the app.
    A hit without a title or with an address that is not a local path is discarded; the discards
    are logged by the provider's name and their count, never with the address or the term.
    """
    from skeleton.common.logging import security_event
    from skeleton.system.search_providers import ProviderHit, ProviderResults

    if not isinstance(results, ProviderResults):
        raise TypeError("A search provider must return ProviderResults.")
    hits: list[Hit] = []
    discarded = 0
    has_more = bool(results.has_more)
    for hit in results.hits:
        if not isinstance(hit, ProviderHit):
            raise TypeError("ProviderResults.hits must hold ProviderHit objects.")
        if len(hits) >= limit:
            has_more = True  # The provider returned more than it was asked for: the rest is cut.
            break
        label = _text(hit.label)
        if not label or not _local(hit.url, term):
            discarded += 1
            continue
        hits.append(Hit(sysid=None, label=label, url=hit.url, detail=_text(hit.detail)))
    more_url = results.more_url if has_more else ""
    if more_url and not _local(more_url, term):
        discarded += 1
        more_url = ""
    if discarded:
        security_event(
            DISCARDED_EVENT, level=logging.WARNING, source=_SOURCE, reason_code=provider.name, count=discarded
        )
    if not hits:
        return None
    return Group(key=provider.name, label=str(provider.label), hits=tuple(hits), has_more=has_more, more_url=more_url)


def _text(value: Any) -> str:
    """A title or detail as one line of at most ``TEXT_LIMIT`` characters; ``""`` for anything but text."""
    from django.utils.functional import Promise

    if not isinstance(value, (str, Promise)):
        return ""
    return " ".join(str(value).split())[:TEXT_LIMIT]


def _local(url: Any, term: str) -> bool:
    """A path on the same origin whose query string does not repeat the term."""
    if not is_local_path(url):
        return False
    query = urlsplit(url).query
    if not query:
        return True
    wanted = term.casefold()
    return all(" ".join(value.split()).casefold() != wanted for _, value in parse_qsl(query, keep_blank_values=True))
