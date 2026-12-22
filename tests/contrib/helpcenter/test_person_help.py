"""One Ajuda per person (#1328), on PostgreSQL with the runtime role.

The fixture: the help center is effective in A and B; the support app (standing in for any app
"X", with articles of every audience) is effective in A only. Memberships of the security fixture:

- ``admin`` administers A;
- ``alice`` is a member of A and of B;
- ``bob`` administers B and is a member of A;
- ``outsider`` belongs to no organization.

The help scope of every organization is refreshed as the job does after each change.
"""

import pytest
from django.db import transaction
from django.urls import reverse

from skeleton.contrib.helpcenter import content
from skeleton.contrib.helpcenter.service_api import ArticleSource, SourceArticle, register_article_source

X_MEMBER = "skeleton_support/acompanhar-um-chamado"
X_ADMIN = "skeleton_support/liberar-chamados"
X_PLATFORM = "skeleton_support/fila-da-plataforma"
CENTER_ADMIN = "skeleton_helpcenter/publicar-artigos"
X_MEMBER_TITLE = "Acompanhar um chamado"
SUPPORT = "skeleton_support"


def reads(client, key, organization=None):
    """Whether the article page answers 200 for this person (404 otherwise: the same as a missing one)."""
    app_label, slug = key.split("/")
    if organization is None:
        url = reverse("account_help:article", kwargs={"app_label": app_label, "slug": slug})
    else:
        url = reverse("help:article", kwargs={"organization_id": organization.pk, "app_label": app_label, "slug": slug})
    status = client.get(url).status_code
    assert status in (200, 404)
    return status == 200


def refresh(*organizations):
    from skeleton.system.help_scope import refresh_here
    from skeleton.tenancy.context import system_context

    for organization in organizations:
        with transaction.atomic(), system_context(reason="test:help-scope", organization_id=organization.pk):
            refresh_here()


def switch(app_label, organization, *, enabled):
    from skeleton.system.models import AppInstallation
    from skeleton.tenancy.context import system_context

    with transaction.atomic(), system_context(reason="test:switch", organization_id=organization.pk):
        record = AppInstallation.all_objects.get(app_label=app_label)
        record.enabled = enabled
        record.save(update_fields={"enabled"})


@pytest.fixture
def people(skeleton_db):
    from tools.security_fixtures import build_security_fixture

    fixture = build_security_fixture()
    switch(SUPPORT, fixture.b, enabled=False)
    refresh(fixture.a, fixture.b)
    return fixture


def account_help():
    return reverse("account_help:home")


def org_help(organization):
    return reverse("help:home", kwargs={"organization_id": organization.pk})


def make_platform_admin(user):
    from skeleton.tenancy.context import system_context

    with transaction.atomic(), system_context(reason="test:platform-admin"):
        user.is_staff = user.is_superuser = True
        user.save(update_fields=["is_staff", "is_superuser"])


def test_member_articles_follow_the_person_everywhere(people, login, subtests):
    alice = login(people.alice)
    for name, organization in (("/help/", None), ("A", people.a), ("B", people.b)):
        with subtests.test(name):
            assert reads(alice, X_MEMBER, organization)  # X is effective in A only; alice reads it everywhere.
            assert not reads(alice, X_ADMIN, organization) and not reads(alice, X_PLATFORM, organization)
    with subtests.test("no organization with X"):
        outsider = login(people.outsider)
        assert outsider.get(account_help()).status_code == 200 and not reads(outsider, X_MEMBER)


def test_admin_articles_only_where_the_person_administers(people, login, subtests):
    with subtests.test("administrator of A, where X is effective"):
        admin = login(people.admin)
        assert reads(admin, X_ADMIN) and reads(admin, CENTER_ADMIN)
    with subtests.test("administrator of B only, where X is off"):
        bob = login(people.bob)
        assert reads(bob, X_MEMBER)  # A member of A, where X is effective.
        assert not reads(bob, X_ADMIN)  # Administers only B, where X is off.
        assert not reads(bob, X_ADMIN, people.a)  # Not even inside A, where he is a member.
        assert reads(bob, CENTER_ADMIN)  # The center is effective in B, which bob administers.
    with subtests.test("plain member"):
        assert not reads(login(people.alice), CENTER_ADMIN)


