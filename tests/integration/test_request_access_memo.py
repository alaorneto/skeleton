"""Access decided once per request (#1168): reused until the request ends, never across requests.

Runs on PostgreSQL with the runtime role.
"""

from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from skeleton.access.capabilities import MEMBERS_MANAGE, capabilities_for
from skeleton.access.policies import active_membership, is_organization_admin, table_permissions
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.common.db import count_together
from skeleton.tenancy.context import request_cache, request_context, system_context, tenant_context
from skeleton.testing.external import acting_external, external_scenario

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Access-memo-Password-2026!"


@pytest.fixture
def org():
    owner, organization = bootstrap_identity(
        email="memo-owner@example.test", organization="memo", name="Memo", password=PASSWORD
    )
    return owner, organization


def member_with_role(owner, organization, email, code):
    from skeleton.access.models import MemberRole, Role
    from skeleton.tenancy.models import Membership

    with system_context(reason="test:memo-identity"):
        user = create_identity(email=email, password=PASSWORD)
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:memo-role"):
        membership = Membership.objects.create(organization=organization, user=user)
        MemberRole.objects.create(
            organization=organization, membership=membership, role=Role.objects.get(code=code, is_builtin=True)
        )
    return user, membership


def statements(queries, table):
    """Statements whose main ``FROM`` is ``table`` (a subquery on it does not count)."""
    found = []
    for query in queries.captured_queries:
        sql = query["sql"]
        position = sql.find(' FROM "')
        if position >= 0 and sql[position:].startswith(f' FROM "{table}"'):
            found.append(sql)
    return found


def in_request(user, organization):
    """A request of ``user`` in ``organization``, as the middleware opens it."""
    request = request_context(actor=user, request_id=uuid4(), source="test:memo")
    request.__enter__()
    tenant = tenant_context(organization_id=organization.pk, actor=user, source="test:memo")
    tenant.__enter__()

    def close():
        tenant.__exit__(None, None, None)
        request.__exit__(None, None, None)

    return close


def test_every_decision_of_a_request_reads_the_access_once(org):
    owner, organization = org
    close = in_request(owner, organization)
    try:
        with CaptureQueriesContext(connection) as queries:
            for _ in range(3):
                assert MEMBERS_MANAGE in capabilities_for(owner)
                assert is_organization_admin(owner)
                assert active_membership(owner).organization_id == organization.pk
                assert table_permissions(owner)
        # The membership comes from the check at the start of the request (tenant_context).
        assert statements(queries, "sk_tenancy_membership") == []
        assert len(statements(queries, "sk_access_role")) == 1
        assert len(statements(queries, "sk_access_tablepermission")) == 1
    finally:
        close()
    assert request_cache() is None  # Gone with the request.


def test_a_revocation_applies_on_the_next_request(org):
    from skeleton.access.models import MemberRole

    owner, organization = org
    member, membership = member_with_role(owner, organization, "memo-people@example.test", "people_manager")

    def capabilities():
        with tenant_context(organization_id=organization.pk, actor=member, source="test:memo"):
            return capabilities_for(member)

    assert MEMBERS_MANAGE in capabilities()
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:memo-revoke"):
        MemberRole.objects.get(membership=membership).delete()
    assert capabilities() == frozenset()
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:memo-membership"):
        record = type(membership).objects.get(pk=membership.pk)
        record.is_active = False
        record.save(update_fields={"is_active"})
    with pytest.raises(PermissionDenied), tenant_context(organization_id=organization.pk, actor=member, source="t"):
        pass


def test_a_write_to_access_stops_the_reuse_for_the_rest_of_the_request(org, subtests):
    from skeleton.access.models import MemberRole, Role

    owner, organization = org
    member, membership = member_with_role(owner, organization, "memo-write@example.test", "people_manager")
    close = in_request(owner, organization)
    try:
        assert MEMBERS_MANAGE in capabilities_for(member)
        with subtests.test("a revocation in the request applies to the next decision"):
            MemberRole.objects.get(membership=membership).delete()
            assert capabilities_for(member) == frozenset()
        with subtests.test("a grant rolled back by its savepoint is not kept"):
            with transaction.atomic():
                admin = Role.objects.get(code="organization_admin", is_builtin=True)
                MemberRole.objects.create(organization=organization, membership=membership, role=admin)
                assert is_organization_admin(member)
                transaction.set_rollback(True)
            assert not is_organization_admin(member) and capabilities_for(member) == frozenset()
    finally:
        close()


