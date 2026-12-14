from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.db.models import Exists, Model, OuterRef, Q, QuerySet

from skeleton.accounts.platform import is_platform_admin
from skeleton.system.registry import get_spec
from skeleton.tenancy.context import MissingTenantContext, current_context

from .derivation import DERIVED_ACTION_MAP, AccessRoute, access_route, anchor_record

if TYPE_CHECKING:
    from skeleton.accounts.models import User
    from skeleton.audit.models import AuditEvent
    from skeleton.common.models import SecuredRecord
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    from .models import Role

ACTIONS = {"read", "create", "update", "delete", "restore", "manage_access", "audit"}


def external() -> bool:
    """Whether the current context is an external person in the portal (#531)."""
    return current_context().external


def refuse_external() -> None:
    """No member power applies in an external context, even to a person who is also a member (#531)."""
    if external():
        raise PermissionDenied("External access has no member powers.")


def active_membership(user: User) -> Membership:
    return _subject(user).membership


def _check_actor(user: User) -> None:
    """What every decision checks again, on every call and before any memo: no query."""
    refuse_external()  # Before any membership lookup.
    if current_context().organization_id is None:
        raise MissingTenantContext("Authorization requires a tenant context.")
    if not getattr(user, "is_authenticated", False) or not user.is_active or user.deleted_at is not None:
        raise PermissionDenied("Active membership required.")


def _load_membership(user: User) -> Membership:
    from skeleton.tenancy.context import validated_membership
    from skeleton.tenancy.models import Membership

    membership = validated_membership(user.pk)  # Fetched by tenant_context at the start (#1168).
    if membership is None:
        membership = Membership.objects.filter(
            user=user, is_active=True, organization__is_active=True, organization__deleted_at__isnull=True
        ).first()
    if membership is None:
        raise PermissionDenied("Active membership required.")
    return membership


_SUBJECTS = "skeleton.access.subject"
_DENIED = object()
_DERIVED = "derived"


def _subject(user: User) -> _Subject:
    """The actor's ``_Subject``, built once per request for the context and the person (#1168).

    Access is decided at the start of the request and holds until it ends: the memo lives in
    ``request_cache`` (gone with the request, or with the job's unit of work), keyed by the
    database, the organization, the context's flags and the person, so nothing crosses
    requests, organizations or contexts. A write to a table that decides access stops the reuse
    for the rest of the request (``ACCESS_CHANGED``); the checks without a query run on every call.
    """
    from skeleton.common.context import ACCESS_CHANGED
    from skeleton.tenancy.context import request_cache

    _check_actor(user)
    cache = request_cache()
    if cache is None or cache.get(ACCESS_CHANGED):
        return _Subject(user)
    context = current_context()
    key = (
        _SUBJECTS,
        context.using,
        context.organization_id,
        context.actor,
        context.system,
        context.platform_auditor,
        context.credential_scopes,
        user.pk,
    )
    subject = cache.get(key)
    if subject is _DENIED:
        raise PermissionDenied("Active membership required.")
    if subject is None:
        try:
            subject = _Subject(user)
        except PermissionDenied:
            cache[key] = _DENIED
            raise
        cache[key] = subject
    return cast("_Subject", subject)


