"""The fixed cost of an authenticated page (#1168): SQL statements of the dashboard and the profile.

Before #1168 the dashboard ran 31 statements and the profile 15 (``tools/page_cost.py``); the
ceilings below keep the 30% cut, and #1225 took one more off both (the profile comes with the user).
A page that needs more is a reason to look, not to raise them.
"""

from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy.context import request_context, system_context, tenant_context
from tests import support
from tools.page_cost import measure, render

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Request-cost-Password-2026!"
CEILINGS = {"dashboard": 20, "profile": 9}
# Deciding table permissions, whatever the number of tables and actions (#1221): the permissions
# of the actor's roles, in one statement that the menus share. Before #1221 it was one statement
# per table and one per table and action (19 for the six tables below), plus one for the menus.
TABLE_DECISIONS = 1


def test_the_dashboard_and_the_profile_stay_under_their_statements(subtests):
    user, organization = bootstrap_identity(
        email="cost@example.test", organization="cost", name="Cost", password=PASSWORD
    )
    client = support.login(user, password=PASSWORD, csrf=False)
    pages = {
        "dashboard": reverse("web:dashboard", kwargs={"organization_id": organization.pk}),
        "profile": reverse("web:profile"),
    }
    for name, path in pages.items():
        with subtests.test(name):
            cost = measure(client, path, repeat=1)
            assert cost.status == 200
            assert cost.statements <= CEILINGS[name], render(cost, sql=True)


def test_the_permission_of_six_tables_costs_one_load():
    """Two actions on six tables and the menus, in one request: what a page over several tables decides."""
    from skeleton.access.models import AccessGroup, GroupMember, GroupRole, MemberRole, Role, TablePermission
    from skeleton.access.policies import has_table_permission, table_permissions
    from skeleton.system.models import TableDefinition
    from skeleton.tenancy.models import Membership

    tables = (AccessGroup, GroupMember, GroupRole, MemberRole, Role, TablePermission)
    held = {(AccessGroup, "read"), (AccessGroup, "update"), (Role, "read"), (GroupMember, "read")}
    owner, organization = bootstrap_identity(
        email="tables@example.test", organization="tables", name="Tables", password=PASSWORD
    )
    with system_context(reason="test:tables-identity"):
        member = create_identity(email="tables-member@example.test", password=PASSWORD)
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:tables-setup"):
        membership = Membership.objects.create(organization=organization, user=member)
        role = Role.objects.create(organization=organization, code="tables-reader", name="Reader")
        MemberRole.objects.create(organization=organization, membership=membership, role=role)
        for model, action in held:
            definition = TableDefinition.objects.get(model_label=model._meta.label_lower, available=True)
            TablePermission.objects.create(organization=organization, role=role, table=definition, action=action)
    expected = {(model._meta.label_lower, action) for model, action in held}

    with (
        request_context(actor=member, request_id=uuid4(), source="test:tables"),
        tenant_context(organization_id=organization.pk, actor=member, source="test:tables"),
        CaptureQueriesContext(connection) as captured,
    ):
        decided = {
            (model._meta.label_lower, action)
            for model in tables
            for action in ("read", "update")
            if has_table_permission(model, user=member, action=action)
        }
        menus = table_permissions(member)

    assert decided == expected and menus == expected
    statements = [query["sql"] for query in captured.captured_queries]
    print(f"table decisions: {len(statements)} statements (ceiling {TABLE_DECISIONS})")
    assert len(statements) <= TABLE_DECISIONS, "\n".join(statements)
