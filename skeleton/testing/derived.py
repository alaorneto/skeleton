"""Contract of a derived table of an app (#566): access decided by the anchor, proved on the runtime role.

A derived table declares ``TableSpec.access_parent`` and is authorized through the exposed
``SecuredRecord`` at the end of the chain, its anchor (docs/access-control.md, "Tabelas
derivadas"). ``assert_derived_access_contract`` proves, collecting every problem at once:

- without a grant on a private anchor, the child is invisible;
- a read grant on the anchor reads the child and never writes it;
- an update grant on the anchor writes the child;
- a child of another organization is invisible;
- a child whose anchor has a tombstone is invisible, even for ``restore``;
- without the table permission of the anchor, the child is refused, even to the anchor's owner;
- with the app disabled, the child is refused;
- ``manage_access`` on the child is always refused.

``grant_anchor`` and ``create_group`` prepare grants and groups through the core access services,
as an administrator would, so the tests of an app never import ``skeleton.access.models``. Tests
only; use them inside the isolated test database fixture of the project.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any
from uuid import UUID

from .people import make_group
from .service_api import ServiceScenario, acting_as

__all__ = [
    "assert_admin_read_restricted_contract",
    "assert_derived_access_contract",
    "create_group",
    "grant_anchor",
]


def _side(scenario: ServiceScenario, organization_id: Any) -> tuple[Any, Any]:
    """The organization of the scenario with that id and its administrator."""
    if organization_id == scenario.a.pk:
        return scenario.a, scenario.admin_a
    if organization_id == scenario.b.pk:
        return scenario.b, scenario.admin_b
    raise ValueError("The record belongs to neither organization of the scenario.")


def grant_anchor(
    scenario: ServiceScenario, anchor: Any, *, action: str, user: Any | None = None, group: UUID | None = None
) -> None:
    """Share ``action`` (read, update or delete) on ``anchor`` with a person or a group.

    Goes through ``AccessService.grant_record_access`` as the administrator of the anchor's
    organization: the same path and audit as the access management pages.
    """
    from skeleton.service_api.access import AccessService

    if (user is None) == (group is None):
        raise TypeError("Pass exactly one of user or group.")
    organization, admin = _side(scenario, anchor.organization_id)
    with acting_as(admin, organization) as actor:
        AccessService().grant_record_access(
            actor=actor,
            table_key=type(anchor)._meta.label_lower,
            record_id=anchor.pk,
            action=action,
            group_id=group,
            membership_user_id=getattr(user, "pk", user),
        )


def create_group(
    scenario: ServiceScenario, name: str, members: Iterable[Any], *, organization: Any | None = None
) -> UUID:
    """Create a group in organization A (or ``organization``) with ``members``; return its sysid.

    The group is created by the organization's administrator, through ``skeleton.testing.people.make_group``.
    """
    organization, admin = _side(scenario, (organization or scenario.a).pk)
    return make_group(organization=organization, admin=admin, name=name, members=members).pk


def _tombstone(record: Any) -> None:
    """Mark a parent deleted although live children reference it, as only SQL can (a defensive invariant)."""
    from django.db import connection

    from skeleton.tenancy.context import system_context

    table = connection.ops.quote_name(type(record)._meta.db_table)
    with system_context(reason="fixture:derived-contract-tombstone", organization_id=record.organization_id):
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE skeleton.{table} SET deleted_at = now(), revision = revision + 1 WHERE sysid = %s",  # noqa: S608 - quoted identifier
                [record.pk],
            )


def assert_derived_access_contract(
    *,
    child_model: Any,
    make_anchor: Callable[..., Any],
    make_child: Callable[[Any], Any],
    scenario: ServiceScenario,
) -> None:
    """Fail with every problem of the derived access contract of ``child_model`` at once.

    ``scenario`` comes from ``build_service_scenario`` (of the child or of its anchor table): its
    ``member`` holds every table action on the anchor table. ``make_anchor(organization=..., owner=...)``
    creates an anchor record with ``visibility="private"`` and returns it; ``make_child(anchor)``
    creates a row of ``child_model`` under that anchor (creating the intermediate rows of a longer
    chain) and returns it. Both run in a fixture system context of the anchor's organization.
    """
    from django.core.exceptions import PermissionDenied

    from skeleton.access.derivation import is_derived
    from skeleton.access.policies import authorized_queryset, require_record_action
    from skeleton.tenancy.context import system_context

    problems: list[str] = []
    if not is_derived(child_model):
        raise AssertionError(f"{child_model._meta.label} is not a valid derived table (see the E042 check).")

    def made(organization: Any, owner: Any) -> tuple[Any, Any]:
        with system_context(reason="fixture:derived-contract", organization_id=organization.pk):
            anchor = make_anchor(organization=organization, owner=owner)
            if getattr(anchor, "visibility", None) != "private":
                raise AssertionError("make_anchor must create an anchor with visibility='private'.")
            return anchor, make_child(anchor)

    def visible(user: Any, organization: Any, child: Any, action: str, **options: Any) -> bool | None:
        """Whether the child is in the user's rows; ``None`` when the whole table is refused."""
        with acting_as(user, organization):
            try:
                rows = authorized_queryset(child_model, user=user, action=action, **options)
                return rows.filter(pk=child.pk).exists()
            except PermissionDenied:
                return None

    member, a = scenario.member, scenario.a
    _private_anchor, hidden = made(a, scenario.admin_a)
    if visible(member, a, hidden, "read"):
        problems.append("Without a grant on a private anchor, the child is visible.")
    read_anchor, readable = made(a, scenario.admin_a)
    grant_anchor(scenario, read_anchor, user=member, action="read")
    if not visible(member, a, readable, "read"):
        problems.append("A read grant on the anchor does not read the child.")
    if visible(member, a, readable, "update"):
        problems.append("A read grant on the anchor writes the child.")
    write_anchor, writable = made(a, scenario.admin_a)
    grant_anchor(scenario, write_anchor, user=member, action="read")
    grant_anchor(scenario, write_anchor, user=member, action="update")
    if not visible(member, a, writable, "update"):
        problems.append("An update grant on the anchor does not write the child.")
    else:
        with acting_as(member, a):
            try:
                require_record_action(writable, user=member, action="update")
            except PermissionDenied:
                problems.append("require_record_action refuses the child that authorized_queryset allows.")
    _foreign_anchor, foreign = made(scenario.b, member)
    if visible(member, a, foreign, "read"):
        problems.append("A child of another organization is visible.")
    gone_anchor, orphan = made(a, member)
    if not visible(member, a, orphan, "read"):
        problems.append("The child of an anchor the member owns is not visible.")
    _tombstone(gone_anchor)
    if visible(member, a, orphan, "read") or visible(member, a, orphan, "restore", include_deleted=True):
        problems.append("The child of an anchor with a tombstone is visible.")
    _owned_anchor, owned = made(a, scenario.denied)
    if visible(scenario.denied, a, owned, "read") is not None:
        problems.append("Without the table permission of the anchor, the child is not refused (even to its owner).")
    with scenario.application_disabled():
        if visible(member, a, writable, "read") is not None:
            problems.append("With the app disabled, the child is not refused.")
    if visible(scenario.admin_a, a, writable, "manage_access") is not None:
        problems.append("manage_access on the child is not refused.")
    if problems:
        raise AssertionError(
            f"{child_model._meta.label} violates the derived access contract:\n- " + "\n- ".join(problems)
        )


