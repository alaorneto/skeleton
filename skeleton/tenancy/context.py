"""Explicit synchronous transaction contexts; never derive identity from request input."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, Protocol
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db import connections, transaction

from skeleton.accounts.platform import is_platform_admin
from skeleton.common.context import (  # noqa: F401  Re-exported (#307).
    Context,
    _context,
    _request_cache,
    current_context,
    in_context,
)
from skeleton.common.exceptions import MissingTenantContext


class InvalidContext(RuntimeError):
    pass


class HasSysid(Protocol):
    @property
    def sysid(self) -> UUID: ...


# An identity may be a record, a UUID or its string form; the record's sysid wins.
IdentityRef = HasSysid | UUID | str | None


# The only system contexts an HTTP request may open (docs/access-control.md). Each is chosen by
# server code after its own validation, never by a body or header value.
# ``external:validated`` (#532): the acceptance of an external invitation, after the token and the verified email.
# ``inbound_webhook:received`` (#1203): the call of a provider to a webhook an enabled app declared, opened
# by ``skeleton.integrations.inbound.views`` for the organization in the path before the app's verifier.
# ``public_link:validated`` (#1204): a public link of an app, opened by
# ``skeleton.integrations.public_links`` for the organization in the path; the token digest is the proof.
# ``external:signup`` (#1423): the self signup of an app to the portal, opened by
# ``skeleton.tenancy.external_signup`` for the organization in the path, to read whether the app
# opened it and, for the signed-in person with a verified email, to admit whom the app's recognizer
# recognized.
VALIDATED_IDENTITY_REASONS = frozenset(
    {
        "invitation:validated",
        "sso:validated",
        "external:validated",
        "inbound_webhook:received",
        "public_link:validated",
        "external:signup",
        # #1422: the app's phone channel delivers in the organization of the invitation, after the commit.
        "external:phone_delivery",
    }
)
PLATFORM_ADMIN_REASONS = frozenset(
    {
        "organization:create",
        "organization:bootstrap",
        "builtin-roles",
        "organization:designate-admin",
        "platform:organization-inspect",
        # The platform acting on one organization's billing account (#405).
        "platform:billing",
        # The platform assigning or withdrawing an app in one organization (#699).
        "platform:apps",
        # The platform locking a setting of one organization and writing its value (#701).
        "platform:setting-lock",
        # The platform reading and answering one organization's support ticket, only through the
        # support channel app (#1283, skeleton.service_api.platform_support.in_organization).
        "platform:support",
    }
)
# Admission by the person (#26, #27): opened by the admission services for one organization,
# after their own checks. ``join:request`` acts for the authenticated requester; ``join:link``
# also validates a link before login, the token digest being the proof (like an invitation).
JOIN_REASONS = frozenset({"join:request", "join:link", "join:domain"})
# ``join:domain`` runs when an email is confirmed, possibly before any login: the confirmed
# address of the person is the proof.
_ANONYMOUS_JOIN_REASONS = frozenset({"join:link", "join:domain"})
# The platform API (#711): a ``platform`` token reading one organization's billing, read-only.
# Admitted only when the request runs with the scope ``platform.billing:read`` (never a session).
PLATFORM_CLIENT_REASONS = frozenset({"platform:api"})
PLATFORM_CLIENT_SCOPES = frozenset({"platform.billing:read", "platform.billing_contacts:read"})
# The self-service signup of an organization (#715): opened only by ``skeleton.tenancy.signup``
# for the authenticated person, after its own checks; never for an anonymous request.
SIGNUP_REASONS = frozenset({"organization:signup"})
HTTP_SYSTEM_REASONS = (
    VALIDATED_IDENTITY_REASONS | PLATFORM_ADMIN_REASONS | JOIN_REASONS | PLATFORM_CLIENT_REASONS | SIGNUP_REASONS
)

_selected: ContextVar[UUID | None] = ContextVar("skeleton_selected_tenant", default=None)
# ``system`` (#576): ``on`` only inside a system context; the guard of a global app table reads it.
_GUCS = ("user_id", "tenant_id", "request_id", "source", "platform_admin", "platform_auditor", "external", "system")
# Every transaction-local setting the context writes; migrate_atomic puts them back between migrations (#1000).
CONTEXT_SETTINGS = tuple(f"skeleton.{name}" for name in _GUCS)
# One statement per context entry (#237); the names are constants, the values parameters.
_SET_GUCS = "SELECT " + ", ".join(f"set_config('skeleton.{name}', %s, true)" for name in _GUCS)


def request_cache() -> dict[Any, Any] | None:
    """Values memoized for the current request only; ``None`` outside one.

    A ``tenant_context`` opened without a request (jobs, CLI) opens its own request scope,
    so its memo lives exactly as long as that unit of work.
    """
    return _request_cache.get()


def _uuid(value: IdentityRef) -> UUID | None:
    if value is None:
        return None
    return UUID(str(getattr(value, "sysid", value)))


def _settings(context: Context) -> list[str]:
    """The values of ``_GUCS`` for ``context``, as ``set_config`` receives them."""
    values = (
        context.actor,
        context.organization_id,
        context.request_id,
        context.source,
        "on" if context.platform_admin else "off",
        "on" if context.platform_auditor else "off",
        "on" if context.external else "off",
        "on" if context.system else "off",
    )
    assert len(values) == len(_GUCS)  # noqa: S101 - invariant between the GUC list and its values
    return [str(value) if value is not None else "" for value in values]


def _apply(context: Context) -> None:
    connection = connections[context.using]
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute(_SET_GUCS, _settings(context))


def _transaction_aborted(connection: Any) -> bool:
    """True when PostgreSQL refuses further statements until a rollback."""
    raw = connection.connection
    if raw is None or connection.vendor != "postgresql":
        return False
    from psycopg.pq import TransactionStatus

    return bool(raw.info.transaction_status == TransactionStatus.INERROR)


@contextmanager
def _enter(context: Context, *, last: bool = False) -> Iterator[Context]:
    """Open ``context`` in its own savepoint and set its GUCs; put the prior ones back on the way out.

    A nested context with the same values as the prior one sets nothing and restores nothing
    (#1168): the settings in force are already its own, and a rollback of its savepoint returns
    to them. ``last`` is only for the tenancy middleware, whose request context ends (and
    commits) right after: nothing queries in between, so the prior settings are not restored.
    """
    prior = _context.get()
    if prior and prior.using != context.using:
        raise InvalidContext("A context cannot change database aliases.")
    same = prior is not None and _settings(prior) == _settings(context)
    with transaction.atomic(using=context.using):
        token = _context.set(context)
        try:
            if not same:
                _apply(context)
            yield context
        except BaseException:
            # The savepoint rollback of atomic() restores the prior GUCs (#237): never query an
            # aborted transaction here, so the original exception leaves the block.
            _context.reset(token)
            raise
        _context.reset(token)
        connection = connections[context.using]
        if same or last:
            return
        if prior and not connection.needs_rollback and not _transaction_aborted(connection):
            try:
                _apply(prior)
            except Exception:
                connection.close()
                raise


@contextmanager
def request_context(
    *,
    actor: IdentityRef,
    request_id: IdentityRef,
    source: str,
    using: str = "default",
    credential_scopes: frozenset[str] | None = None,
) -> Iterator[Context]:
    if _context.get() is not None:
        raise InvalidContext("Requests cannot nest.")
    selected_token = _selected.set(None)
    cache_token = _request_cache.set({})
    actor_id = _uuid(actor)
    context = Context(
        actor=actor_id,
        request_id=_uuid(request_id),
        source=source,
        # A token never carries the platform role: platform pages and GUC stay session-only.
        platform_admin=is_platform_admin(actor) and credential_scopes is None,
        using=using,
        credential_scopes=frozenset(credential_scopes) if credential_scopes is not None else None,
    )
    try:
        with _enter(context) as active:
            yield active
    finally:
        _request_cache.reset(cache_token)
        _selected.reset(selected_token)


_VALIDATED = "skeleton.tenancy.validated_membership"


def _validated_key(using: str, organization_id: UUID | None, actor_id: UUID | None) -> tuple[Any, ...]:
    return (_VALIDATED, using, organization_id, actor_id)


def _validate_membership(organization_id: UUID, actor_id: UUID | None, using: str) -> None:
    """The actor's live membership, read at the start of the request and kept until it ends (#1168).

    The row is kept in the request's memo, so a nested ``tenant_context`` of the same request,
    organization and actor does not read it again, and the access policies start from it
    (``validated_membership``). A write to a table that decides access drops it.
    """
    from skeleton.common.context import ACCESS_CHANGED
    from skeleton.tenancy.models import Membership

    if actor_id is None:
        raise PermissionDenied("Organization is unavailable.")
    cache = _request_cache.get()
    key = _validated_key(using, organization_id, actor_id)
    if cache is not None and not cache.get(ACCESS_CHANGED) and cache.get(key) is not None:
        return
    membership = (
        Membership.all_objects.using(using)
        .filter(
            organization_id=organization_id,
            user_id=actor_id,
            is_active=True,
            deleted_at__isnull=True,
            organization__is_active=True,
            organization__deleted_at__isnull=True,
            user__is_active=True,
            user__deleted_at__isnull=True,
        )
        .first()
    )
    if membership is None:
        raise PermissionDenied("Organization is unavailable.")
    if cache is not None and not cache.get(ACCESS_CHANGED):
        cache[key] = membership


def validated_membership(user_id: UUID) -> Any:
    """The membership ``tenant_context`` validated for this request, organization and actor, or ``None``.

    Only for ``user_id`` equal to the context's actor, and never after an access table was
    written in the request: the policies then read the membership again.
    """
    from skeleton.common.context import ACCESS_CHANGED

    cache = _request_cache.get()
    context = current_context()
    if cache is None or cache.get(ACCESS_CHANGED) or context.actor is None or context.actor != user_id:
        return None
    if context.system or context.external or context.organization_id is None:
        return None
    return cache.get(_validated_key(context.using, context.organization_id, user_id))


@contextmanager
def tenant_context(
    *, organization_id: IdentityRef, actor: IdentityRef, source: str, using: str = "default", _last: bool = False
) -> Iterator[Context]:
    """The organization's context for ``actor``, a validated member. ``_last``: see ``_enter`` (middleware only)."""
    tenant_id, actor_id = _uuid(organization_id), _uuid(actor)
    prior = _context.get()
    if prior is None:
        # Install the actor GUC before self-discovery on PostgreSQL.
        with request_context(actor=actor, request_id=None, source=source, using=using):
            with tenant_context(organization_id=tenant_id, actor=actor, source=source, using=using) as active:
                yield active
        return
    if tenant_id is None:
        raise MissingTenantContext("Organization is required.")
    if prior and prior.external:
        raise InvalidContext("An external context never opens a member context.")
    if prior and prior.actor != actor_id:
        raise InvalidContext("Actor may change only through the authentication hook.")
    if prior and prior.organization_id not in (None, tenant_id):
        raise InvalidContext("A transaction cannot cross tenants.")
    selected = _selected.get()
    if prior and selected not in (None, tenant_id):
        raise InvalidContext("A request may select only one tenant.")
    if not (prior and prior.system):
        # Membership has a deliberately restricted self-discovery SELECT policy.
        _validate_membership(tenant_id, actor_id, using)
    if prior:
        _selected.set(tenant_id)
    context = replace(prior or Context(using=using), actor=actor_id, organization_id=tenant_id, source=source)
    with _enter(context, last=_last and prior is not None and prior.organization_id is None) as active:
        yield active


def _validate_external_access(organization_id: UUID, actor_id: UUID | None, using: str) -> None:
    """A live, active external access of an active person in an active organization."""
    from skeleton.tenancy.models import ExternalAccess

    if actor_id is None:
        raise PermissionDenied("Organization is unavailable.")
    access = (
        ExternalAccess.all_objects.using(using)
        .filter(
            organization_id=organization_id,
            user_id=actor_id,
            is_active=True,
            deleted_at__isnull=True,
            organization__is_active=True,
            organization__deleted_at__isnull=True,
            user__is_active=True,
            user__deleted_at__isnull=True,
        )
        .exists()
    )
    if not access:
        raise PermissionDenied("Organization is unavailable.")  # The same answer as a missing membership.


def _require_portal_enabled(using: str) -> None:
    """Inside the organization's context (the policy has no self-discovery): the portal must be on."""
    from skeleton.tenancy.models import ExternalAccessPolicy

    if not ExternalAccessPolicy.objects.using(using).filter(enabled=True).exists():
        raise PermissionDenied("Organization is unavailable.")


@contextmanager
def external_context(
    *,
    organization_id: IdentityRef,
    actor: IdentityRef,
    source: str = "http:portal",
    request_id: IdentityRef = None,
    using: str = "default",
) -> Iterator[Context]:
    """The organization's portal for an external person (#531): ``external=True``, no member power.

    Validates a live ``ExternalAccess`` instead of a ``Membership``; a member context and an
    external one never nest in each other (``InvalidContext``), so a person who is both member and
    external has, inside the portal, only what the apps expose for external use.
    """
    tenant_id, actor_id = _uuid(organization_id), _uuid(actor)
    prior = _context.get()
    if prior is None:
        with request_context(actor=actor, request_id=request_id, source=source, using=using):
            with external_context(
                organization_id=tenant_id, actor=actor, source=source, request_id=request_id, using=using
            ) as active:
                yield active
        return
    if tenant_id is None:
        raise MissingTenantContext("Organization is required.")
    if prior.system or prior.organization_id is not None:
        raise InvalidContext("An external context opens only at the top of a request.")
    if prior.actor != actor_id:
        raise InvalidContext("Actor may change only through the authentication hook.")
    if prior.credential_scopes is not None:
        raise InvalidContext("An API token never opens an external context.")
    if _selected.get() not in (None, tenant_id):
        raise InvalidContext("A request may select only one tenant.")
    # ExternalAccess has the same restricted self-discovery SELECT policy as Membership.
    _validate_external_access(tenant_id, actor_id, using)
    _selected.set(tenant_id)
    context = replace(
        prior, actor=actor_id, organization_id=tenant_id, source=source, external=True, platform_admin=False
    )
    with _enter(context) as active:
        _require_portal_enabled(using)
        yield active


@contextmanager
def system_context(*, reason: str, organization_id: IdentityRef = None, using: str = "default") -> Iterator[Context]:
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidContext("A system context requires a reason.")
    tenant_id = _uuid(organization_id)
    prior = _context.get()
    if prior is not None and prior.external:
        raise InvalidContext("A system context cannot open inside an external context.")
    # These are private, narrow identity admission paths, never request-selectable flags.
    admitted = (
        reason in VALIDATED_IDENTITY_REASONS
        or bool(prior and prior.platform_admin and reason in PLATFORM_ADMIN_REASONS)
        or bool(prior and reason in JOIN_REASONS and (prior.actor is not None or reason in _ANONYMOUS_JOIN_REASONS))
        or bool(prior and reason in SIGNUP_REASONS and prior.actor is not None)
        or bool(
            prior
            and reason in PLATFORM_CLIENT_REASONS
            and prior.credential_scopes is not None
            and prior.credential_scopes & PLATFORM_CLIENT_SCOPES
        )
    )
    if prior and not prior.system and not admitted:
        raise InvalidContext("A request cannot promote itself to a system context.")
    if prior and prior.organization_id not in (None, tenant_id):
        raise InvalidContext("System work must use one transaction per tenant.")
    if prior and tenant_id is not None:
        if _selected.get() not in (None, tenant_id):
            raise InvalidContext("A request may select only one tenant.")
        _selected.set(tenant_id)
    context = replace(
        prior or Context(using=using), organization_id=tenant_id, source="system:" + reason.strip(), system=True
    )
    if prior is not None:
        with _enter(context) as active:
            yield active
        return
    # A top-level system context owns the selected tenant of its unit of work (#237).
    selected_token = _selected.set(None)
    try:
        with _enter(context) as active:
            yield active
    finally:
        _selected.reset(selected_token)


# Prefix of the reason of every command_context; the audit shows ``system:command:<reason>``.
COMMAND_REASON_PREFIX = "command:"


@contextmanager
def command_context(*, reason: str, using: str = "default") -> Iterator[Context]:
    """The system context of an app's management command (#576), the only public way to open one.

    It is how an operator command writes the app's global tables (``SystemRecord``, scope
    ``global``), which refuse any write outside a system context without organization. It opens
    only at the top of a unit of work: inside a request, tenant, system, job or event consumer
    context it is refused, so a view, a service or a consumer cannot use it to widen its access.
    The import boundary (E019) also accepts it only in ``management/commands/`` of the app. The
    writes are audited by the table triggers with ``source=system:command:<reason>``.
    """
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidContext("A command context requires a reason.")
    if _context.get() is not None:
        raise InvalidContext("A command context opens only at the top of a management command.")
    with system_context(reason=COMMAND_REASON_PREFIX + reason.strip(), using=using) as active:
        yield active


def refresh_authenticated_actor(user: Any) -> None:
    """Called only by completed login/logout signals, not intermediate MFA stages."""
    prior = _context.get()
    if prior is None:
        return
    if prior.organization_id is not None:
        raise InvalidContext("Authentication cannot change within a tenant transaction.")
    context = replace(
        prior,
        actor=_uuid(user) if getattr(user, "is_authenticated", False) else None,
        platform_admin=is_platform_admin(user),
    )
    _context.set(context)
    _apply(context)


@contextmanager
def platform_audit_scope(user: Any) -> Iterator[Context]:
    """Read the global audit trail as a platform auditor (#34), and nothing else.

    Turns on ``skeleton.platform_auditor`` for the duration, after checking ``audit.read``,
    outside any tenant and for a session (never an API token). Administrators already read it.
    """
    from skeleton.accounts.platform import AUDIT_READ, has_platform_capability

    prior = _context.get()
    if prior is None or prior.system or prior.organization_id is not None or prior.credential_scopes is not None:
        raise InvalidContext("Global audit reading runs in a session request without a tenant.")
    if prior.actor != _uuid(user) or not has_platform_capability(user, AUDIT_READ):
        raise PermissionDenied("Platform audit reading required.")
    context = replace(prior, platform_auditor=True)
    token = _context.set(context)
    try:
        _apply(context)
        yield context
    finally:
        _context.reset(token)
        if not connections[prior.using].needs_rollback:
            _apply(prior)


@contextmanager
def verified_owner(user: Any) -> Iterator[Context]:
    """Act as ``user`` for self-discovery right after their email confirmation proved ownership.

    For the confirmation of a signup made through a join link (#27), which may happen on another
    device without a session. Only outside any tenant and only when the request has no other
    actor; the previous context comes back at the end.
    """
    prior = _context.get()
    if prior is None:
        # Outside any request (the adapter called directly, a command): a scope of its own.
        with request_context(actor=user, request_id=None, source="account:email-confirmed") as active:
            yield active
        return
    if prior.system or prior.organization_id is not None:
        raise InvalidContext("Owner verification runs in a request without a tenant.")
    if prior.actor not in (None, _uuid(user)):
        raise InvalidContext("Another identity is already acting in this request.")
    context = replace(prior, actor=_uuid(user), platform_admin=False)
    token = _context.set(context)
    try:
        _apply(context)
        yield context
    finally:
        _context.reset(token)
        if not connections[prior.using].needs_rollback:
            _apply(prior)


def own_rows(model: Any, user: Any, *, using: str = "default") -> Any:
    """Live rows of ``model`` that belong to ``user`` in every organization (self-discovery).

    Only models that declare ``self_discovery_field`` (frozen as ``self_discovery_column``
    in their migration) qualify. The filter by user is explicit in Python as defense in depth;
    the PostgreSQL policy also limits cross-tenant reads to the actor GUC.
    The normal manager stays restricted to the current tenant, and writes never cross it.
    """
    field = getattr(model, "self_discovery_field", None)
    if not field:
        raise InvalidContext(f"{model._meta.label} does not declare self-discovery.")
    if not getattr(user, "is_authenticated", False):
        return model.all_objects.using(using).none()
    actor = current_context().actor
    if actor is not None and actor != user.pk:
        raise InvalidContext("Self-discovery reads only the current actor's rows.")
    column = model._meta.get_field(field).attname
    rows = model.all_objects.using(using).filter(**{column: user.pk})
    if any(item.name == "deleted_at" for item in model._meta.fields):
        rows = rows.filter(deleted_at__isnull=True)  # Operational tables have no tombstones.
    return rows


def memberships_for_user(user: Any, *, using: str = "default", all_organizations: bool = False) -> list[dict[str, Any]]:
    """The person's active memberships; on an organization host only that organization's (#483).

    Narrowing is presentation, never authorization: account lifecycle, security and privacy pass
    ``all_organizations=True`` so that they always see every organization.
    """
    from skeleton.tenancy.models import Membership

    if not getattr(user, "is_authenticated", False):
        return []
    from django.db.models import F

    from .routing import site_organization_id

    site = None if all_organizations else site_organization_id()
    rows = list(
        own_rows(Membership, user, using=using)
        .filter(
            is_active=True,
            organization__is_active=True,
            organization__deleted_at__isnull=True,
        )
        .values(
            "sysid",
            "organization_id",
            "is_active",
            organization_name=F("organization__name"),
            organization_slug=F("organization__slug"),
        )
    )
    if site is not None:
        rows = [row for row in rows if row["organization_id"] == site]
    return rows