def test_the_memo_never_crosses_organizations():
    owner_a, a = bootstrap_identity(email="memo-a@example.test", organization="memo-a", name="A", password=PASSWORD)
    owner_b, b = bootstrap_identity(email="memo-b@example.test", organization="memo-b", name="B", password=PASSWORD)
    person, _membership = member_with_role(owner_b, b, "memo-both@example.test", "member")
    from skeleton.access.models import MemberRole, Role
    from skeleton.tenancy.models import Membership

    with tenant_context(organization_id=a.pk, actor=owner_a, source="test:memo-a"):
        membership = Membership.objects.create(organization=a, user=person)
        admin = Role.objects.get(code="organization_admin", is_builtin=True)
        MemberRole.objects.create(organization=a, membership=membership, role=admin)
    # One unit of work per organization, as a job does: each its own memo.
    with tenant_context(organization_id=a.pk, actor=person, source="test:memo"):
        assert is_organization_admin(person)
    with tenant_context(organization_id=b.pk, actor=person, source="test:memo"):
        assert not is_organization_admin(person) and capabilities_for(person) == frozenset()
    with tenant_context(organization_id=a.pk, actor=person, source="test:memo"):
        assert is_organization_admin(person)


def test_a_job_unit_of_work_has_its_own_memo(org):
    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="job:test"):
        cache = request_cache()
        assert cache is not None
        capabilities_for(owner)
        assert any(isinstance(key, tuple) and key[0] == "skeleton.access.subject" for key in cache)
    assert request_cache() is None
    with tenant_context(organization_id=organization.pk, actor=owner, source="job:test"):
        assert not any(isinstance(key, tuple) and key[0] == "skeleton.access.subject" for key in request_cache())


def test_the_portal_still_denies_every_member_power():
    scenario = external_scenario("memo-external")
    with tenant_context(organization_id=scenario.a.pk, actor=scenario.dual, source="test:memo"):
        active_membership(scenario.dual)  # A member in the member context.
    with acting_external(scenario.dual, scenario.a):
        assert capabilities_for(scenario.dual) == frozenset()
        assert not is_organization_admin(scenario.dual) and table_permissions(scenario.dual) == frozenset()
        with pytest.raises(PermissionDenied):
            active_membership(scenario.dual)


def test_counts_together_are_the_counts_one_by_one(org):
    from skeleton.access.models import Role
    from skeleton.tenancy.models import Membership

    owner, organization = org
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:memo-count"):
        roles, builtin, memberships = Role.objects.all(), Role.objects.filter(is_builtin=True), Membership.objects.all()
        with CaptureQueriesContext(connection) as queries:
            together = count_together(roles, None, builtin, Role.objects.none(), memberships.filter(pk__in=[]))
        assert len(queries.captured_queries) == 1
        assert together == (roles.count(), 0, builtin.count(), 0, 0)
        with CaptureQueriesContext(connection) as queries:
            assert count_together(None, Role.objects.none()) == (0, 0)
        assert queries.captured_queries == []


def guc(name):
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting(%s, true)", [f"skeleton.{name}"])
        return cursor.fetchone()[0]


def test_a_nested_context_with_the_same_values_sets_nothing(org):
    owner, organization = org
    close = in_request(owner, organization)
    try:
        with CaptureQueriesContext(connection) as queries:
            with tenant_context(organization_id=organization.pk, actor=owner, source="test:memo"):
                assert guc("tenant_id") == str(organization.pk)
            assert guc("tenant_id") == str(organization.pk)
        assert not [query for query in queries.captured_queries if "set_config" in query["sql"]]
        assert not statements(queries, "sk_tenancy_membership")  # Validated at the start of the request.
        with tenant_context(organization_id=organization.pk, actor=owner, source="test:other-source"):
            assert guc("source") == "test:other-source"
        assert guc("source") == "test:memo"  # Different values: set, then put back.
    finally:
        close()