def test_platform_articles_only_for_a_platform_role(people, login, subtests):
    make_platform_admin(people.outsider)
    platform = login(people.outsider)
    with subtests.test("platform role, no organization"):
        assert reads(platform, X_PLATFORM) and not reads(platform, X_MEMBER)
    with subtests.test("everyone else, in every screen"):
        assert not reads(login(people.admin), X_PLATFORM)
        assert not reads(login(people.alice), X_PLATFORM, people.a)


def test_platform_help_redirects_keeping_the_path_and_the_origin(people, login, subtests):
    make_platform_admin(people.outsider)
    client = login(people.outsider)
    with subtests.test("home with from"):
        response = client.get(reverse("platform:help:home") + "?from=platform%3Aoverview")
        assert response.status_code == 302 and response["Location"] == account_help() + "?from=platform%3Aoverview"
    with subtests.test("a page below"):
        response = client.get("/platform/help/c/primeiros-passos/")
        assert response.status_code == 302
        assert response["Location"] == reverse("account_help:category", kwargs={"category_id": "primeiros-passos"})
    with subtests.test("an address in from is never followed"):
        page = client.get(account_help() + "?from=https%3A%2F%2Fevil.example", follow=True)
        assert page.status_code == 200 and "evil.example" not in page.text


def test_the_button_is_on_every_screen_but_where_the_center_is_off(people, login, subtests):
    make_platform_admin(people.admin)
    admin, alice = login(people.admin), login(people.alice)
    for name, client, url, target in (
        ("account", alice, reverse("web:profile"), account_help()),
        ("list of organizations", alice, reverse("web:home"), account_help()),
        ("organization", alice, reverse("web:dashboard", kwargs={"organization_id": people.a.pk}), org_help(people.a)),
        ("platform", admin, reverse("platform:overview"), account_help()),
    ):
        with subtests.test(name):
            page = client.get(url)
            assert page.status_code == 200
            assert f'href="{target}' in page.text and "data-help" in page.text
    switch("skeleton_helpcenter", people.b, enabled=False)
    with subtests.test("organization with the center off"):
        page = alice.get(reverse("web:dashboard", kwargs={"organization_id": people.b.pk}))
        assert page.status_code == 200 and "data-help" not in page.text
        assert alice.get(org_help(people.b)).status_code == 404
    with subtests.test("no organization yet: how to get into one, and nothing of the apps (#1491)"):
        outsider = login(people.outsider)
        page = outsider.get(reverse("web:home"))
        assert page.status_code == 200 and "data-help" in page.text
        first = outsider.get(account_help()).text.split('id="help-start"', 1)[1].split("</section>", 1)[0]
        for title in ("Aceitar um convite", "Pedir para entrar em uma organização", "Trocar a senha"):
            assert title in first
        assert not reads(outsider, CENTER_ADMIN) and not reads(outsider, X_MEMBER)


def test_sources_and_actions_stay_in_their_organization(people, login):
    def featured(*, actor, limit):
        return (SourceArticle("Política interna", "/o/x/apps/kb/1/", "Da organização"),)

    source = ArticleSource(
        "skeleton_helpcenter.kb",
        "skeleton_helpcenter",
        "Base de conhecimento",
        search=lambda **_: (),
        featured=featured,
    )
    register_article_source(source)
    try:
        alice = login(people.alice)
        assert "Política interna" in alice.get(org_help(people.a)).text
        assert "Política interna" not in alice.get(account_help()).text
        assert "Abrir chamado" not in alice.get(account_help()).text  # Slot actions need an organization.
    finally:
        content.unregister_article_source(source.name)


def test_no_name_of_another_organization_reaches_the_page(people, login):
    alice = login(people.alice)
    assert reads(alice, X_MEMBER, people.b)  # An article of an app effective in A...
    for url in (
        org_help(people.b),
        reverse("help:category", kwargs={"organization_id": people.b.pk, "category_id": "suporte"}),
    ):
        page = alice.get(url)
        assert page.status_code == 200
        # ...without naming A: the shell lists alice's own organizations, the page names none.
        main = page.text.split("<main", 1)[1].split("</main>", 1)[0]
        assert "Security A" not in main and str(people.a.pk) not in main


