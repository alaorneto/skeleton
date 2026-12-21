"""Global search (#581, #1245, #1382): one term over marked tables, providers and context signals.

Tables: for each table marked with ``TableSpec.global_search`` that the actor reads
(``readable_specs``: TablePermission, token scopes and the app enabled) it runs the table's own
full-text search (``apply_search``, #180) on top of ``authorized_queryset`` and keeps the best
``limit`` rows: one query per table, each on the GIN index the table's migration installed. No
table of its own and no copy of business data. Ranks are comparable inside one table only, so
results come grouped by table. Each table hit receives ``ref = row.pk`` and ``concept = table_key``
so context signals can annotate it.

Providers (#1245, ``skeleton.system.search_providers``): for each provider of an effective app
whose gate the actor passes, the app's own ``search`` runs in the request's tenant context with
the actor, inside a savepoint, never in ``system_context``. What it returns is data of an app and
is checked before any surface sees it: a hit whose address is not a path on the same origin, or
whose query string repeats the term, is discarded and logged; the list is cut at ``limit``; a
refusal of the app's own authorization leaves the group out, and so does any other error, logged
by its class and code position only, never with the term. The search never fails because of an app.

Signals (#1382, ``SearchSignal``): after every table and provider has run, each visible signal
whose ``concept`` appears in its declared ``providers`` (or any group when ``providers`` is empty)
runs once in batch with the distinct ``ref`` values, inside a savepoint, in the request's tenant
context, never in ``system_context``. A refusal or error drops only that signal's annotations.
Invalid tones, out-of-range weights (outside 0..100) and empty texts are discarded; badge text is
truncated to 40 characters. Each hit keeps up to two badges and orders inside its group by the
maximum weight among its signals (never the sum), preserving the provider's order on ties.

Groups come in the declared ``order``, tables and providers together, then by label and key. An
external person is refused before any table, provider or signal (``refuse_external``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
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
from skeleton.system.search_providers import BADGE_TEXT_LIMIT, BADGE_TONES, MAX_BADGES, MAX_WEIGHT, HitBadge, Signal

DEFAULT_LIMIT = 5
MAX_LIMIT = 20
MAX_GROUP_KEY = 100
TEXT_LIMIT = 200  # Characters of a provider's title or detail that reach a surface.
# Refusals of the app's own authorization: the provider's group (or signal) simply is not there.
REFUSALS = (PermissionDenied, ServiceRefusal, NotFound, Http404)
FAILED_EVENT = "search.provider_failed"
DISCARDED_EVENT = "search.provider_discarded"
SIGNAL_FAILED_EVENT = "search.signal_failed"
SIGNAL_DISCARDED_EVENT = "search.signal_discarded"
RECENT_FAILED_EVENT = "search.recent_resolve_failed"
RECENT_DISCARDED_EVENT = "search.recent_resolve_discarded"
_SOURCE = "records:search"
_PAGE_PARAMETERS = frozenset({"q", "limit", "group", "csrfmiddlewaretoken"})


@dataclass(frozen=True, slots=True)
class Hit:
    """One result: a record of a table (``sysid``) or what a provider found (``sysid`` is ``None``).

    ``url`` is the path of its page on the same origin: the record's page for a table, the app's
    own screen for a provider. ``detail`` is the provider's second line. ``badges`` holds up to two
    status pills contributed by context signals (#1382).
    """

    sysid: UUID | None
    label: str
    url: str = ""
    detail: str = ""
    badges: tuple[HitBadge, ...] = ()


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


@dataclass(frozen=True, slots=True)
class _CandidateHit:
    sysid: UUID | None
    label: str
    url: str
    detail: str
    ref: UUID | None
    concept: str
    position: int


@dataclass(frozen=True, slots=True)
class _CandidateGroup:
    key: str
    label: str
    candidates: tuple[_CandidateHit, ...]
    has_more: bool
    table_key: str = ""
    more_url: str = ""

    def to_group(self) -> Group:
        return Group(
            key=self.key,
            label=self.label,
            hits=tuple(Hit(sysid=c.sysid, label=c.label, url=c.url, detail=c.detail) for c in self.candidates),
            has_more=self.has_more,
            table_key=self.table_key,
            more_url=self.more_url,
        )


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

    refuse_external()  # Before any table, provider or signal: the portal never searches here (#531).
    term = clean_term(term)
    limit = _limit(limit)
    only = _only(only)
    found = [*_table_groups(user, term, limit, only), *_provider_groups(user, term, limit, only)]
    found.sort(key=lambda item: item[0])
    candidate_groups = [group for _, group in found]
    return _annotate_groups(candidate_groups, user=user)


_Ranked = tuple[tuple[int, str, str], _CandidateGroup]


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
        candidates = tuple(
            _CandidateHit(
                sysid=row.pk,
                label=reference_label(row, user=user),
                url=_record_url(organization_id, key, row.pk),
                detail="",
                ref=row.pk if isinstance(row.pk, UUID) else None,
                concept=key,
                position=index,
            )
            for index, row in enumerate(rows[:limit])
        )
        group = _CandidateGroup(key=key, label=label, candidates=candidates, has_more=len(rows) > limit, table_key=key)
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


def _run_provider(provider: Any, *, user: Any, term: str, limit: int) -> _CandidateGroup | None:
    """The provider's group, or ``None`` when it has nothing, refuses or fails."""
    from django.db import transaction

    from skeleton.common.logging import log_internal_error

    try:
        with transaction.atomic():  # A failed query of the app never breaks the request's transaction.
            results = provider.search(actor=user, term=term, limit=limit)
            return _provider_candidate_group(provider, results, term=term, limit=limit)
    except REFUSALS:
        return None  # The app's own authorization said no: no group, and nothing to log.
    except Exception as error:  # noqa: BLE001 - a provider never takes the search down
        # Class and code position only (log_internal_error): never the message, never the term.
        log_internal_error(FAILED_EVENT, error, source=_SOURCE, reason_code=provider.name)
        return None


def _provider_candidate_group(provider: Any, results: Any, *, term: str, limit: int) -> _CandidateGroup | None:
    """Validated candidate hits of ``provider``; ``None`` without a valid hit."""
    from skeleton.common.logging import security_event
    from skeleton.system.search_providers import ProviderHit, ProviderResults

    if not isinstance(results, ProviderResults):
        raise TypeError("A search provider must return ProviderResults.")
    candidates: list[_CandidateHit] = []
    discarded = 0
    has_more = bool(results.has_more)
    default_concept = getattr(provider, "concept", "") or ""
    for hit in results.hits:
        if not isinstance(hit, ProviderHit):
            raise TypeError("ProviderResults.hits must hold ProviderHit objects.")
        if len(candidates) >= limit:
            has_more = True  # The provider returned more than it was asked for: the rest is cut.
            break
        label = _text(hit.label)
        if not label or not _local(hit.url, term):
            discarded += 1
            continue
        ref = hit.ref if isinstance(hit.ref, UUID) else None
        concept = hit.concept if isinstance(hit.concept, str) and hit.concept else default_concept
        candidates.append(
            _CandidateHit(
                sysid=None,
                label=label,
                url=hit.url,
                detail=_text(hit.detail),
                ref=ref,
                concept=concept,
                position=len(candidates),
            )
        )
    more_url = results.more_url if has_more else ""
    if more_url and not _local(more_url, term):
        discarded += 1
        more_url = ""
    if discarded:
        security_event(
            DISCARDED_EVENT, level=logging.WARNING, source=_SOURCE, reason_code=provider.name, count=discarded
        )
    if not candidates:
        return None
    return _CandidateGroup(
        key=provider.name,
        label=str(provider.label),
        candidates=tuple(candidates),
        has_more=has_more,
        more_url=more_url,
    )


def provider_group(provider: Any, results: Any, *, term: str, limit: int) -> Group | None:
    """The group of ``provider`` out of what its ``search`` returned; ``None`` without a valid hit.

    ``TypeError`` for anything but a ``ProviderResults`` of ``ProviderHit``: an error of the app.
    A hit without a title or with an address that is not a local path is discarded; the discards
    are logged by the provider's name and their count, never with the address or the term.
    """
    group = _provider_candidate_group(provider, results, term=term, limit=limit)
    return None if group is None else group.to_group()


def _annotate_groups(candidate_groups: list[_CandidateGroup], *, user: Any) -> tuple[Group, ...]:
    """Run every visible context signal once in batch over the matching refs and order hits inside each group."""
    from skeleton.system.search_providers import visible_signals

    if not candidate_groups:
        return ()
    has_refs = any(c.ref is not None and c.concept for g in candidate_groups for c in g.candidates)
    signals = visible_signals(user) if has_refs else ()
    if not signals:
        return tuple(group.to_group() for group in candidate_groups)

    annotations: dict[tuple[str, int], list[tuple[int, int, str, HitBadge | None]]] = {}
    resolvable: frozenset[str] | None = None
    refs: tuple[UUID | tuple[str, UUID], ...]
    for signal in signals:
        matching_groups = [g for g in candidate_groups if not signal.providers or g.key in signal.providers]
        if signal.concept == "*":
            if resolvable is None:
                from skeleton.system.search_providers import resolvable_concepts

                resolvable = resolvable_concepts()
            refs = _collect_refs_in_concepts(matching_groups, resolvable)
        else:
            refs = _collect_refs(matching_groups, signal.concept)
        if not refs:
            continue
        annotated = _run_signal(signal, user=user, refs=refs)
        if not annotated:
            continue
        for group in matching_groups:
            for candidate in group.candidates:
                if candidate.ref is None:
                    continue
                if signal.concept == "*":
                    if resolvable is None or candidate.concept not in resolvable:
                        continue
                elif candidate.concept != signal.concept:
                    continue
                key = (candidate.concept, candidate.ref) if signal.concept == "*" else candidate.ref
                result = annotated.get(key)
                if result is None:
                    continue
                annotations.setdefault((group.key, candidate.position), []).append(
                    (result.weight, signal.order, signal.name, result.badge)
                )

    return tuple(merge_group_signals(group, annotations) for group in candidate_groups)


def _collect_refs(groups: list[_CandidateGroup], concept: str) -> tuple[UUID, ...]:
    seen: set[UUID] = set()
    ordered: list[UUID] = []
    for group in groups:
        for candidate in group.candidates:
            if candidate.concept == concept and candidate.ref is not None and candidate.ref not in seen:
                seen.add(candidate.ref)
                ordered.append(candidate.ref)
    return tuple(ordered)


def _collect_refs_in_concepts(groups: list[_CandidateGroup], concepts: frozenset[str]) -> tuple[tuple[str, UUID], ...]:
    # Only the core wildcard spans concepts. App signals still receive UUIDs.
    return tuple(
        dict.fromkeys(
            (hit.concept, hit.ref)
            for group in groups
            for hit in group.candidates
            if hit.concept in concepts and hit.ref is not None
        )
    )


@dataclass(frozen=True, slots=True)
class RecentItem:
    """One resolved recent access ready for the palette or search page (#1384)."""

    concept: str
    concept_label: str
    ref: UUID
    label: str
    url: str
    detail: str = ""
    badges: tuple[HitBadge, ...] = ()
    accessed_at: Any = None


def list_recent(user: Any, *, limit: int = 10) -> tuple[RecentItem, ...]:
    """Resolve up to ``limit`` (max 10) recent accesses of ``user`` in the current organization (#1384).

    Reads only ``user``'s own non-cleared rows from ``skeleton.system.recent_access``, resolves each
    concept in one batch call under the request's tenant context (inside a savepoint, never
    ``system_context``), drops unreadable or disabled items silently, and attaches context signal
    badges (#1382, excluding ``skeleton.recent``).
    """
    from skeleton.system.recent_access import STORED_LIMIT, VISIBLE_LIMIT, recent_rows

    cap = max(1, min(int(limit), VISIBLE_LIMIT))
    rows = recent_rows(user, limit=STORED_LIMIT)
    if not rows:
        return ()

    by_concept: dict[str, list[UUID]] = {}
    for concept, ref, _accessed_at in rows:
        refs = by_concept.setdefault(concept, [])
        if ref not in refs:
            refs.append(ref)

    resolved: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    table_specs = {spec.model._meta.label_lower: spec for spec in searchable_specs(user)}
    providers_by_concept = _resolvable_providers(user)

    for concept, refs in by_concept.items():
        if concept in table_specs:
            resolved.update(_resolve_recent_table(table_specs[concept], user=user, refs=tuple(refs)))
        elif concept in providers_by_concept:
            resolved.update(
                _resolve_recent_provider(providers_by_concept[concept], user=user, concept=concept, refs=tuple(refs))
            )

    items: list[tuple[str, RecentItem]] = []
    for concept, ref, accessed_at in rows:
        hit = resolved.get((concept, ref))
        if hit is None:
            continue
        group_key, concept_label, label, url, detail = hit
        items.append(
            (
                group_key,
                RecentItem(
                    concept=concept,
                    concept_label=concept_label,
                    ref=ref,
                    label=label,
                    url=url,
                    detail=detail,
                    accessed_at=accessed_at,
                ),
            )
        )
        if len(items) >= cap:
            break

    if not items:
        return ()
    return annotate_recent_items(items, user=user)


def _resolvable_providers(user: Any) -> dict[str, Any]:
    from skeleton.system.search_providers import visible_providers

    mapping: dict[str, Any] = {}
    for provider in visible_providers(user):
        if provider.concept and provider.resolve is not None and provider.concept not in mapping:
            mapping[provider.concept] = provider
    return mapping


def _resolve_recent_table(
    spec: Any, *, user: Any, refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    from skeleton.records.references import label_field, reference_label
    from skeleton.records.services import record_queryset
    from skeleton.tenancy.context import current_context

    organization_id = current_context().organization_id
    key = spec.model._meta.label_lower
    concept_label = _label(spec)
    name = label_field(spec.model)
    queryset = record_queryset(spec, user=user).filter(pk__in=refs).only("sysid", *([name] if name else []))
    out: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    for row in queryset:
        url = _record_url(organization_id, key, row.pk)
        label = _text(reference_label(row, user=user))
        if label and is_local_path(url):
            out[(key, row.pk)] = (key, concept_label, label, url, "")
    return out


def _resolve_recent_provider(
    provider: Any, *, user: Any, concept: str, refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    from django.db import transaction

    from skeleton.common.logging import log_internal_error

    try:
        with transaction.atomic():
            raw = provider.resolve(actor=user, refs=refs)
            return sanitize_resolved_hits(provider, concept, raw, refs)
    except REFUSALS:
        return {}
    except Exception as error:  # noqa: BLE001 - a broken resolver drops only its own items
        log_internal_error(RECENT_FAILED_EVENT, error, source=_SOURCE, reason_code=provider.name)
        return {}


def sanitize_resolved_hits(
    provider: Any, concept: str, raw: Any, allowed_refs: tuple[UUID, ...]
) -> dict[tuple[str, UUID], tuple[str, str, str, str, str]]:
    """Validate and sanitize what ``provider.resolve`` returned: only ``allowed_refs`` and local URLs."""
    from skeleton.common.logging import security_event
    from skeleton.system.search_providers import ProviderHit

    if not isinstance(raw, Mapping):
        raise TypeError("A search provider resolve must return Mapping[UUID, ProviderHit].")
    allowed = set(allowed_refs)
    concept_label = _text(provider.label)
    out: dict[tuple[str, UUID], tuple[str, str, str, str, str]] = {}
    discarded = 0
    for ref, hit in raw.items():
        if ref not in allowed:
            continue
        if not isinstance(hit, ProviderHit):
            discarded += 1
            continue
        label = _text(hit.label)
        if not label or not is_local_path(hit.url):
            discarded += 1
            continue
        out[(concept, ref)] = (provider.name, concept_label, label, hit.url, _text(hit.detail))
    if discarded:
        security_event(
            RECENT_DISCARDED_EVENT, level=logging.WARNING, source=_SOURCE, reason_code=provider.name, count=discarded
        )
    return out


def annotate_recent_items(items: list[tuple[str, Any]], *, user: Any) -> tuple[Any, ...]:
    """Attach context signal badges (#1382) to resolved recent items without changing recency order.

    Skips ``skeleton.recent`` itself so the recent list does not stamp "Aberto por você hoje" on
    every item while still showing app context signals (e.g. "Aguardando").
    """
    from dataclasses import replace

    from skeleton.system.recent_access import SIGNAL_NAME as RECENT_SIGNAL_NAME
    from skeleton.system.search_providers import visible_signals

    signals = tuple(signal for signal in visible_signals(user) if signal.name != RECENT_SIGNAL_NAME)
    if not signals:
        return tuple(item for _, item in items)

    annotations: dict[int, list[tuple[int, int, str, HitBadge | None]]] = {}
    for signal in signals:
        seen: set[UUID] = set()
        refs: list[UUID] = []
        matching_indices: list[int] = []
        for idx, (group_key, item) in enumerate(items):
            if signal.providers and group_key not in signal.providers:
                continue
            if signal.concept != "*" and item.concept != signal.concept:
                continue
            matching_indices.append(idx)
            if item.ref not in seen:
                seen.add(item.ref)
                refs.append(item.ref)
        if not refs:
            continue
        annotated = _run_signal(signal, user=user, refs=tuple(refs))
        if not annotated:
            continue
        for idx in matching_indices:
            result = annotated.get(items[idx][1].ref)
            if result is not None:
                annotations.setdefault(idx, []).append((result.weight, signal.order, signal.name, result.badge))

    out = []
    for idx, (_group_key, item) in enumerate(items):
        entries = annotations.get(idx)
        if entries:
            ordered_badges = sorted(entries, key=lambda entry: (-entry[0], entry[1], entry[2]))
            badges = tuple(entry[3] for entry in ordered_badges if entry[3] is not None)[:MAX_BADGES]
            out.append(replace(item, badges=badges))
        else:
            out.append(item)
    return tuple(out)


def _run_signal[K](signal: Any, *, user: Any, refs: tuple[K, ...]) -> dict[K, Signal]:
    """Run one signal's ``annotate`` in a savepoint; refusals and errors drop only this signal."""
    from django.db import transaction

    from skeleton.common.logging import log_internal_error

    try:
        with transaction.atomic():
            raw = signal.annotate(actor=user, refs=refs)
            return sanitize_signal_results(signal.name, raw, refs)
    except REFUSALS:
        return {}
    except Exception as error:  # noqa: BLE001 - a signal never takes the search down
        # Class and code position only: never the message, never the term, never the badge text.
        log_internal_error(SIGNAL_FAILED_EVENT, error, source=_SOURCE, reason_code=signal.name)
        return {}


def sanitize_signal_results[K](signal_name: str, raw: Any, allowed_refs: tuple[K, ...]) -> dict[K, Signal]:
    """Validate and sanitize a signal's mapping: only ``allowed_refs``, weight 0..100, known tone, <= 40 chars."""
    from skeleton.common.logging import security_event

    if not isinstance(raw, Mapping):
        raise TypeError("A search signal must return a Mapping[UUID, Signal].")
    allowed = set(allowed_refs)
    clean: dict[K, Signal] = {}
    discarded = 0
    for ref, entry in raw.items():
        if ref not in allowed:
            continue
        sanitized = sanitize_signal(entry)
        if sanitized is None:
            discarded += 1
            continue
        clean[ref] = sanitized
    if discarded:
        security_event(
            SIGNAL_DISCARDED_EVENT, level=logging.WARNING, source=_SOURCE, reason_code=signal_name, count=discarded
        )
    return clean


def sanitize_signal(entry: Any) -> Signal | None:
    """Return a clean ``Signal`` or ``None`` if weight or badge is invalid."""
    if not isinstance(entry, Signal):
        return None
    if type(entry.weight) is not int or not 0 <= entry.weight <= MAX_WEIGHT:
        return None
    if entry.badge is None:
        return Signal(badge=None, weight=entry.weight)
    if not isinstance(entry.badge, HitBadge):
        return None
    tone = entry.badge.tone
    if not isinstance(tone, str) or tone not in BADGE_TONES:
        return None
    text = _badge_text(entry.badge.text)
    if not text:
        return None
    return Signal(badge=HitBadge(text=text, tone=tone), weight=entry.weight)


def merge_group_signals(
    group: _CandidateGroup,
    annotations: Mapping[tuple[str, int], list[tuple[int, int, str, HitBadge | None]]],
) -> Group:
    """Apply collected annotations to a group: max weight, up to 2 badges, stable sort inside the group."""
    scored: list[tuple[int, int, Hit]] = []
    for candidate in group.candidates:
        entries = annotations.get((group.key, candidate.position), [])
        weight = max((entry[0] for entry in entries), default=0)
        ordered_badges = sorted(entries, key=lambda item: (-item[0], item[1], item[2]))
        badges = tuple(item[3] for item in ordered_badges if item[3] is not None)[:MAX_BADGES]
        hit = Hit(
            sysid=candidate.sysid,
            label=candidate.label,
            url=candidate.url,
            detail=candidate.detail,
            badges=badges,
        )
        scored.append((-weight, candidate.position, hit))
    scored.sort(key=lambda item: (item[0], item[1]))
    return Group(
        key=group.key,
        label=group.label,
        hits=tuple(item[2] for item in scored),
        has_more=group.has_more,
        table_key=group.table_key,
        more_url=group.more_url,
    )


def _badge_text(value: Any) -> str:
    """One line of at most ``BADGE_TEXT_LIMIT`` characters; ``""`` for anything but text."""
    from django.utils.functional import Promise

    if not isinstance(value, (str, Promise)):
        return ""
    return " ".join(str(value).split())[:BADGE_TEXT_LIMIT]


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
