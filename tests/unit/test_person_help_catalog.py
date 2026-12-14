"""The person's help catalog (#1328), without a database: which articles each scope keeps."""

from types import SimpleNamespace

import pytest

from skeleton.system import help as help_module
from skeleton.system import help_scope
from skeleton.system.help import HelpArticle, HelpCatalog, HelpCategory, HelpCenter


def _article(app, slug, audience, category="geral"):
    return HelpArticle(
        key=f"{app}/{slug}",
        app_label=app,
        app_name=app,
        slug=slug,
        title=slug,
        category=category,
        summary="",
        keywords=(),
        audience=audience,
        routes=(),
        order=0,
        body="",
    )


CATALOG = HelpCatalog(
    (HelpCategory("geral", "Geral", 0), HelpCategory("admin", "Administração", 1)),
    (
        _article("x", "uso", "member"),
        _article("x", "config", "organization_admin", "admin"),
        _article("x", "fila", "platform"),
        _article("y", "uso", "member"),
    ),
)
USER = SimpleNamespace(is_authenticated=True, pk="user")


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setitem(help_module._CACHE, "catalog", CATALOG)
    monkeypatch.setitem(help_module._CACHE, "problems", {})

    def use(scope):
        monkeypatch.setattr(help_scope, "person_help_scope", lambda user, organization_ids=None: scope)
        return sorted(article.key for article in help_module.person_help_catalog(USER).articles)

    return use


def test_each_audience_follows_its_own_rule(catalog, subtests):
    scope = help_scope.PersonHelpScope
    with subtests.test("member of an organization with x"):
        assert catalog(scope(member_apps=frozenset({"x"}))) == ["x/uso"]
    with subtests.test("administrator where x is effective"):
        assert catalog(scope(member_apps=frozenset({"x"}), admin_apps=frozenset({"x"}))) == ["x/config", "x/uso"]
    with subtests.test("administrator elsewhere: no admin article of x"):
        assert catalog(scope(member_apps=frozenset({"x", "y"}), admin_apps=frozenset({"y"}))) == ["x/uso", "y/uso"]
    with subtests.test("platform role alone: only platform articles"):
        assert catalog(scope(platform=True)) == ["x/fila"]
    with subtests.test("no organization and no platform role: nothing"):
        assert catalog(scope()) == []


def test_categories_follow_the_kept_articles(catalog, monkeypatch):
    monkeypatch.setattr(
        help_scope,
        "person_help_scope",
        lambda user, organization_ids=None: help_scope.PersonHelpScope(frozenset({"y"})),
    )
    assert [category.id for category in help_module.person_help_catalog(USER).categories] == ["geral"]


def test_no_help_center_means_an_empty_scope(monkeypatch):
    monkeypatch.setattr(help_module, "_centers", [])
    assert help_scope.person_help_scope(USER).empty


def test_the_center_names_its_account_routes(monkeypatch):
    center = HelpCenter(owner_app="app", urls="app.help_urls", account_urls="app.account_help_urls")
    assert center.account_urls == "app.account_help_urls" and center.platform_urls == ""