def test_the_organization_of_the_request_is_live_and_the_others_follow_the_refresh(people, login, subtests):
    alice = login(people.alice)
    switch(SUPPORT, people.a, enabled=False)
    with subtests.test("in A, at once"):
        assert not reads(alice, X_MEMBER, people.a)
    with subtests.test("elsewhere, until the refresh"):
        assert reads(alice, X_MEMBER)
    refresh(people.a)
    with subtests.test("elsewhere, after the refresh"):
        assert not reads(alice, X_MEMBER)


def test_the_rows_hold_labels_only_and_follow_the_members(people, subtests):
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership
    from skeleton.system.models import HelpScope
    from skeleton.tenancy.context import request_context, system_context
    from skeleton.tenancy.models import Membership

    with subtests.test("one row per active member, labels and a flag"):
        with transaction.atomic(), system_context(reason="test:read", organization_id=people.a.pk):
            rows = {row.user_id: row for row in HelpScope.objects.all()}
        assert set(rows) == {people.admin.pk, people.alice.pk, people.bob.pk}
        assert rows[people.admin.pk].admin and not rows[people.alice.pk].admin
        assert SUPPORT in rows[people.alice.pk].apps and all(
            isinstance(label, str) for label in rows[people.alice.pk].apps
        )
    with subtests.test("a person reads her own rows only"):
        with transaction.atomic(), request_context(actor=people.alice.pk, request_id=None, source="test"):
            assert {row.user_id for row in HelpScope.all_objects.all()} == {people.alice.pk}
            assert HelpScope.all_objects.filter(user_id=people.bob.pk).count() == 0
    with subtests.test("the row of someone who left goes away"):
        with transaction.atomic(), system_context(reason="test:leave", organization_id=people.a.pk):
            membership = Membership.objects.get(user=people.alice)
            membership.is_active = False
            membership.save(update_fields={"is_active"})
        refresh(people.a)
        with transaction.atomic(), system_context(reason="test:read", organization_id=people.a.pk):
            assert not HelpScope.objects.filter(user=people.alice).exists()
    with subtests.test("a new member gets a row on the next refresh"):
        with transaction.atomic(), system_context(reason="test:join", organization_id=people.a.pk):
            provision_membership(organization=people.a, user=people.outsider, role=Role.objects.get(code="member"))
        refresh(people.a)
        with transaction.atomic(), system_context(reason="test:read", organization_id=people.a.pk):
            assert HelpScope.objects.filter(user=people.outsider, admin=False).exists()


def test_the_job_and_the_consumers_are_declared():
    from skeleton.events.registry import consumers_for
    from skeleton.jobs.periodic import _periodic
    from skeleton.jobs.registry import get_job_type
    from skeleton.system import help_scope

    assert get_job_type(help_scope.JOB).owner_app == "sk_system"
    assert _periodic[help_scope.JOB].per_organization
    for code in help_scope.EVENTS:
        assert f"{help_scope.CONSUMER}.{code}" in {consumer.code for consumer in consumers_for(code)}


def test_the_search_outside_an_organization_is_a_post(people, login):
    alice = login(people.alice)
    url = reverse("account_help:search")
    assert alice.get(url + "?q=chamado").status_code == 405
    found = alice.post(url, {"q": "chamado", "csrfmiddlewaretoken": alice.cookies["csrftoken"].value})
    from django.utils.html import strip_tags

    assert found.status_code == 200 and X_MEMBER_TITLE in strip_tags(found.text)
    assert "q=" not in found.request.get("QUERY_STRING", "")


def test_the_help_pages_cost(people, login, subtests):
    """One indexed read of the copy, whatever the number of organizations (``tools/page_cost.py``).

    Measured when #1328 landed: ``/help/`` 12 statements (median 26 ms), ``/o/<org>/help/`` 21
    (37 ms). A page that needs more is a reason to look, not to raise the ceilings.
    """
    from tools.page_cost import measure, render

    alice = login(people.alice)
    for name, path, ceiling in (("/help/", account_help(), 12), ("organization", org_help(people.b), 21)):
        with subtests.test(name):
            cost = measure(alice, path, repeat=1)
            assert cost.status == 200
            assert cost.statements <= ceiling, render(cost, sql=True)
            copy = sum(count for text, count in cost.shapes.items() if '"sk_system_helpscope"' in text)
            assert copy == 1, render(cost, sql=True)
