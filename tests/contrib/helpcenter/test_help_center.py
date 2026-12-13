"""The help center (#1284) end to end, on PostgreSQL with the runtime role.

The app's own articles stand in for any app's: "usar-a-ajuda" (member) and "publicar-artigos"
(organization_admin). The center is active in A only.
"""

import logging
from dataclasses import replace

import pytest
from django.urls import reverse

from skeleton.contrib.helpcenter import content
from skeleton.contrib.helpcenter.registration import HELP_ACTIONS
from skeleton.contrib.helpcenter.service_api import ArticleSource, HelpService, SourceArticle, register_article_source
from skeleton.service_api.errors import InvalidInput, NotFound, Unavailable
from skeleton.system.slots import SlotContribution, contribute, uncontribute
from skeleton.testing.service_api import acting_as

MEMBER_ARTICLE = "skeleton_helpcenter/usar-a-ajuda"
ADMIN_ARTICLE = "skeleton_helpcenter/publicar-artigos"


def home(org):
    return reverse("help:home", kwargs={"organization_id": org.pk})


def article_url(org, key):
    app_label, slug = key.split("/")
    return reverse("help:article", kwargs={"organization_id": org.pk, "app_label": app_label, "slug": slug})


def test_pages_follow_the_app_and_the_audience(helpdesk, login, subtests):
    member, admin = login(helpdesk.alice), login(helpdesk.admin)
    with subtests.test("member sees member articles only"):
        page = member.get(home(helpdesk.a))
        assert page.status_code == 200
        assert "Como usar a Ajuda" in page.text and "Artigos dos aplicativos" not in page.text
        assert member.get(article_url(helpdesk.a, ADMIN_ARTICLE)).status_code == 404
    with subtests.test("administrator sees both"):
        assert "Artigos dos aplicativos" in admin.get(home(helpdesk.a)).text
    with subtests.test("not active in B"):
        assert login(helpdesk.bob).get(home(helpdesk.b)).status_code == 404
    with subtests.test("article page"):
        page = member.get(article_url(helpdesk.a, MEMBER_ARTICLE))
        assert page.status_code == 200
        assert 'href="#secao-navegar-pelas-categorias"' in page.text
        assert 'id="secao-navegar-pelas-categorias"' in page.text
        assert "<script" not in page.text.split('class="markdown"', 1)[1].split("</article>", 1)[0]
    with subtests.test("category page"):
        url = reverse("help:category", kwargs={"organization_id": helpdesk.a.pk, "category_id": "primeiros-passos"})
        assert "Como usar a Ajuda" in member.get(url).text
        missing = reverse("help:category", kwargs={"organization_id": helpdesk.a.pk, "category_id": "nada"})
        assert member.get(missing).status_code == 404
    with subtests.test("origin route is a known route name only"):
        assert member.get(home(helpdesk.a) + "?from=https%3A%2F%2Fevil.example").status_code == 200


def test_search_is_a_post_and_finds_by_folded_prefix(helpdesk, login):
    member = login(helpdesk.alice)
    url = reverse("help:search", kwargs={"organization_id": helpdesk.a.pk})
    assert member.get(url + "?q=busca").status_code == 405
    found = member.post(url, {"q": "CATEGÓRIA", "csrfmiddlewaretoken": member.cookies["csrftoken"].value})
    assert found.status_code == 200 and "Como usar a Ajuda" in found.text
    assert "CATEGÓRIA" not in found.request["PATH_INFO"] and "q=" not in found.request.get("QUERY_STRING", "")
    hidden = member.post(url, {"q": "administradores", "csrfmiddlewaretoken": member.cookies["csrftoken"].value})
    assert "Artigos dos aplicativos" not in hidden.text  # The admin article never shows to a member.


def test_platform_help_shows_every_audience(helpdesk, login):
    from django.db import transaction

    from skeleton.tenancy.context import system_context

    with transaction.atomic(), system_context(reason="test:platform-admin"):
        helpdesk.outsider.is_staff = helpdesk.outsider.is_superuser = True
        helpdesk.outsider.save(update_fields=["is_staff", "is_superuser"])
    admin = login(helpdesk.outsider)
    page = admin.get(reverse("platform:help:home"))
    assert page.status_code == 200 and "Artigos dos aplicativos" in page.text
    assert login(helpdesk.alice).get(reverse("platform:help:home")).status_code == 403


def test_help_service_contract(helpdesk):
    service = HelpService()
    with acting_as(helpdesk.alice, helpdesk.a) as actor:
        # Other first-party apps installed with the center may add their own categories and articles.
        assert "primeiros-passos" in [item.id for item in service.categories(actor=actor)]
        assert [item.key for item in service.articles(actor=actor, app_label="skeleton_helpcenter")] == [MEMBER_ARTICLE]
        data = service.article(actor=actor, key=MEMBER_ARTICLE)
        assert data.toc[0].anchor == "secao-navegar-pelas-categorias" and data.next is None
        assert f'id="{data.toc[0].anchor}"' in data.html
        with pytest.raises(NotFound):
            service.article(actor=actor, key=ADMIN_ARTICLE)  # Same answer as a missing article.
        with pytest.raises(NotFound):
            service.article(actor=actor, key="skeleton_helpcenter/nada")
        assert [item.key for item in service.search(actor=actor, query="busc")] == [MEMBER_ARTICLE]
        with pytest.raises(InvalidInput):
            service.search(actor=actor, query="busca", limit=0)
        assert service.contextual(actor=actor, route_key="nada:aqui") == ()
    with acting_as(helpdesk.admin, helpdesk.a) as actor:
        assert {item.key for item in service.articles(actor=actor, app_label="skeleton_helpcenter")} == {
            MEMBER_ARTICLE,
            ADMIN_ARTICLE,
        }
    with acting_as(helpdesk.bob, helpdesk.b) as actor, pytest.raises(Unavailable):
        service.categories(actor=actor)  # The app is off in B.


