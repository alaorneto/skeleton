"""What a person passes among the gates of things apps add to the core's screens (#1051).

Dashboard widgets (``dashboard_widgets.py``) and contributions to interface slots (``slots.py``)
share one filter: the app that offers the item is effective in the organization, and the person
passes its optional gate, ``(table_key, action)`` among their table permissions or ``capability``
among their capabilities. ``Gates`` reads each of those facts at most once, whatever the number
of items, so a screen with many items costs a fixed number of queries.

The gate only hides: it never grants access. The item still authorizes through the service API
of its own app when it runs. Nothing here opens ``system_context``.

With ``memo=True`` the table permissions and the capabilities are also kept in the request cache
(``skeleton.tenancy.context.request_cache``) under the database alias, the organization, the
external flag, the token scopes, the person and their ``auth_version``: several resolutions in
the same request read them once, and nothing survives the request. The app states are already
memoized per request by ``application_states``.
"""

from __future__ import annotations

from typing import Any, Protocol

__all__ = ["Gated", "Gates"]

_MEMO = "skeleton.system.gates"
_MISSING = object()


class Gated(Protocol):
    """Anything with the optional gate of a menu entry: a dashboard widget, a slot contribution."""

    @property
    def table_key(self) -> str: ...

    @property
    def action(self) -> str: ...

    @property
    def capability(self) -> str: ...


class Gates:
    """The gate facts of ``user`` in the current tenant context, each loaded on first need.

    Requires the tenant (or external) context of a request, job or test. ``prime(items)`` loads
    up front what a batch of items will need, so the number of queries never depends on the order
    in which the items are checked.
    """

    def __init__(self, user: Any, *, memo: bool = False) -> None:
        self.user = user
        self.memo = memo
        self._values: dict[str, Any] = {}

    @property
    def states(self) -> dict[str, dict[str, Any]]:
        from .applications import application_states

        if "states" not in self._values:
            self._values["states"] = application_states()
        return self._values["states"]

    def effective(self, app_label: str) -> bool:
        """Whether ``app_label`` is installed with a manifest and effective in the organization."""
        return bool(self.states.get(app_label, {}).get("effective"))

    @property
    def permissions(self) -> frozenset[tuple[str, str]]:
        def load() -> frozenset[tuple[str, str]]:
            from skeleton.access.policies import table_permissions

            return table_permissions(self.user)

        return self._load("permissions", load)

    @property
    def capabilities(self) -> frozenset[str]:
        def load() -> frozenset[str]:
            from skeleton.access.capabilities import capabilities_for

            return frozenset(capabilities_for(self.user))

        return self._load("capabilities", load)

    def prime(self, items: list[Any] | tuple[Any, ...]) -> None:
        """Load the permissions when any item has a table gate, the capabilities when any asks one."""
        if any(item.table_key for item in items):
            self.permissions  # noqa: B018 - loading is the point
        if any(item.capability for item in items):
            self.capabilities  # noqa: B018 - loading is the point

    def passes(self, item: Gated) -> bool:
        """The gate of ``item``: a table of an app that is not effective, or a missing pair, hides it."""
        if item.table_key:
            owner = item.table_key.split(".", 1)[0]
            states = self.states
            if owner in states and not states[owner]["effective"]:
                return False
            if (item.table_key, item.action) not in self.permissions:
                return False
        if item.capability and item.capability not in self.capabilities:
            return False
        return True

    def _load(self, part: str, loader: Any) -> Any:
        value = self._values.get(part, _MISSING)
        if value is not _MISSING:
            return value
        cache, key = self._request_memo(part)
        if cache is not None and key in cache:
            value = cache[key]
        else:
            value = loader()
            if cache is not None:
                cache[key] = value
        self._values[part] = value
        return value

    def _request_memo(self, part: str) -> tuple[dict[Any, Any] | None, tuple[Any, ...]]:
        from skeleton.tenancy.context import current_context, request_cache

        if not self.memo:
            return None, ()
        context = current_context()
        key = (
            _MEMO,
            part,
            context.using,
            context.organization_id,
            context.external,
            context.credential_scopes,
            getattr(self.user, "pk", None),
            getattr(self.user, "auth_version", None),
        )
        return request_cache(), key