class _Subject:
    """The actor's membership and what follows from it, resolved once per request (#227, #1168).

    Built by ``_subject``, which keeps it only in the request's memo (``request_cache``) under
    the context and the person; never in a module, a process cache or anything that outlives
    the request. ``roles()`` and ``group_ids()`` stay subqueries; the role rows and the table
    permissions of the roles are each read once, at the first decision that needs them, and
    the permissions answer every table and action for the rest of the request (#1221).

    The authorized querysets are built once per subject too (#1343): ``queryset`` keeps the
    first one built for a table, action and ``include_deleted`` and hands out only clones, so a
    caller's ``filter`` never reaches what the next caller gets. The memo goes with the subject:
    a write that changes access makes ``_subject`` build a new one, and outside a request every
    call has its own.
    """

    __slots__ = ("user", "membership", "_admin", "_tables", "_role_rows", "_held", "_pairs", "_querysets")

    def __init__(self, user: User) -> None:
        self.user = user
        self.membership = _load_membership(user)  # The only Membership query of the request.
        self._admin: bool | None = None
        self._tables: dict[str, UUID | None] = {}
        self._role_rows: tuple[tuple[UUID, str, bool], ...] | None = None
        self._held: dict[tuple[str, str], UUID] | None = None
        self._pairs: frozenset[tuple[str, str]] | None = None
        self._querysets: dict[tuple[str, str, str, bool], QuerySet[Any]] = {}

    def queryset(self, key: tuple[str, str, str, bool], build: Callable[[], QuerySet[Any]]) -> QuerySet[Any]:
        """A clone of the queryset ``build`` gives for ``key``, built at the first call only (#1343).

        The memoized queryset is never evaluated nor handed out: each caller gets its own clone,
        with its own result cache, and chains on it without touching the next caller's.
        """
        built = self._querysets.get(key)
        if built is None:
            built = self._querysets[key] = build()
        return built.all()

    def group_ids(self) -> QuerySet[Any, UUID]:
        from .models import GroupMember

        return GroupMember.objects.filter(membership=self.membership, group__deleted_at__isnull=True).values_list(
            "group_id", flat=True
        )

    def roles(self) -> QuerySet[Role]:
        from .models import GroupRole, MemberRole, Role

        direct = MemberRole.objects.filter(membership=self.membership, role__deleted_at__isnull=True).values_list(
            "role_id", flat=True
        )
        grouped = GroupRole.objects.filter(group_id__in=self.group_ids(), role__deleted_at__isnull=True).values_list(
            "role_id", flat=True
        )
        return Role.objects.filter(Q(sysid__in=direct) | Q(sysid__in=grouped))

    def role_rows(self) -> tuple[tuple[UUID, str, bool], ...]:
        """``(sysid, code, is_builtin)`` of every effective role, in one query per request."""
        if self._role_rows is None:
            self._role_rows = tuple(self.roles().order_by("sysid").values_list("sysid", "code", "is_builtin"))
        return self._role_rows

    def builtin_codes(self) -> frozenset[str]:
        return frozenset(code for _sysid, code, builtin in self.role_rows() if builtin)

    def is_admin(self) -> bool:
        if self._admin is None:
            self._admin = "organization_admin" in self.builtin_codes()
        return self._admin

    def held(self) -> dict[tuple[str, str], UUID]:
        """Every table permission of the roles, as ``(model_label, action)`` and the table's key (#1221).

        One query per request answers every table and action. It counts what ``table_definition``
        and a permission on that table count: the table is available and not deleted and, should
        a label have more than one such table, it is the first by key.
        """
        from skeleton.system.models import TableDefinition

        from .models import TablePermission

        if self._held is None:
            earlier = TableDefinition.objects.filter(
                model_label=OuterRef("table__model_label"), available=True, pk__lt=OuterRef("table_id")
            )
            rows = (
                TablePermission.objects.filter(
                    role__in=self.roles(), table__available=True, table__deleted_at__isnull=True
                )
                .filter(~Exists(earlier))
                .values_list("table__model_label", "action", "table_id")
            )
            self._held = {(label, action): table for label, action, table in rows if label is not None}
        return self._held

    def permits(self, model: type[Model], action: str) -> bool:
        """Whether a role of the actor holds ``action`` on the model's table: no permission, no access."""
        return (model._meta.label_lower, action) in self.held()

    def table_pairs(self) -> frozenset[tuple[str, str]]:
        """``(model_label, action)`` the roles hold on available tables, before token scopes.

        The decisions of ``permits`` for every table, from the same read.
        """
        if self._pairs is None:
            self._pairs = frozenset(pair for pair in self.held() if pair[1] in ACTIONS)
        return self._pairs

    def table(self, model: type[Model]) -> UUID | None:
        """The key of the model's table in the catalog; ``None`` when it is unavailable or deleted.

        Known from the permissions the actor holds on it; a table without any is looked up once.
        """
        label = model._meta.label_lower
        if label not in self._tables:
            held = next((table for (name, _action), table in self.held().items() if name == label), None)
            if held is None:
                definition = table_definition(model)
                held = None if definition is None else definition.pk
            self._tables[label] = held
        return self._tables[label]


