"""Table permissions read once per request (#1221) decide what one query per table and action decided.

Runs on PostgreSQL with the runtime role. The old rule is written here as it was: the table is
the first available, not deleted definition of the model's label, and a live permission of a
role of the actor names that table and the action.
"""

from uuid import UUID, uuid4

import pytest
from django.apps import apps
from django.db import connection, models
from django.db.models import F
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from skeleton.access.models import AccessGroup, GroupMember, MemberRole, Role, TablePermission
from skeleton.access.policies import (
    ACTIONS,
    active_membership,
    effective_roles,
    has_table_permission,
    is_organization_admin,
    table_definition,
    table_permissions,
)
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.system.models import TableDefinition
from skeleton.tenancy.context import request_context, system_context, tenant_context
from skeleton.tenancy.models import Membership

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Table-load-Password-2026!"
HELD = ((AccessGroup, "read"), (AccessGroup, "update"), (Role, "read"), (GroupMember, "delete"))
MODELS = [
    model for label in ("sk_access", "sk_tenancy", "sk_system") for model in apps.get_app_config(label).get_models()
]


def _definition(model):
    return TableDefinition.objects.get(model_label=model._meta.label_lower, available=True)


def _member(owner, organization, email, held=HELD):
    with system_context(reason="test:table-load-identity"):
        user = create_identity(email=email, password=PASSWORD)
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:table-load-setup"):
        membership = Membership.objects.create(organization=organization, user=user)
        role = Role.objects.create(organization=organization, code=email.split("@")[0], name="Reader")
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
        for model, action in held:
            TablePermission.objects.create(
                organization=organization, role=role, table=_definition(model), action=action
            )
    return user


@pytest.fixture
def world():
    owner, organization = bootstrap_identity(
        email="table-load@example.test", organization="table-load", name="Table load", password=PASSWORD
    )
    member = _member(owner, organization, "table-load-member@example.test")
    bare = _member(owner, organization, "table-load-bare@example.test", held=())
    return owner, organization, member, bare


def _request(user, organization):
    """A new request of ``user`` in ``organization``: its own memo, as the middleware opens it."""
    return (
        request_context(actor=user, request_id=uuid4(), source="test:table-load"),
        tenant_context(organization_id=organization.pk, actor=user, source="test:table-load"),
    )


def _old_decision(user, model, action):
    table = table_definition(model)
    return (
        table is not None
        and TablePermission.objects.filter(table=table, role__in=effective_roles(user), action=action).exists()
    )


def _decisions(user, organization, decide, models_=MODELS):
    outer, inner = _request(user, organization)
    with outer, inner:
        return {
            (model._meta.label_lower, action)
            for model in models_
            for action in sorted(ACTIONS)
            if decide(user, model, action)
        }


def _new_decision(user, model, action):
    return has_table_permission(model, user=user, action=action)


def _pairs(user, organization):
    outer, inner = _request(user, organization)
    with outer, inner:
        return table_permissions(user)


def test_every_decision_is_the_one_a_query_per_table_and_action_gave(world, subtests):
    owner, organization, member, bare = world
    labels = {model._meta.label_lower for model in MODELS}
    for name, user in (("administrator", owner), ("member with a role", member), ("member without permissions", bare)):
        with subtests.test(name):
            old = _decisions(user, organization, _old_decision)
            assert _decisions(user, organization, _new_decision) == old
            # The menus read the same decisions.
            assert {pair for pair in _pairs(user, organization) if pair[0] in labels} == old
    assert _decisions(member, organization, _new_decision) == {
        (model._meta.label_lower, action) for model, action in HELD
    }
    assert _decisions(bare, organization, _new_decision) == set() and _pairs(bare, organization) == frozenset()
    with subtests.test("the tables the administrator holds"):
        outer, inner = _request(owner, organization)
        with outer, inner:
            held = set(
                TablePermission.objects.filter(role__in=effective_roles(owner), table__available=True).values_list(
                    "table__model_label", "action"
                )
            )
        print(f"the administrator holds {len(held)} table permissions")
        tables = [apps.get_model(label) for label in sorted({label for label, _action in held})]
        assert _decisions(owner, organization, _new_decision, tables) == held
        assert _decisions(owner, organization, _old_decision, tables) == held
        assert _pairs(owner, organization) == held


