"""Search providers (#1245): the concepts an app adds to the global search, registered in code.

An app registers a ``SearchProvider`` in ``AppConfig.ready()``, one for each concept a person looks
up by name or code ("Pacientes", "Contas"). Its ``search(*, actor, term, limit)`` searches through
the app's own service API, with the app's authorization, and returns a ``ProviderResults``: for
each hit the title, a detail line and the address of the app's own screen. The global search
(``skeleton.records.search``) shows the provider's group next to the groups of the tables marked
with ``TableSpec.global_search``, on its three surfaces.

The core calls a provider only for whom may see it (``visible_providers``: the owner app is
effective in the organization and the person passes the optional gate; never an external person).
The gate only hides: it never grants access, and ``search`` runs in the request's tenant context
with the actor, never in ``system_context``. A registration that does not fit is left out of the
search and reported by check ``skeleton.E070``, which also validates the registered ones.
"""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .slots import CORE_OWNER

__all__ = [
    "MAX_ORDER",
    "ProviderHit",
    "ProviderResults",
    "SearchProvider",
    "get_search_provider",
    "register_search_provider",
    "search_provider_problems",
    "search_providers",
    "search_providers_declared",
    "visible_providers",
]

MAX_ORDER = 9999
_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")


@dataclass(frozen=True)
class ProviderHit:
    """One result of a provider: what the person reads and the screen of the app it opens.

    ``label`` is the title; ``detail`` the second line (a code, a state). ``url`` is a path on the
    same origin (``"/o/<org>/…"``, from ``reverse``): a hit with any other address is discarded.
    """

    label: str
    url: str
    detail: str = ""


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
    The optional gate, like a dashboard widget's: ``(table_key, action)`` among the person's table
    permissions, or ``capability`` among their capabilities. It only hides, never grants.
    """

    name: str
    owner_app: str
    label: Any
    search: Callable[..., ProviderResults]
    order: int = 100
    table_key: str = ""
    action: str = "read"
    capability: str = ""


_registry: dict[str, SearchProvider] = {}
_rejected: list[str] = []


def _takes_the_contract(search: Any) -> bool:
    """Whether ``search`` can be called as ``search(actor=..., term=..., limit=...)``."""
    try:
        inspect.signature(search).bind(actor=None, term="", limit=1)
    except TypeError:
        return False
    except ValueError:  # No signature to read (a builtin): the call itself will tell.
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
    for field in ("table_key", "action", "capability"):
        if not isinstance(getattr(provider, field), str):
            problems.append(f"{field} must be text")
    return problems


def _reject(problem: str) -> None:
    if problem not in _rejected:  # A second ready() reports the same problem once.
        _rejected.append(problem)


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


def unregister_search_provider(name: str) -> None:
    """Tests only: remove a registration (restore the registry at the end of the test)."""
    _registry.pop(name, None)


def search_providers() -> tuple[SearchProvider, ...]:
    """Every registered provider, by ``order`` then ``name``."""
    return tuple(sorted(_registry.values(), key=lambda provider: (provider.order, provider.name)))


def get_search_provider(name: str) -> SearchProvider | None:
    return _registry.get(name)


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


def visible_providers(user: Any) -> tuple[SearchProvider, ...]:
    """Providers of effective apps whose gate ``user`` passes, by ``order`` then ``name``.

    Requires the tenant context of a request whose actor is ``user``; empty for an external person,
    outside an organization and for anyone but the actor of the context. App states, table
    permissions and capabilities are read at most once per request (``skeleton.system.gates``),
    whatever the number of providers. ``search`` does not run here.
    """
    from skeleton.tenancy.context import current_context

    from .gates import Gates

    providers = search_providers()
    context = current_context()
    if not providers or context.organization_id is None or context.external:
        return ()
    if context.actor is None or str(context.actor) != str(getattr(user, "pk", None)):
        return ()
    gates = Gates(user, memo=True)
    candidates = [item for item in providers if item.owner_app == CORE_OWNER or gates.effective(item.owner_app)]
    gates.prime(candidates)
    return tuple(item for item in candidates if gates.passes(item))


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
        if provider.owner_app == CORE_OWNER:
            if not str(getattr(provider.search, "__module__", "")).startswith(f"{CORE_OWNER}."):
                problems.append(f"{name}: owner_app {CORE_OWNER!r} is reserved to the core")
        elif provider.owner_app not in installed:
            problems.append(f"{name}: owner_app {provider.owner_app!r} is not an installed app")
        elif is_library(provider.owner_app):
            # A library shows no screens (#1113): the provider belongs to the app built on it.
            problems.append(f"{name}: owner_app {provider.owner_app!r} is a first-party library")
        if not str(provider.label or "").strip():
            problems.append(f"{name}: label is empty")
        if provider.table_key and isinstance(provider.table_key, str):
            try:
                get_spec(provider.table_key)
            except (KeyError, LookupError):
                problems.append(f"{name}: table_key {provider.table_key!r} has no registered TableSpec")
        if isinstance(provider.action, str) and provider.action not in ACTIONS:
            problems.append(f"{name}: action {provider.action!r} is not a table action")
        if provider.capability and isinstance(provider.capability, str) and provider.capability not in CAPABILITIES:
            problems.append(f"{name}: capability {provider.capability!r} is not an organization capability")
    return problems
