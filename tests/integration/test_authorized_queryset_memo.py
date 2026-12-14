"""The authorized queryset is built once per request (#1343), and every caller gets a clone.

Runs on PostgreSQL with the runtime role. ``Workspace`` is the exposed anchor, ``WorkItem`` and
``WorkItemLine`` derive from it; the derived tables of one container share the anchor's queryset.
"""

import pytest

from skeleton.access import policies
from skeleton.access.policies import authorized_queryset
from skeleton.testing.service_api import acting_as, build_service_scenario
from tests.integration.derived_support import child, derived_tables

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]


@pytest.fixture
def world(owner_schema_editor):
    with derived_tables(owner_schema_editor) as tables:
        scenario = build_service_scenario(tables.workspace, slug="memo1343")
        admin = scenario.admin_a
        spaces = {
            "own": scenario.create(scenario.a, owner=scenario.member, visibility="private", title="own"),
            "organization": scenario.create(scenario.a, owner=admin, visibility="organization", title="org"),
            "private": scenario.create(scenario.a, owner=admin, visibility="private", title="private"),
        }
        items = {name: child(tables.item, scenario.a, workspace=space, title=name) for name, space in spaces.items()}
        lines = {name: child(tables.line, scenario.a, item=item, text=name) for name, item in items.items()}
        yield tables, scenario, spaces, items, lines


@pytest.fixture
def builds(monkeypatch):
    """Every call of the builder of the visibility rule, as ``(model_label, action, include_deleted)``."""
    calls = []
    build = policies._authorized

    def counting(model, subject, action, include_deleted):
        calls.append((model._meta.label_lower, action, include_deleted))
        return build(model, subject, action, include_deleted)

    monkeypatch.setattr(policies, "_authorized", counting)
    return calls


def sysids(queryset):
    return set(queryset.values_list("sysid", flat=True))


def test_two_equal_calls_build_once_and_each_gets_a_clone(world, builds, subtests):
    tables, scenario, spaces, *_ = world
    member = scenario.member
    with acting_as(member, scenario.a):
        first = authorized_queryset(tables.workspace, user=member)
        second = authorized_queryset(tables.workspace, user=member)
        with subtests.test("built once"):
            assert builds == [(tables.workspace._meta.label_lower, "read", False)]
        with subtests.test("each caller has its own clone"):
            assert first is not second and first.query is not second.query
            assert str(first.query) == str(second.query)
            assert sysids(first) == sysids(second) == {spaces["own"].pk, spaces["organization"].pk}
        with subtests.test("another action or include_deleted is another queryset"):
            authorized_queryset(tables.workspace, user=member, action="update")
            authorized_queryset(tables.workspace, user=member, action="restore", include_deleted=True)
            authorized_queryset(tables.workspace, user=member, action="update")
            assert builds[1:] == [
                (tables.workspace._meta.label_lower, "update", False),
                (tables.workspace._meta.label_lower, "restore", True),
            ]


def test_the_derived_tables_of_a_container_share_its_queryset(world, builds):
    tables, scenario, _spaces, items, lines = world
    member = scenario.member
    with acting_as(member, scenario.a):
        for _ in range(3):
            assert sysids(authorized_queryset(tables.item, user=member)) == {items["own"].pk, items["organization"].pk}
            assert sysids(authorized_queryset(tables.line, user=member)) == {lines["own"].pk, lines["organization"].pk}
            assert sysids(authorized_queryset(tables.workspace, user=member))
    # The anchor's rule is built once for the two derived tables and the anchor itself.
    assert builds == [(tables.workspace._meta.label_lower, "read", False)]


def test_a_grant_or_a_role_given_in_the_request_applies_to_the_next_call(world, subtests):
    from skeleton.access.models import MemberRole, RecordGrant, Role
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    tables, scenario, spaces, items, _lines = world
    member = scenario.member
    with acting_as(member, scenario.a):
        membership = Membership.objects.get(user=member, organization=scenario.a)
        assert spaces["private"].pk not in sysids(authorized_queryset(tables.workspace, user=member))
        assert items["private"].pk not in sysids(authorized_queryset(tables.item, user=member))
        with subtests.test("a record grant"):
            table = TableDefinition.objects.get(model_label=tables.workspace._meta.label_lower)
            RecordGrant(
                organization=scenario.a,
                table=table,
                record_sysid=spaces["private"].pk,
                membership=membership,
                action="read",
            ).save()
            assert spaces["private"].pk in sysids(authorized_queryset(tables.workspace, user=member))
            assert items["private"].pk in sysids(authorized_queryset(tables.item, user=member))
        with subtests.test("a role that changes the rule itself"):
            # The administrator's shortcut is a decision of the subject, not of the SQL: only a new
            # subject, after the write, can give it.
            assert spaces["private"].pk not in sysids(
                authorized_queryset(tables.workspace, user=member, action="update")
            )
            admin = Role.objects.get(code="organization_admin", is_builtin=True)
            MemberRole.objects.create(organization=scenario.a, membership=membership, role=admin)
            assert spaces["private"].pk in sysids(authorized_queryset(tables.workspace, user=member, action="update"))


def test_the_callers_filter_never_reaches_the_next_call(world, subtests):
    tables, scenario, spaces, items, _lines = world
    member = scenario.member
    visible = {spaces["own"].pk, spaces["organization"].pk}
    with acting_as(member, scenario.a):
        narrowed = authorized_queryset(tables.workspace, user=member).filter(title="own")
        assert list(narrowed) == [spaces["own"]]
        derived = authorized_queryset(tables.item, user=member).exclude(title="own")
        assert sysids(derived) == {items["organization"].pk}
        with subtests.test("the next call sees every visible row"):
            assert sysids(authorized_queryset(tables.workspace, user=member)) == visible
            assert sysids(authorized_queryset(tables.item, user=member)) == {items["own"].pk, items["organization"].pk}
        with subtests.test("the memoized querysets are never evaluated"):
            subject = policies._subject(member)
            assert subject._querysets and all(qs._result_cache is None for qs in subject._querysets.values())


def test_the_memo_never_crosses_requests(world, builds):
    tables, scenario, *_ = world
    member = scenario.member
    for _ in range(2):
        with acting_as(member, scenario.a):
            authorized_queryset(tables.workspace, user=member)
    assert len(builds) == 2