def test_an_unavailable_table_and_a_deleted_table_keep_denying(world, subtests):
    _owner, organization, member, _bare = world
    pair = (AccessGroup._meta.label_lower, "read")
    table = _definition(AccessGroup)
    assert pair in _decisions(member, organization, _new_decision, [AccessGroup]) and pair in _pairs(
        member, organization
    )

    def write(**values):
        with system_context(reason="test:table-load-catalog"):
            # The table still has live permissions: written below the model, as the catalog owner could.
            models.QuerySet.update(
                TableDefinition.all_objects.filter(pk=table.pk), revision=F("revision") + 1, **values
            )

    with subtests.test("unavailable"):
        write(available=False)
        try:
            assert _decisions(member, organization, _new_decision, [AccessGroup]) == set()
            assert _decisions(member, organization, _old_decision, [AccessGroup]) == set()
            assert pair not in _pairs(member, organization)
        finally:
            write(available=True)
    with subtests.test("deleted"):
        write(deleted_at=timezone.now())
        try:
            assert _decisions(member, organization, _new_decision, [AccessGroup]) == set()
            assert _decisions(member, organization, _old_decision, [AccessGroup]) == set()
            assert pair not in _pairs(member, organization)
        finally:
            write(deleted_at=None)
    assert pair in _decisions(member, organization, _new_decision, [AccessGroup])


def test_a_second_table_of_the_same_label_counts_only_when_it_is_the_first(world, subtests):
    owner, organization, member, _bare = world
    original = _definition(AccessGroup)
    label = AccessGroup._meta.label_lower

    def twin(key, name):
        with system_context(reason="test:table-load-twin"):
            row = TableDefinition(
                sysid=key,
                database_alias=original.database_alias,
                schema_name=original.schema_name,
                db_table=name,
                model_label=label,
                label="Twin",
                origin=original.origin,
                scope=original.scope,
            )
            row.save()
        return row

    def grant(table, action):
        with tenant_context(organization_id=organization.pk, actor=owner, source="test:table-load-twin"):
            role = Role.objects.get(code="table-load-member")
            TablePermission.objects.create(organization=organization, role=role, table=table, action=action)

    def same():
        old = _decisions(member, organization, _old_decision, [AccessGroup])
        assert _decisions(member, organization, _new_decision, [AccessGroup]) == old
        return old

    with subtests.test("a later table of the label is ignored"):
        later = twin(UUID(int=2**128 - 1), "test_twin_later")
        grant(later, "delete")
        assert same() == {(label, "read"), (label, "update")}
        assert (label, "delete") not in _pairs(member, organization)
    with subtests.test("an earlier table of the label takes over"):
        earlier = twin(UUID(int=1), "test_twin_earlier")
        grant(earlier, "restore")
        assert same() == {(label, "restore")}
        assert {pair for pair in _pairs(member, organization) if pair[0] == label} == {(label, "restore")}


def test_a_change_of_permission_in_the_request_applies_to_the_next_decision(world):
    owner, organization, member, _bare = world
    outer, inner = _request(member, organization)
    with outer, inner:
        assert has_table_permission(Role, user=member, action="read")
        assert not has_table_permission(Role, user=member, action="update")
        TablePermission.objects.get(role__code="table-load-member", table=_definition(Role), action="read").delete()
        assert not has_table_permission(Role, user=member, action="read")
        assert (Role._meta.label_lower, "read") not in table_permissions(member)
        TablePermission.objects.create(
            organization=organization,
            role=Role.objects.get(code="table-load-member"),
            table=_definition(Role),
            action="update",
        )
        assert has_table_permission(Role, user=member, action="update")
    # The next request reads once again and keeps the answer.
    assert _decisions(member, organization, _new_decision, [Role]) == {(Role._meta.label_lower, "update")}


def test_a_request_that_decides_no_table_reads_no_permission(world):
    _owner, organization, member, _bare = world
    outer, inner = _request(member, organization)
    with outer, inner, CaptureQueriesContext(connection) as captured:
        assert not is_organization_admin(member)
        assert active_membership(member).organization_id == organization.pk
    read = [query["sql"] for query in captured.captured_queries]
    assert not [sql for sql in read if '"sk_access_tablepermission"' in sql or '"sk_system_tabledefinition"' in sql], (
        read
    )


def test_the_permissions_of_one_organization_decide_nothing_in_another(world):
    owner, organization, member, _bare = world
    other_owner, other = bootstrap_identity(
        email="table-load-b@example.test", organization="table-load-b", name="Other", password=PASSWORD
    )
    with tenant_context(organization_id=other.pk, actor=other_owner, source="test:table-load-b"):
        membership = Membership.objects.create(organization=other, user=member)
        role = Role.objects.create(organization=other, code="other-reader", name="Other reader")
        MemberRole.objects.create(organization=other, membership=membership, role=role)
        TablePermission.objects.create(organization=other, role=role, table=_definition(MemberRole), action="read")
    here = {(model._meta.label_lower, action) for model, action in HELD}
    there = {(MemberRole._meta.label_lower, "read")}
    assert _decisions(member, organization, _new_decision) == here and _pairs(member, organization) == here
    assert _decisions(member, other, _new_decision) == there and _pairs(member, other) == there
    assert _decisions(member, organization, _new_decision) == here
