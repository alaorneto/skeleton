"""The current execution context, as plain state (#307).

``skeleton/common`` reads it without depending on ``skeleton/tenancy``: the context managers that
open transactions, set the PostgreSQL GUCs and validate memberships stay in
``skeleton.tenancy.context``, which re-exports these names (the public surface for apps).
"""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class Context:
    actor: UUID | None = None
    organization_id: UUID | None = None
    request_id: UUID | None = None
    source: str = "sql:unattributed"
    platform_admin: bool = False
    system: bool = False
    using: str = "default"
    # Scopes of the API token that authenticated the request (#46); None for a session.
    credential_scopes: frozenset[str] | None = None
    # Global audit reading by the platform auditor (#34); only inside ``platform_audit_scope``.
    platform_auditor: bool = False
    # An external person in the organization's portal (#531): no member power applies.
    external: bool = False


_context: ContextVar[Context | None] = ContextVar("skeleton_context", default=None)
# Per-request memo (#24): created by ``skeleton.tenancy.context.request_context``, gone when the
# request ends. Never an authorization cache across requests: a revocation applies on the next one.
_request_cache: ContextVar[dict[Any, Any] | None] = ContextVar("skeleton_request_cache", default=None)
# Set by a write to a table that decides access (#1168): from then on, nothing of the access memo
# is reused in this unit of work, even if a savepoint later rolls the write back.
ACCESS_CHANGED = "skeleton.access.changed"


def current_context() -> Context:
    return _context.get() or Context()


def access_changed() -> None:
    """A table that decides access was written: stop reusing access decisions until the request ends (#1168).

    Called by the record writes of models with ``invalidates_access_memo``; a no-op outside a request.
    """
    cache = _request_cache.get()
    if cache is not None:
        cache[ACCESS_CHANGED] = True


# A record was written in the request (#1222). Read by ``skeleton.service_api.request_memo``.
RECORD_WRITTEN = "skeleton.records.written"


def record_written() -> None:
    """A record is being written: what the request memoized from reads is no longer true (#1222).

    Called by every write of the record bases; a no-op outside a request. The mark stays until
    the request ends, because the request is one transaction: a value read after the write
    could be the value of a savepoint that is rolled back later.
    """
    cache = _request_cache.get()
    if cache is not None:
        cache[RECORD_WRITTEN] = True


def record_was_written() -> bool:
    """Whether a record was written since the request (or the unit of work) began."""
    cache = _request_cache.get()
    return bool(cache and cache.get(RECORD_WRITTEN))


def in_context() -> bool:
    """Whether any request, tenant or system context is open in this execution context."""
    return _context.get() is not None


def is_tenant_model(model: Any) -> bool:
    """Whether ``model`` belongs to an organization: it declares the ``organization`` field.

    The field name is the contract (check skeleton.E017 forbids it on global records): it
    turns on tenant filtering in managers, tenant validation on writes and tenant RLS in DDL.
    Works on historical migration models too.
    """
    return any(field.name == "organization" for field in model._meta.fields)


# The core's app labels all start with ``sk_``; the manifest validator refuses the prefix to apps.
CORE_LABEL_PREFIX = "sk_"


def is_app_global_table(model: Any) -> bool:
    """Whether ``model`` is a global table declared by an app (#576): no organization, label outside the core.

    Its writes require a system context without organization (``SystemRecord._validate_context``)
    and, once its infrastructure is frozen with ``writes: "system"``, the database guard too. The
    core's own global tables are written only by its services and stay outside this rule. Works
    on historical migration models too.
    """
    return not is_tenant_model(model) and not model._meta.app_label.startswith(CORE_LABEL_PREFIX)