def test_sources_and_slot_actions(helpdesk, login):
    def featured(*, actor, limit):
        return (
            SourceArticle("Política interna", "/o/x/apps/kb/1/", "Da organização"),
            SourceArticle("Fora do site", "https://evil.example/", "descartado"),
        )

    def broken(*, actor, limit):
        raise RuntimeError("source down")

    sources = (
        ArticleSource(
            "skeleton_helpcenter.kb",
            "skeleton_helpcenter",
            "Base de conhecimento",
            search=lambda **_: (),
            featured=featured,
        ),
        ArticleSource(
            "skeleton_helpcenter.broken", "skeleton_helpcenter", "Quebrada", search=lambda **_: (), featured=broken
        ),
    )
    action = SlotContribution(
        slot=HELP_ACTIONS,
        name="skeleton_helpcenter.test_open",
        owner_app="skeleton_helpcenter",
        label="Abrir chamado",
        url_name="help:home",
    )
    for source in sources:
        register_article_source(source)
    contribute(action)
    try:
        page = login(helpdesk.alice).get(home(helpdesk.a))
        assert page.status_code == 200
        assert "Base de conhecimento" in page.text and "Política interna" in page.text
        assert "evil.example" not in page.text and "Quebrada" not in page.text
        assert "Abrir chamado" in page.text
    finally:
        for source in sources:
            content.unregister_article_source(source.name)
        uncontribute(action.name)


def test_previous_and_next_follow_the_category(helpdesk):
    service = HelpService()
    with acting_as(helpdesk.admin, helpdesk.a) as actor:
        first = service.article(actor=actor, key=MEMBER_ARTICLE)
        second = service.article(actor=actor, key=ADMIN_ARTICLE)
    assert (first.previous, first.next) == (None, ADMIN_ARTICLE)
    assert (second.previous, second.next) == (MEMBER_ARTICLE, None)


def test_a_known_origin_shows_the_articles_of_that_page(helpdesk, login):
    from skeleton.system import help as help_module

    catalog = help_module.help_catalog()
    routed = replace(catalog.article(MEMBER_ARTICLE), routes=("help:category",))
    articles = tuple(routed if item.key == MEMBER_ARTICLE else item for item in catalog.articles)
    help_module._CACHE.update(catalog=replace(catalog, articles=articles), problems={})
    try:
        member = login(helpdesk.alice)
        page = member.get(home(helpdesk.a) + "?from=help%3Acategory")
        assert "Sobre a página em que você estava" in page.text
        with acting_as(helpdesk.alice, helpdesk.a) as actor:
            assert [item.key for item in HelpService().contextual(actor=actor, route_key="help:category")] == [
                MEMBER_ARTICLE
            ]
        unknown = member.get(home(helpdesk.a) + "?from=help%3Asearch")
        assert "Sobre a página em que você estava" not in unknown.text
    finally:
        help_module.forget()


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(f"{record.getMessage()} {record.__dict__}")


def test_the_term_reaches_no_log_and_leaves_the_global_search_with_the_app(helpdesk, login):
    term = "Ajuda"
    handler = _Records()
    # The core's loggers at their most verbose; "django" keeps its configured level (it does not
    # propagate, and its template DEBUG lines never run with the shipped settings).
    loggers = [logging.getLogger(), logging.getLogger("skeleton"), logging.getLogger("django")]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
    for logger in loggers[:2]:
        logger.setLevel(logging.DEBUG)
    try:
        member = login(helpdesk.alice)
        url = reverse("help:search", kwargs={"organization_id": helpdesk.a.pk})
        found = member.post(url, {"q": "zqxhelpterm", "csrfmiddlewaretoken": member.cookies["csrftoken"].value})
        assert found.status_code == 200
    finally:
        for logger, level in zip(loggers, levels, strict=True):
            logger.removeHandler(handler)
            logger.setLevel(level)
    assert handler.lines and not [line for line in handler.lines if "zqxhelpterm" in line]

    def global_search(client, organization):
        url = reverse("web:search", kwargs={"organization_id": organization.pk})
        return client.post(url, {"q": term, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})

    active = global_search(member, helpdesk.a)
    assert active.status_code == 200 and "Como usar a Ajuda" in active.text
    off = global_search(login(helpdesk.bob), helpdesk.b)  # The center is off in B.
    assert off.status_code == 200 and "Como usar a Ajuda" not in off.text