def group_ids(user: User) -> QuerySet[Any, UUID]:
    if external():
        from .models import GroupMember

        return GroupMember.objects.none().values_list("group_id", flat=True)
    return _subject(user).group_ids()


def effective_roles(user: User) -> QuerySet[Role]:
    if external():
        from .models import Role

        return Role.objects.none()
    return _subject(user).roles()


def builtin_role_codes(user: User) -> frozenset[str]:
    """Codes of the actor's builtin roles in the tenant, from the request's memo; empty without membership."""
    if external():
        return frozenset()
    try:
        return _subject(user).builtin_codes()
    except PermissionDenied:
        return frozenset()


def is_organization_admin(user: User) -> bool:
    if external():
        return False
    try:
        return _subject(user).is_admin()
    except PermissionDenied:
        return False


def table_definition(model: type[Model]) -> TableDefinition | None:
    from skeleton.system.models import TableDefinition

    return TableDefinition.objects.filter(model_label=model._meta.label_lower, available=True).first()


def credential_scopes() -> frozenset[str] | None:
    """Scopes of the API token of this request, or ``None`` for a session (#46)."""
    from skeleton.tenancy.context import current_context

    return current_context().credential_scopes


def require_credential_scope(scope: str) -> None:
    """A token must carry ``scope``; a session passes. The only other place scopes apply."""
    scopes = credential_scopes()
    if scopes is not None and scope not in scopes:
        raise PermissionDenied("Token scope required.")


def has_table_permission(model: type[Model], *, user: User, action: str) -> bool:
    if external():
        return False

    if action not in ACTIONS or not _scope_allows(model, action):
        return False
    return _permits(_subject(user), model, action)


def _scope_allows(model: type[Model], action: str) -> bool:
    # The single point where a token scope applies: it narrows the role, never widens it.
    scopes = credential_scopes()
    return scopes is None or f"{model._meta.label_lower}:{action}" in scopes


def _permits(subject: _Subject, model: type[Model], action: str) -> bool:
    return subject.permits(model, action)


def table_permissions(user: User) -> frozenset[tuple[str, str]]:
    """``(model_label, action)`` pairs the user's roles hold in the tenant.

    The batch form of ``has_table_permission`` for menus: the same roles, catalog
    availability and token scopes, from the reads the request's decisions share (#1221).
    Without an active membership the set is empty.
    """
    if external():
        return frozenset()
    try:
        pairs = _subject(user).table_pairs()
    except PermissionDenied:
        return frozenset()
    scopes = credential_scopes()
    if scopes is not None:
        pairs = frozenset(pair for pair in pairs if f"{pair[0]}:{pair[1]}" in scopes)
    return pairs


def _grant_ids(model: type[Model], user: User, action: str) -> QuerySet[Any, UUID]:
    return _grants(_subject(user), model, action)


def _grants(subject: _Subject, model: type[Model], action: str) -> QuerySet[Any, UUID]:
    from .models import RecordGrant

    return (
        RecordGrant.objects.filter(table=subject.table(model), action=action)
        .filter(Q(membership=subject.membership) | Q(group_id__in=subject.group_ids()) | Q(role__in=subject.roles()))
        .values_list("record_sysid", flat=True)
    )


def _admin_reads(model: type[Model]) -> bool:
    """Whether ``organization_admin`` keeps its read shortcut on ``model`` (#1083)."""
    return bool(getattr(get_spec(model._meta.label_lower), "admin_reads", True))


def _authorized[RecordT: SecuredRecord](
    model: type[RecordT], subject: _Subject, action: str, include_deleted: bool
) -> QuerySet[RecordT]:
    """The visibility rule over an already permitted table (one place for the rule)."""
    queryset = model.objects.with_deleted() if include_deleted else model.objects.all()
    if subject.is_admin() and (action != "read" or _admin_reads(model)):
        return queryset
    visibility = Q(owner_id=subject.user.pk)
    if action == "read":
        visibility |= Q(visibility="organization") | Q(visibility="group", owning_group_id__in=subject.group_ids())
    if action in ("read", "update", "delete"):
        visibility |= Q(sysid__in=_grants(subject, model, action))
    return queryset.filter(visibility)