def assert_admin_read_restricted_contract(
    *,
    anchor_model: Any,
    make_anchor: Callable[..., Any],
    scenario: ServiceScenario,
    child_model: Any | None = None,
    make_child: Callable[[Any], Any] | None = None,
) -> None:
    """Prove ``TableSpec.admin_reads=False`` on ``anchor_model`` (and an optional derived child, #1083).

    Collects every violation at once on the PostgreSQL runtime role:
    - the spec declares ``admin_reads=False``;
    - an administrator without a record grant does not read a private anchor owned by someone else,
      nor a derived child under it, nor appears in ``users_who_can_read``;
    - the administrator still manages access on the anchor (``manage_access`` and
      ``AccessService.grant_record_access`` / ``record_grants`` / ``revoke_record_access``);
    - after receiving a read grant, the administrator reads both the anchor and the child;
    - after revoking the grant, reading is refused again.
    """
    from django.core.exceptions import PermissionDenied

    from skeleton.access.policies import authorized_queryset, users_who_can_read
    from skeleton.service_api.access import AccessService
    from skeleton.system.registry import get_spec
    from skeleton.tenancy.context import system_context

    if (child_model is None) != (make_child is None):
        raise TypeError("Pass both child_model and make_child, or neither.")
    spec = get_spec(anchor_model._meta.label_lower)
    if getattr(spec, "admin_reads", True) is not False:
        raise AssertionError(f"{anchor_model._meta.label}: TableSpec must declare admin_reads=False.")

    problems: list[str] = []
    with system_context(reason="fixture:admin-read-restricted", organization_id=scenario.a.pk):
        anchor = make_anchor(organization=scenario.a, owner=scenario.member)
        if getattr(anchor, "visibility", None) != "private":
            raise AssertionError("make_anchor must create an anchor with visibility='private'.")
        child = make_child(anchor) if make_child is not None else None

    def reads(model: Any, record: Any) -> bool:
        with acting_as(scenario.admin_a, scenario.a):
            try:
                return authorized_queryset(model, user=scenario.admin_a, action="read").filter(pk=record.pk).exists()
            except PermissionDenied:
                return False

    if reads(anchor_model, anchor):
        problems.append("Administrator without a grant reads the private anchor.")
    if child is not None and reads(child_model, child):
        problems.append("Administrator without a grant reads a derived child of the private anchor.")
    with acting_as(scenario.member, scenario.a):
        if scenario.admin_a.pk in users_who_can_read(anchor, [scenario.admin_a.pk]):
            problems.append("users_who_can_read includes the ungranted administrator for the anchor.")
        if child is not None and scenario.admin_a.pk in users_who_can_read(child, [scenario.admin_a.pk]):
            problems.append("users_who_can_read includes the ungranted administrator for the derived child.")

    table_key = anchor_model._meta.label_lower
    access_service = AccessService()
    with acting_as(scenario.admin_a, scenario.a) as admin:
        if not authorized_queryset(anchor_model, user=admin, action="manage_access").filter(pk=anchor.pk).exists():
            problems.append("Administrator cannot manage_access on the restricted anchor.")
        try:
            access_service.grant_record_access(
                actor=admin,
                table_key=table_key,
                record_id=anchor.pk,
                action="read",
                membership_user_id=admin.pk,
            )
            grants = access_service.record_grants(actor=admin, table_key=table_key, record_id=anchor.pk)
            if not any(g.membership_user_id == admin.pk and g.action == "read" for g in grants):
                problems.append("record_grants did not return the grant created by the administrator.")
        except Exception as exc:  # noqa: BLE001 - collect every contract violation at once
            problems.append(f"Administrator could not grant/list access on the anchor: {exc}.")

    if not reads(anchor_model, anchor):
        problems.append("Administrator with a read grant still cannot read the anchor.")
    if child is not None and not reads(child_model, child):
        problems.append("Administrator with a read grant still cannot read the derived child.")

    with acting_as(scenario.admin_a, scenario.a) as admin:
        try:
            access_service.revoke_record_access(
                actor=admin,
                table_key=table_key,
                record_id=anchor.pk,
                action="read",
                membership_user_id=admin.pk,
            )
        except Exception as exc:  # noqa: BLE001 - collect every contract violation at once
            problems.append(f"Administrator could not revoke the grant on the anchor: {exc}.")

    if reads(anchor_model, anchor):
        problems.append("Administrator still reads the anchor after the read grant was revoked.")
    if child is not None and reads(child_model, child):
        problems.append("Administrator still reads the derived child after the read grant was revoked.")

    if problems:
        raise AssertionError(
            f"{anchor_model._meta.label} violates the admin_reads=False contract:\n- " + "\n- ".join(problems)
        )
