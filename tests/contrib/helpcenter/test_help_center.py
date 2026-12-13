"""The help center (#1284) end to end, on PostgreSQL with the runtime role.

The app's own articles stand in for any app's: "usar-a-ajuda" (member) and "publicar-artigos"
(organization_admin). The center is active in A only.
"""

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