def authorized_queryset[RecordT: SecuredRecord](
    model: type[RecordT], *, user: User, action: str = "read", include_deleted: bool = False
) -> QuerySet[RecordT]:
    refuse_external()
    get_spec(model._meta.label_lower)  # An unregistered table raises KeyError, as before.
    route = access_route(model)
    if route is None:
        raise PermissionDenied("This table is not a business resource.")
    from skeleton.system.applications import require_application_enabled

    require_application_enabled(model._meta.app_label)
    if include_deleted and action != "restore":
        # Reading a tombstone also requires the restore authorization (docs/access-control.md, #229).
        raise PermissionDenied("Deleted records require the restore action.")
    if route.path:
        return _derived(route, user=user, action=action, include_deleted=include_deleted)
    if action not in ACTIONS or not _scope_allows(model, action):
        raise PermissionDenied("Table permission required.")
    subject = _subject(user)
    if not _permits(subject, model, action):
        raise PermissionDenied("Table permission required.")
    # The checks above run on every call; the queryset is built once per subject (#1343).
    return subject.queryset(
        ("", model._meta.label_lower, action, include_deleted),
        lambda: _authorized(model, subject, action, include_deleted),
    )


def _derived(route: AccessRoute, *, user: User, action: str, include_deleted: bool) -> QuerySet[Any]:
    """Rows of a derived table whose anchor the user may act on with the mapped action (#561).

    The anchor's table permission, token scope, grants and visibility decide; the anchor and every
    intermediate link must be alive, even for ``restore`` (restore the parent first).

    The anchor's queryset comes from the subject's memo, so the derived tables of one container
    share it, and the derived queryset is built once per subject as well (#1343).
    """
    mapped = DERIVED_ACTION_MAP.get(action)
    if mapped is None:
        raise PermissionDenied("Access to this table is managed on its parent.")
    anchors = authorized_queryset(route.anchor, user=user, action=mapped)  # Checks the anchor on every call.

    def build() -> QuerySet[Any]:
        rows = route.model.objects.with_deleted() if include_deleted else route.model.objects.all()
        rows = rows.filter(**{f"{route.path}__in": anchors.values("sysid")})
        for link in route.links:
            rows = rows.filter(**{f"{link}__deleted_at__isnull": True})
        return rows

    return _subject(user).queryset((_DERIVED, route.model._meta.label_lower, action, include_deleted), build)


def require_parent_action(model: type[Model], parent: Any, *, user: User, action: str = "create") -> Any:
    """Authorize an action on a new row of the derived ``model`` under ``parent`` (#561).

    Creating a child needs the write action on its anchor: ``parent`` must be the record that the
    ``access_parent`` foreign key of ``model`` points to, and the user must be able to update it
    (through its own anchor when ``parent`` is itself derived). Returns ``parent``.
    """
    refuse_external()
    route = access_route(model)
    if route is None or not route.path:
        raise PermissionDenied("This table is not a derived table.")
    mapped = DERIVED_ACTION_MAP.get(action)
    if mapped is None:
        raise PermissionDenied("Access to this table is managed on its parent.")
    field = model._meta.get_field(get_spec(model._meta.label_lower).access_parent)
    if type(parent) is not field.related_model:
        raise PermissionDenied("The parent is not the access parent of this table.")
    from skeleton.system.applications import require_application_enabled

    require_application_enabled(model._meta.app_label)
    # ``type(parent) is ...`` narrows to Model; the parent is a record of an authorizable table.
    return require_record_action(cast(Any, parent), user=user, action=mapped)


def require_record_action[RecordT: SecuredRecord](record: RecordT, *, user: User, action: str) -> RecordT:
    refuse_external()
    if record.deleted_at is not None and action != "restore":
        raise PermissionDenied("Deleted records require the restore action.")
    if (
        not authorized_queryset(type(record), user=user, action=action, include_deleted=record.deleted_at is not None)
        .filter(sysid=record.pk)
        .exists()
    ):
        raise PermissionDenied("Record permission required.")
    return record


