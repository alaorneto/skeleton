"""Search providers (#1245) and context signals (#1382): concepts and annotations of the global search.

An app registers a ``SearchProvider`` in ``AppConfig.ready()``, one for each concept a person looks
up by name or code ("Pacientes", "Contas"). Its ``search(*, actor, term, limit)`` searches through
the app's own service API, with the app's authorization, and returns a ``ProviderResults``: for
each hit the title, a detail line, the address of the app's own screen and, optionally, the object's
``ref`` (its ``sysid``) and ``concept`` (``"<owner_app>.<slug>"``). The global search
(``skeleton.records.search``) shows the provider's group next to the groups of the tables marked
with ``TableSpec.global_search``, on its three surfaces.

Another app — or an add-on — annotates hits of a concept without inverting dependencies by
registering a ``SearchSignal`` (#1382) in ``AppConfig.ready()``. Its ``annotate(*, actor, refs)``
receives in one call the ``ref`` values of that concept found in the declared ``providers`` (or any
group emitting that concept when ``providers`` is empty) and returns a mapping of ``ref`` to
``Signal(badge, weight)``, where ``badge`` is a ``HitBadge(text, tone)`` (one of the five fixed
state tones, up to 40 characters) and ``weight`` is 0 to 100.

The core calls a provider or signal only for whom may see it (``visible_providers`` /
``visible_signals``: the owner app is effective in the organization and the person passes the
optional gate; never an external person). The gate only hides: it never grants access, and both
``search`` and ``annotate`` run in the request's tenant context with the actor, never in
``system_context``. A registration that does not fit is left out of the search and reported by
checks ``skeleton.E070`` (providers) and ``skeleton.E075`` (signals), which also validate the
registered ones.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from .slots import CORE_OWNER

__all__ = [
    "BADGE_TEXT_LIMIT",
    "BADGE_TONES",
    "HitBadge",
    "MAX_BADGES",
    "MAX_ORDER",
    "MAX_WEIGHT",
    "ProviderHit",
    "ProviderResults",
    "SearchProvider",
    "SearchSignal",
    "Signal",
    "declared_concepts",
    "get_search_provider",
    "get_search_signal",
    "register_search_provider",
    "register_search_signal",
    "resolvable_concepts",
    "search_provider_problems",
    "search_providers",
    "search_providers_declared",
    "search_signal_problems",
    "search_signals",
    "visible_providers",
    "visible_signals",
]

MAX_ORDER = 9999
BADGE_TONES = frozenset({"success", "brand", "warning", "danger", "neutral"})
BADGE_TEXT_LIMIT = 40
MAX_BADGES = 2
MAX_WEIGHT = 100
_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")


@dataclass(frozen=True, slots=True)
class HitBadge:
    """One status pill on a search hit (#1382): text (1 to 40 characters) and one fixed state tone."""

    text: str
    tone: str


@dataclass(frozen=True, slots=True)
class Signal:
    """Annotation returned by a ``SearchSignal`` (#1382): an optional status pill and a priority weight (0..100)."""

    badge: HitBadge | None = None
    weight: int = 0


@dataclass(frozen=True)
class ProviderHit:
    """One result of a provider: what the person reads and the screen of the app it opens.

    ``label`` is the title; ``detail`` the second line (a code, a state). ``url`` is a path on the
    same origin (``"/o/<org>/…"``, from ``reverse``): a hit with any other address is discarded.
    ``ref`` (optional ``UUID``, the object's ``sysid``) and ``concept`` (optional
    ``"<owner_app>.<slug>"``, defaulting to ``SearchProvider.concept``) allow context signals
    (#1382) to annotate and prioritize the hit.
    """

    label: str
    url: str
    detail: str = ""
    ref: UUID | None = None
    concept: str = ""


@dataclass(frozen=True)
class ProviderResults:
    """What ``search`` returns: the best hits, whether there are more and where the search goes on.

    ``more_url`` is the screen of the app where the search continues, a path on the same origin;
    the core never adds the term to it, and neither should the app.
    """

    hits: tuple[ProviderHit, ...]
    has_more: bool = False
    more_url: str = ""


@dataclass(frozen=True)
class SearchProvider:
    """One group of the global search; ``name`` is ``"<owner_app>.<slug>"``.

    ``label`` is the title of the group. ``search(*, actor, term, limit)`` gets the term already
    cleaned (2 to 200 characters) and the validated limit (1 to 20), authorizes through the app's
    service API (default deny) and returns a ``ProviderResults``; whatever it returns beyond
    ``limit`` is cut. ``order`` places the group among the others, tables included (0 to 9999).
    ``concept`` optionally declares the ``"<app>.<slug>"`` concept of the provider's hits so
    signals (#1382) can target it. The optional gate, like a dashboard widget's: ``(table_key,
    action)`` among the person's table permissions, or ``capability`` among their capabilities.
    It only hides, never grants.
    """

    name: str
    owner_app: str
    label: Any
    search: Callable[..., ProviderResults]
    order: int = 100
    table_key: str = ""
    action: str = "read"
    capability: str = ""
    concept: str = ""
    resolve: Callable[..., Mapping[UUID, ProviderHit]] | None = None


@dataclass(frozen=True)
class SearchSignal:
    """Context signal over search hits of ``concept`` (#1382); ``name`` is ``"<owner_app>.<slug>"``.

    ``providers`` restricts which groups (provider names or marked ``table_key``s) feed this signal;
    when empty, every group emitting hits of ``concept`` is annotated. ``annotate(*, actor, refs)``
    receives the distinct ``UUID`` refs in one batch, authorizes through the owner app's service API
    (default deny), and returns ``Mapping[UUID, Signal]``. ``order`` breaks ties among signals of
    equal weight (0 to 9999). The optional gate only hides, never grants.
    """

    name: str
    owner_app: str
    concept: str
    providers: tuple[str, ...] = ()
    annotate: Callable[..., Mapping[UUID, Signal]] | None = None
    order: int = 100
    table_key: str = ""
    action: str = "read"
    capability: str = ""


_registry: dict[str, SearchProvider] = {}
_rejected: list[str] = []
_signal_registry: dict[str, SearchSignal] = {}
_rejected_signals: list[str] = []


def _takes_the_contract(search: Any) -> bool:
    """Whether ``search`` can be called as ``search(actor=..., term=..., limit=...)``."""
    try:
        inspect.signature(search).bind(actor=None, term="", limit=1)
    except TypeError:
        return False
    except ValueError:  # No signature to read (a builtin): the call itself will tell.
        return True
    return True


def _takes_signal_contract(annotate: Any) -> bool:
    """Whether ``annotate`` can be called as ``annotate(actor=..., refs=...)``."""
    try:
        inspect.signature(annotate).bind(actor=None, refs=())
    except TypeError:
        return False
    except ValueError:
        return True
    return True


def _shape_problems(provider: SearchProvider) -> list[str]:
    """What makes a registration unusable by the search; needs no app registry."""
    problems = []
    name = provider.name
    match = _NAME.fullmatch(name) if isinstance(name, str) else None
    if match is None:
        problems.append("name must be '<owner_app>.<slug>' with slug [a-z0-9_]{1,40}")
    elif match["owner"] != provider.owner_app:
        problems.append(f"name must start with its owner_app {provider.owner_app!r}")
    if not callable(provider.search):
        problems.append("search is not callable")
    elif not _takes_the_contract(provider.search):
        problems.append("search must accept the keyword arguments actor, term and limit")
    order = provider.order
    if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= MAX_ORDER:
        problems.append(f"order must be an integer from 0 to {MAX_ORDER}")
    for field in ("table_key", "action", "capability", "concept"):
        if not isinstance(getattr(provider, field), str):
            problems.append(f"{field} must be text")
    if isinstance(provider.concept, str) and provider.concept and _NAME.fullmatch(provider.concept) is None:
        problems.append("concept must be '<app>.<slug>' with slug [a-z0-9_]{1,40}")
    if provider.resolve is not None:
        if not callable(provider.resolve):
            problems.append("resolve is not callable")
        elif not _takes_signal_contract(provider.resolve):
            problems.append("resolve must accept the keyword arguments actor and refs")
        if not isinstance(provider.concept, str) or not provider.concept:
            problems.append("resolve requires concept to be set")
    return problems


def _signal_shape_problems(signal: SearchSignal) -> list[str]:
    """What makes a signal registration unusable; needs no app registry."""
    problems = []
    name = signal.name
    match = _NAME.fullmatch(name) if isinstance(name, str) else None
    if match is None:
        problems.append("name must be '<owner_app>.<slug>' with slug [a-z0-9_]{1,40}")
    elif match["owner"] != signal.owner_app:
        problems.append(f"name must start with its owner_app {signal.owner_app!r}")
    wildcard_ok = signal.owner_app == CORE_OWNER and signal.concept == "*"
    if not wildcard_ok and (not isinstance(signal.concept, str) or _NAME.fullmatch(signal.concept) is None):
        problems.append("concept must be '<app>.<slug>' with slug [a-z0-9_]{1,40}")
    if not isinstance(signal.providers, tuple) or any(
        not isinstance(item, str) or _NAME.fullmatch(item) is None for item in signal.providers
    ):
        problems.append("providers must be a tuple of '<app>.<slug>' names")
    if not callable(signal.annotate):
        problems.append("annotate is not callable")
    elif not _takes_signal_contract(signal.annotate):
        problems.append("annotate must accept the keyword arguments actor and refs")
    order = signal.order
    if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= MAX_ORDER:
        problems.append(f"order must be an integer from 0 to {MAX_ORDER}")
    for field in ("table_key", "action", "capability"):
        if not isinstance(getattr(signal, field), str):
            problems.append(f"{field} must be text")
    return problems


def _reject(problem: str) -> None:
    if problem not in _rejected:  # A second ready() reports the same problem once.
        _rejected.append(problem)


def _reject_signal(problem: str) -> None:
    if problem not in _rejected_signals:
        _rejected_signals.append(problem)


def register_search_provider(provider: SearchProvider) -> SearchProvider:
    """Register in ``AppConfig.ready()``; never raises, so one app never stops the instance.

    A registration that does not fit (a name outside ``<owner_app>.<slug>``, a ``search`` that is
    not callable, an ``order`` outside 0 to 9999) and a second, different provider under a
    registered name are left out of the search and reported by check ``skeleton.E070``. The same
    object registered again (a second ``ready()``) changes nothing.
    """
    problems = _shape_problems(provider)
    if problems:
        for problem in problems:
            _reject(f"{provider.name!r}: {problem}")
        return provider
    existing = _registry.get(provider.name)
    if existing is not None:
        if existing != provider:
            _reject(f"{provider.name}: another search provider is already registered under this name")
        return existing
    _registry[provider.name] = provider
    return provider


def register_search_signal(signal: SearchSignal) -> SearchSignal:
    """Register a context signal in ``AppConfig.ready()``; never raises.

    A registration that does not fit and a second, different signal under a registered name are
    left out of the search and reported by check ``skeleton.E075``. The same object registered
    again (a second ``ready()``) changes nothing.
    """
    problems = _signal_shape_problems(signal)
    if problems:
        for problem in problems:
            _reject_signal(f"{signal.name!r}: {problem}")
        return signal
    existing = _signal_registry.get(signal.name)
    if existing is not None:
        if existing != signal:
            _reject_signal(f"{signal.name}: another search signal is already registered under this name")
        return existing
    _signal_registry[signal.name] = signal
    return signal


def unregister_search_provider(name: str) -> None:
    """Tests only: remove a registration (restore the registry at the end of the test)."""
    _registry.pop(name, None)


def unregister_search_signal(name: str) -> None:
    """Tests only: remove a signal registration (restore the registry at the end of the test)."""
    _signal_registry.pop(name, None)


def search_providers() -> tuple[SearchProvider, ...]:
    """Every registered provider, by ``order`` then ``name``."""
    return tuple(sorted(_registry.values(), key=lambda provider: (provider.order, provider.name)))


def search_signals() -> tuple[SearchSignal, ...]:
    """Every registered signal, by ``order`` then ``name``."""
    return tuple(sorted(_signal_registry.values(), key=lambda signal: (signal.order, signal.name)))


def get_search_provider(name: str) -> SearchProvider | None:
    return _registry.get(name)


def get_search_signal(name: str) -> SearchSignal | None:
    return _signal_registry.get(name)


def declared_concepts() -> frozenset[str]:
    """Concepts declared by any registered provider or by a table marked with ``TableSpec.global_search``."""
    from .registry import all_specs

    concepts = {provider.concept for provider in _registry.values() if provider.concept}
    concepts.update(
        spec.model._meta.label_lower for spec in all_specs() if getattr(spec, "global_search", None) is not None
    )
    return frozenset(concepts)


def resolvable_concepts() -> frozenset[str]:
    """Concepts that support recent accesses (#1384): providers with ``resolve`` and searchable tables."""
    from .registry import all_specs

    concepts = {
        provider.concept for provider in _registry.values() if provider.concept and provider.resolve is not None
    }
    concepts.update(
        spec.model._meta.label_lower for spec in all_specs() if getattr(spec, "global_search", None) is not None
    )
    return frozenset(concepts)


def _declared_group_keys() -> frozenset[str]:
    from .registry import all_specs

    keys = set(_registry)
    keys.update(
        spec.model._meta.label_lower for spec in all_specs() if getattr(spec, "global_search", None) is not None
    )
    return frozenset(keys)


def search_providers_declared(
    *, capabilities: frozenset[str] | None = None, table_permissions: frozenset[tuple[str, str]] | None = None
) -> bool:
    """Whether any provider is registered; in memory, no database access.

    With the person's ``capabilities`` and ``table_permissions`` (what the shell of a page already
    read), a provider whose gate the person does not pass does not count.
    """
    for provider in _registry.values():
        if capabilities is not None and provider.capability and provider.capability not in capabilities:
            continue
        if (
            table_permissions is not None
            and provider.table_key
            and (provider.table_key, provider.action) not in table_permissions
        ):
            continue
        return True
    return False


def _visible_items(user: Any, items: tuple[Any, ...]) -> tuple[Any, ...]:
    from skeleton.tenancy.context import current_context

    from .gates import Gates

    context = current_context()
    if not items or context.organization_id is None or context.external:
        return ()
    if context.actor is None or str(context.actor) != str(getattr(user, "pk", None)):
        return ()
    gates = Gates(user, memo=True)
    candidates = [item for item in items if item.owner_app == CORE_OWNER or gates.effective(item.owner_app)]
    gates.prime(candidates)
    return tuple(item for item in candidates if gates.passes(item))


def visible_providers(user: Any) -> tuple[SearchProvider, ...]:
    """Providers of effective apps whose gate ``user`` passes, by ``order`` then ``name``.

    Requires the tenant context of a request whose actor is ``user``; empty for an external person,
    outside an organization and for anyone but the actor of the context. App states, table
    permissions and capabilities are read at most once per request (``skeleton.system.gates``),
    whatever the number of providers. ``search`` does not run here.
    """
    return _visible_items(user, search_providers())


def visible_signals(user: Any) -> tuple[SearchSignal, ...]:
    """Signals of effective apps whose gate ``user`` passes, by ``order`` then ``name``.

    Same rules as ``visible_providers``: requires the request's tenant context for ``user``, empty
    for external persons and outside an organization, and never runs ``annotate`` here.
    """
    return _visible_items(user, search_signals())


def _gate_problems(
    name: str, *, table_key: str, action: str, capability: str, get_spec: Any, actions: Any, capabilities: Any
) -> list[str]:
    problems = []
    if table_key and isinstance(table_key, str):
        try:
            get_spec(table_key)
        except (KeyError, LookupError):
            problems.append(f"{name}: table_key {table_key!r} has no registered TableSpec")
    if isinstance(action, str) and action not in actions:
        problems.append(f"{name}: action {action!r} is not a table action")
    if capability and isinstance(capability, str) and capability not in capabilities:
        problems.append(f"{name}: capability {capability!r} is not an organization capability")
    return problems


def _owner_problems(name: str, *, owner_app: str, target: Any, installed: set[str], is_library: Any) -> list[str]:
    if owner_app == CORE_OWNER:
        if not str(getattr(target, "__module__", "")).startswith(f"{CORE_OWNER}."):
            return [f"{name}: owner_app {CORE_OWNER!r} is reserved to the core"]
        return []
    if owner_app not in installed:
        return [f"{name}: owner_app {owner_app!r} is not an installed app"]
    if is_library(owner_app):
        # A library shows no screens (#1113): the provider/signal belongs to the app built on it.
        return [f"{name}: owner_app {owner_app!r} is a first-party library"]
    return []


def search_provider_problems() -> list[str]:
    """What check E070 reports: the refused registrations and what is wrong with the registered ones."""
    from django.apps import apps

    from skeleton.access.capabilities import CAPABILITIES
    from skeleton.access.policies import ACTIONS

    from .app_registry import is_library
    from .registry import get_spec

    problems = list(_rejected)
    installed = {config.label for config in apps.get_app_configs()}
    for provider in search_providers():
        name = provider.name
        problems.extend(f"{name}: {problem}" for problem in _shape_problems(provider))
        problems.extend(
            _owner_problems(
                name, owner_app=provider.owner_app, target=provider.search, installed=installed, is_library=is_library
            )
        )
        if not str(provider.label or "").strip():
            problems.append(f"{name}: label is empty")
        problems.extend(
            _gate_problems(
                name,
                table_key=provider.table_key,
                action=provider.action,
                capability=provider.capability,
                get_spec=get_spec,
                actions=ACTIONS,
                capabilities=CAPABILITIES,
            )
        )
    return problems


def search_signal_problems() -> list[str]:
    """What check E075 reports: refused signals and invalid registered signals (#1382)."""
    from django.apps import apps

    from skeleton.access.capabilities import CAPABILITIES
    from skeleton.access.policies import ACTIONS

    from .app_registry import is_library
    from .registry import get_spec

    problems = list(_rejected_signals)
    installed = {config.label for config in apps.get_app_configs()}
    concepts = declared_concepts()
    group_keys = _declared_group_keys()
    for signal in search_signals():
        name = signal.name
        problems.extend(f"{name}: {problem}" for problem in _signal_shape_problems(signal))
        problems.extend(
            _owner_problems(
                name, owner_app=signal.owner_app, target=signal.annotate, installed=installed, is_library=is_library
            )
        )
        if (
            isinstance(signal.concept, str)
            and signal.concept
            and not (signal.owner_app == CORE_OWNER and signal.concept == "*")
            and signal.concept not in concepts
        ):
            problems.append(
                f"{name}: concept {signal.concept!r} is not declared by any search provider or searchable table"
            )
        if isinstance(signal.providers, tuple):
            for provider_name in signal.providers:
                if provider_name not in group_keys:
                    problems.append(
                        f"{name}: provider {provider_name!r} is not a registered search provider or searchable table"
                    )
        problems.extend(
            _gate_problems(
                name,
                table_key=signal.table_key,
                action=signal.action,
                capability=signal.capability,
                get_spec=get_spec,
                actions=ACTIONS,
                capabilities=CAPABILITIES,
            )
        )
    return problems
