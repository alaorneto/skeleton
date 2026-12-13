"""Limited platform roles: auditor and release operator (#34)."""

from uuid import uuid4

import pytest
from django.db import connection, transaction
from django.urls import reverse

from skeleton.accounts.platform import grant_platform_role, platform_capabilities, revoke_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy.context import platform_audit_scope, request_context, system_context
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Platform-roles-Password!34"


def person(email):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:platform-role-person"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def login(user):
    return support.login(user, password=PASSWORD, csrf=False)


@pytest.fixture
def setup():
    admin, organization = bootstrap_identity(
        email="roles-admin@example.test", organization="roles-org", name="Roles", password=PASSWORD
    )
    auditor = person("auditor@example.test")
    operator = person("operator@example.test")
    with request_context(actor=admin, request_id=uuid4(), source="test:platform-roles"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
        grant_platform_role(actor=admin, user=operator, role="operator")
    return {"admin": admin, "organization": organization, "auditor": auditor, "operator": operator}


def status(client, name, **kwargs):
    return client.get(reverse(name, kwargs=kwargs or None)).status_code


def test_capability_matrix(setup):
    auditor, operator = login(setup["auditor"]), login(setup["operator"])
    organization = setup["organization"]
    for name in ("platform:audit", "platform:catalog"):
        assert status(auditor, name) == 200
        assert status(operator, name) == 403
    assert status(operator, "platform:updates") == 200
    assert status(auditor, "platform:updates") == 403
    for name in ("platform:overview", "platform:users", "platform:organizations", "platform:apps", "platform:jobs"):
        assert status(auditor, name) == 403 and status(operator, name) == 403
    assert status(auditor, "platform:organization", sysid=organization.pk) == 403
    for client in (auditor, operator):
        assert client.get(reverse("web:dashboard", args=[organization.pk])).status_code == 404
    # The auditor reads the catalog but never edits it.
    from skeleton.system.models import TableDefinition

    table = TableDefinition.objects.order_by("db_table").first()
    page = auditor.get(reverse("platform:catalog-table", args=[table.pk]))
    assert page.status_code == 200
    edit = auditor.post(
        reverse("platform:catalog-table", args=[table.pk]),
        {"label": "Hijacked", "description": "", "expected_revision": table.revision},
    )
    assert edit.status_code == 403
    table.refresh_from_db()
    assert table.label != "Hijacked"
    home = auditor.get(reverse("web:home"))
    assert reverse("platform:audit").encode() in home.content


def test_auditor_reads_global_audit_only_inside_the_scope(setup):
    from skeleton.audit.models import AuditEvent

    auditor = setup["auditor"]
    page = login(auditor).get(reverse("platform:audit"))
    assert page.status_code == 200 and page.context["rows"].paginator.count > 0
    with request_context(actor=auditor, request_id=uuid4(), source="test:auditor-outside"):
        # Without the scope the runtime role sees no global events (RLS).
        assert AuditEvent.objects.filter(organization_id__isnull=True).count() == 0
        with platform_audit_scope(auditor):
            assert AuditEvent.objects.filter(organization_id__isnull=True).count() > 0
            with pytest.raises(Exception), transaction.atomic(), connection.cursor() as cursor:  # noqa: B017
                cursor.execute("UPDATE skeleton.sk_audit_auditevent SET source='x'")
    with request_context(actor=setup["operator"], request_id=uuid4(), source="test:operator-scope"):
        with pytest.raises(Exception):  # noqa: B017
            with platform_audit_scope(setup["operator"]):
                pass


def test_revocation_applies_on_the_next_request(setup):
    from skeleton.accounts.models import PlatformRoleAssignment

    admin, auditor = setup["admin"], setup["auditor"]
    client = login(auditor)
    assert status(client, "platform:audit") == 200
    version = type(auditor).all_objects.get(pk=auditor.pk).auth_version
    with request_context(actor=admin, request_id=uuid4(), source="test:platform-role-revoke"):
        assignment = PlatformRoleAssignment.objects.get(user=auditor)
        revoke_platform_role(actor=admin, assignment_id=assignment.pk, expected_revision=assignment.revision)
    assert type(auditor).all_objects.get(pk=auditor.pk).auth_version == version + 1
    response = client.get(reverse("platform:audit"))
    assert response.status_code in (302, 403)  # The session ended or the capability is gone.
    assert platform_capabilities(type(auditor).objects.get(pk=auditor.pk)) == frozenset()
    assert status(login(auditor), "platform:audit") == 403


def test_only_the_administrator_grants_roles(setup):
    from skeleton.accounts.models import PlatformRoleAssignment

    admin, auditor = setup["admin"], setup["auditor"]
    target = person("future-operator@example.test")
    url = reverse("platform:user-roles", args=[target.pk])
    assert login(auditor).post(url, {"role": "operator"}).status_code == 403
    assert not PlatformRoleAssignment.objects.filter(user=target).exists()
    assert login(admin).post(url, {"role": "operator"}).status_code == 302
    assert PlatformRoleAssignment.objects.filter(user=target, role="operator").exists()
    assert login(admin).post(url, {"role": "superuser"}).status_code == 302  # Refused with a message.
    assert not PlatformRoleAssignment.objects.filter(user=target, role="superuser").exists()


def test_schema_check_requires_the_auditor_policy(setup):
    import psycopg
    from psycopg import sql

    from skeleton.system.checks import check_deployed_schema
    from tools.integration_database import disposable_database_pair

    assert check_deployed_schema() == []
    pair = disposable_database_pair()
    with psycopg.connect(pair.owner, autocommit=True) as owner:
        owner.execute(sql.SQL("DROP POLICY skeleton_audit_select ON skeleton.sk_audit_auditevent"))
        owner.execute(
            "CREATE POLICY skeleton_audit_select ON skeleton.sk_audit_auditevent FOR SELECT TO skeleton_runtime "
            "USING ((organization_id = NULLIF(current_setting('skeleton.tenant_id', true), '')::uuid) "
            "OR (organization_id IS NULL AND current_setting('skeleton.platform_admin',true)='on'))"
        )
    assert any("sk_audit_auditevent" in error for error in check_deployed_schema())


def sidebar(client, url):
    """The platform menu as ``[(heading, [section, ...]), ...]``; the untitled first group has heading ``None``."""
    import re

    html = client.get(url).content.decode()
    start = html.index('<nav id="platform-sidebar"')
    nav = html[start : html.index("</nav>", start)]
    nav = nav[nav.index("</details>") :]  # After the context switcher (#1276): only the areas.
    groups, heading = [], None
    for match in re.finditer(
        r'class="sidebar-heading"[^>]*>([^<]+)<|<ul class="sidebar-list"|href="/platform/([^"]*)"', nav
    ):
        if match.group(1):
            heading = match.group(1).strip()
        elif match.group(0).startswith("<ul"):
            groups.append((heading, []))
        else:
            groups[-1][1].append(match.group(2).rstrip("/"))
    return groups


def test_platform_sidebar_groups_by_subject_and_hides_empty_groups(setup):
    """The ten areas of #1277; each area opens its first tab the role can see, and a role never sees an empty heading."""
    admin_menu = sidebar(login(setup["admin"]), reverse("platform:overview"))
    # Avisos (the notices of the platform, #1305) right under Visão geral, open to every role.
    assert admin_menu == [
        (None, ["", "notifications"]),
        ("Gestão", ["organizations", "users", "apps", "billing"]),
        ("Operação", ["instance", "catalog", "api-clients", "insights"]),
    ]
    assert sidebar(login(setup["auditor"]), reverse("platform:notifications")) == [
        (None, ["notifications"]),
        ("Operação", ["nodes", "catalog", "insights"]),
    ]
    assert sidebar(login(setup["operator"]), reverse("platform:notifications")) == [
        (None, ["notifications"]),
        ("Gestão", ["updates/apps"]),
        ("Operação", ["updates"]),
    ]
    billing = person("billing-operator@example.test")
    with request_context(actor=setup["admin"], request_id=uuid4(), source="test:platform-sidebar-billing"):
        grant_platform_role(actor=setup["admin"], user=billing, role="billing")
    assert sidebar(login(billing), reverse("platform:notifications")) == [
        (None, ["notifications"]),
        ("Gestão", ["billing"]),
    ]


def test_platform_screens_say_group_and_area_and_lists_filter_by_chips(setup, subtests):
    """#1305: the eyebrow repeats the trilho ("Gestão · Identidade"); "Mostrar:" filters on the server."""
    import re

    from skeleton.accounts.services import deactivate_user

    admin = login(setup["admin"])
    eyebrow = re.compile(r'<p class="page-eyebrow">([^<]*)</p>')
    for name, expected in (
        ("platform:organizations", "Gestão"),
        ("platform:users", "Gestão · Identidade"),
        ("platform:nodes", "Operação · Instância"),
    ):
        with subtests.test(name):
            assert eyebrow.search(admin.get(reverse(name)).content.decode()).group(1) == expected
    gone = person("gone@example.test")
    with request_context(actor=setup["admin"], request_id=uuid4(), source="test:platform-chips"):
        deactivate_user(gone, actor=setup["admin"], expected_revision=gone.revision)
    with subtests.test("users"):
        emails = lambda show: {u.email for u in admin.get(reverse("platform:users"), {"show": show}).context["rows"]}  # noqa: E731
        assert emails("inactive") == {"gone@example.test"}
        assert emails("platform") == {"roles-admin@example.test", "auditor@example.test", "operator@example.test"}
        assert "gone@example.test" in emails("") and emails("unknown") == emails("")
    with subtests.test("organizations"):
        page = admin.get(reverse("platform:organizations"), {"show": "inactive", "q": "x"})
        assert list(page.context["rows"]) == []
        assert (
            'aria-current="true"' in page.content.decode() and 'name="show" value="inactive"' in page.content.decode()
        )