def users_who_can_read(record: Any, user_ids: Iterable[UUID]) -> set[UUID]:
    """The subset of ``user_ids`` for whom ``require_record_action(record, user=..., action="read")`` passes.

    The same layers as ``authorized_queryset``, decided in memory from a fixed number of
    ``IN`` queries per call, never one authorization per person (#296): active membership of
    an active user, effective roles (direct and through live groups), the table's read
    permission, then the organization administrator, the owner, the visibility and the read
    grants. Requires a tenant context; an unexposed table, a disabled app, a token without
    the table's read scope or a deleted record give the empty set. A row of a derived table
    answers as its live anchor does, and empty when a link or the anchor has a tombstone (#561).
    Never raises ``PermissionDenied``.
    """
    from skeleton.common.models import SecuredRecord
    from skeleton.system.applications import require_application_enabled
    from skeleton.tenancy.models import Membership

    from .models import GroupMember, GroupRole, MemberRole, RecordGrant, Role, TablePermission

    refuse_external()
    tenant_id = current_context().organization_id
    if tenant_id is None:
        raise MissingTenantContext("Authorization requires a tenant context.")
    wanted = set(user_ids)
    model = type(record)
    if not wanted or record.deleted_at is not None or getattr(record, "organization_id", None) != tenant_id:
        return set()
    route = access_route(model)
    if route is None:
        return set()
    if route.path:
        # A derived row is read by whoever reads its live anchor (#561).
        anchor = anchor_record(record)
        return set() if anchor is None else users_who_can_read(anchor, wanted)
    if not issubclass(model, SecuredRecord) or not _scope_allows(model, "read"):
        return set()
    try:
        require_application_enabled(model._meta.app_label)
    except PermissionDenied:  # ApplicationUnavailable included.
        return set()
    table = table_definition(model)
    if table is None:
        return set()
    owners = dict(
        Membership.objects.filter(
            user_id__in=wanted,
            is_active=True,
            organization__is_active=True,
            organization__deleted_at__isnull=True,
            user__is_active=True,
            user__deleted_at__isnull=True,
        ).values_list("pk", "user_id")
    )
    if not owners:
        return set()
    groups: dict[UUID, set[UUID]] = {membership: set() for membership in owners}
    for membership, group in GroupMember.objects.filter(
        membership_id__in=owners, group__deleted_at__isnull=True
    ).values_list("membership_id", "group_id"):
        groups[membership].add(group)
    roles: dict[UUID, set[UUID]] = {membership: set() for membership in owners}
    for membership, role in MemberRole.objects.filter(
        membership_id__in=owners, role__deleted_at__isnull=True
    ).values_list("membership_id", "role_id"):
        roles[membership].add(role)
    every_group = set().union(*groups.values())
    by_group: dict[UUID, set[UUID]] = {}
    for group, role in GroupRole.objects.filter(group_id__in=every_group, role__deleted_at__isnull=True).values_list(
        "group_id", "role_id"
    ):
        by_group.setdefault(group, set()).add(role)
    for membership, member_groups in groups.items():
        for group in member_groups:
            roles[membership] |= by_group.get(group, set())
    every_role = set().union(*roles.values())
    role_rows = list(Role.objects.filter(pk__in=every_role).values_list("pk", "code", "is_builtin"))
    live_roles = {pk for pk, _, _ in role_rows}
    readers = set(
        TablePermission.objects.filter(table=table, role_id__in=live_roles, action="read").values_list(
            "role_id", flat=True
        )
    )
    admins = {pk for pk, code, is_builtin in role_rows if is_builtin and code == "organization_admin"}
    admin_reads = _admin_reads(model)
    grants = list(
        RecordGrant.objects.filter(table=table, action="read", record_sysid=record.pk).values_list(
            "membership_id", "group_id", "role_id"
        )
    )
    allowed = set()
    for membership, user_id in owners.items():
        effective = roles[membership] & live_roles
        if not effective & readers:
            continue  # TablePermission is required before anything else.
        member_groups = groups[membership]
        if (
            (admin_reads and (effective & admins))
            or record.owner_id == user_id
            or record.visibility == "organization"
            or (record.visibility == "group" and record.owning_group_id in member_groups)
            or any(
                grant_membership == membership or grant_group in member_groups or grant_role in effective
                for grant_membership, grant_group, grant_role in grants
            )
        ):
            allowed.add(user_id)
    return allowed


def authorized_audit_queryset(user: User) -> QuerySet[AuditEvent]:
    from skeleton.audit.models import AuditEvent
    from skeleton.system.registry import all_specs

    refuse_external()
    organization_id = current_context().organization_id
    if organization_id is None:
        from skeleton.accounts.platform import AUDIT_READ, has_platform_capability

        if is_platform_admin(user) or has_platform_capability(user, AUDIT_READ):
            return AuditEvent.objects.filter(organization_id__isnull=True)
        raise PermissionDenied("Platform access required.")
    from skeleton.common.models import SecuredRecord
    from skeleton.system.applications import require_application_enabled

    from .models import TablePermission

    subject = _subject(user)
    events = AuditEvent.objects.filter(organization_id=organization_id)
    if subject.is_admin():
        # Containers with admin_reads=False (and their derived tables) still require read access (#1083).
        restricted_anchors = {spec.model for spec in all_specs() if not getattr(spec, "admin_reads", True)}
        if not restricted_anchors:
            return events
        excluded = Q()
        for spec in all_specs():
            model = spec.model
            route = access_route(model)
            if route is None or route.anchor not in restricted_anchors:
                continue
            anchors = _authorized(route.anchor, subject, "read", False).values("sysid")
            if route.path:
                visible = (
                    model.objects.with_deleted()
                    .filter(**{f"{route.path}__in": anchors})
                    .values_list("sysid", flat=True)
                )
            else:
                visible = anchors
            excluded |= Q(model_label=model._meta.label_lower) & ~Q(record_sysid__in=visible)
        return events.exclude(excluded) if excluded else events
    # The actor's audit/read/restore permissions in one query, decided in memory per table (#227).
    permitted = set(
        TablePermission.objects.filter(
            role__in=subject.roles(),
            action__in=("audit", "read", "restore"),
            table__available=True,
            table__deleted_at__isnull=True,
        ).values_list("table__model_label", "action")
    )

    def allows(model: type[Model], action: str) -> bool:
        return (model._meta.label_lower, action) in permitted and _scope_allows(model, action)

    allowed = Q(pk__in=[])
    for spec in all_specs():
        model = spec.model
        route = access_route(model)
        if route is not None and route.path:
            # A derived row (#564): audit on the anchor table and read on its anchor record.
            # Tombstones of derived rows or rows under deleted intermediates also require restore on the anchor.
            anchor = route.anchor
            if not allows(anchor, "audit") or not allows(anchor, "read"):
                continue
            try:
                require_application_enabled(model._meta.app_label)
            except PermissionDenied:
                continue
            anchors = _authorized(anchor, subject, "read", False).values("sysid")
            if allows(anchor, "restore"):
                rows = (
                    model.objects.with_deleted()
                    .filter(**{f"{route.path}__in": anchors})
                    .values_list("sysid", flat=True)
                )
            else:
                live_links = {f"{link}__deleted_at__isnull": True for link in route.links}
                rows = model.objects.filter(**{f"{route.path}__in": anchors}, **live_links).values_list(
                    "sysid", flat=True
                )
            allowed |= Q(model_label=model._meta.label_lower, record_sysid__in=rows)
            continue
        if not spec.expose_api or not issubclass(model, SecuredRecord) or not allows(model, "audit"):
            continue
        try:
            require_application_enabled(model._meta.app_label)
        except PermissionDenied:
            continue  # A disabled app hides only its own tables.
        if not allows(model, "read"):
            continue
        label = model._meta.label_lower
        live = _authorized(model, subject, "read", False).values_list("sysid", flat=True)
        condition = Q(model_label=label, record_sysid__in=live)
        if allows(model, "restore"):
            restored = _authorized(model, subject, "restore", True).filter(deleted_at__isnull=False)
            condition |= Q(model_label=label, record_sysid__in=restored.values_list("sysid", flat=True))
        allowed |= condition
    return events.filter(allowed)
