"""Search page and header search box (#584), by POST and with the search providers of apps (#1245)."""

import re
from urllib.parse import quote, quote_plus

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, register_search_provider
from skeleton.testing.registries import isolated_search_providers, table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"
CODES = "example_notes.codes"
BOX = 'class="header-search"'


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="global-search-web")
    scenario.locacao = scenario.create(scenario.a, owner=scenario.member, code="S-1", title="Contrato de locação")
    scenario.create(scenario.a, owner=scenario.member, code="S-2", title="Ação judicial trabalhista")
    scenario.create(scenario.a, owner=scenario.admin_a, code="S-3", title="Contrato confidencial", visibility="private")
    scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="Contrato da outra organização")
    scenario.create(scenario.a, owner=scenario.member, code="S-9", title="<script>alert(1)</script> contrato")
    return scenario


def login(user, *, enforce_csrf_checks=False):
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": FIXTURE_PASSWORD}).status_code == 302
    client.handler.enforce_csrf_checks = enforce_csrf_checks  # From here on, as a browser: no token, no POST.
    return client


def page(organization):
    return reverse("web:search", kwargs={"organization_id": organization.pk})


def addresses(content):
    """Every address the page carries: links, form actions and sources."""
    return re.findall(r'(?:href|action|src|formaction|content)="([^"]*)"', content)


def assert_term_in_no_address(response, term):
    """After a search the term is in no URL: not the page's own, not a link, so not in any ``Referer``."""
    assert "Location" not in response.headers  # The result is the answer to the POST itself, without a redirect.
    assert response.wsgi_request.META.get("QUERY_STRING", "") == ""  # What a click on a result sends as Referer.
    spellings = {term.casefold(), quote(term).casefold(), quote_plus(term).casefold()}
    found = addresses(response.content.decode())
    assert found and not [url for url in found if any(spelling in url.casefold() for spelling in spellings)]


def test_search_page(scenario, subtests):
    member = login(scenario.member)
    url = page(scenario.a)
    record_url = reverse(
        "web:record", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": scenario.locacao.pk}
    )
    with subtests.test("empty form, sent by POST with the CSRF token"):
        response = member.get(url)
        content = response.content.decode()
        assert response.status_code == 200 and 'name="q"' in content and "Nenhum resultado." not in content
        assert f'<form method="post" action="{url}" role="search"' in content
        assert 'name="csrfmiddlewaretoken"' in content and 'method="get"' not in content
    with subtests.test("GET with a term does not search"):
        response = member.get(url, {"q": "contr"})
        content = response.content.decode()
        assert response.status_code == 200 and "Contrato de locação" not in unmark(content)
        assert "Nenhum resultado." not in content and 'value="contr"' not in content
        # The form names the page without a query string: sending it drops the "?q=" of an old link
        # (a form without an action would post to the address it was opened with).
        assert f'<form method="post" action="{url}" role="search"' in content and "q=contr" not in content
    with subtests.test("results grouped by table, linked to the record"):
        response = member.post(url, {"q": "contr"})
        content = response.content.decode()
        assert response.status_code == 200
        assert "Anotações" in content and f'href="{record_url}"' in content and "Contrato de locação" in unmark(content)
        assert '<mark class="search-mark">Contrato</mark> de locação' in content
        assert member.get(record_url).status_code == 200
        assert_term_in_no_address(response, "contr")
    with subtests.test("more results than the limit: the same page again, by POST, for that group only"):
        admin = login(scenario.admin_a)
        response = admin.post(url, {"q": "contrato", "limit": "1"})
        content = response.content.decode()
        records = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
        assert "Ver mais resultados" in content and "Ver todos os resultados" not in content
        assert f'<form method="post" action="{url}" class="mt-4">' in content
        assert f'<input type="hidden" name="group" value="{KEY}">' in content
        assert '<input type="hidden" name="limit" value="20">' in content and f'href="{records}"' not in content
        assert_term_in_no_address(response, "contrato")
        more = admin.post(url, {"q": "contrato", "limit": "20", "group": KEY})
        content = more.content.decode()
        assert (
            more.status_code == 200
            and "Contrato de locação" in unmark(content)
            and "Contrato confidencial" in unmark(content)
        )
        assert "Ver mais resultados" not in content and "Pessoas" not in content
        assert_term_in_no_address(more, "contrato")
    with subtests.test("no result"):
        response = member.post(url, {"q": "inexistente"})
        assert response.status_code == 200 and "Nenhum resultado." in response.content.decode()
        assert_term_in_no_address(response, "inexistente")
    for params in ({"q": "c"}, {"q": ""}, {"q": "contr", "x": "1"}, {"q": "contr", "limit": "21"}):
        with subtests.test("invalid", params=params):
            response = member.post(url, params)
            content = response.content.decode()
            assert response.status_code == 400
            assert (
                "Use de 2 a 200 caracteres." in content if len(params["q"]) < 2 else "errorlist" in content
            ) and 'aria-invalid="true"' in content
            assert f'value="{params["q"]}"' in content
    with subtests.test("other organization and private of another person"):
        content = member.post(url, {"q": "contrato"}).content.decode()
        assert "Contrato da outra organização" not in unmark(content) and "Contrato confidencial" not in unmark(content)
    with subtests.test("titles are escaped"):
        content = member.post(url, {"q": "contrato"}).content.decode()
        assert "&lt;script&gt;alert(1)&lt;/script&gt; contrato" in unmark(content) and "<script>alert(1)" not in content
    with subtests.test("default deny"):
        content = login(scenario.denied).post(url, {"q": "contrato"}).content.decode()
        assert "Nenhum resultado." in content and "Contrato de locação" not in unmark(content)
    with subtests.test("anonymous goes to the login"):
        for response in (Client().get(url), Client().post(url, {"q": "contrato"})):
            assert response.status_code == 302 and reverse("account_login") in response["Location"]
            assert "contrato" not in response["Location"]
    with subtests.test("no membership"):
        outsider = login(scenario.outsider)
        assert outsider.post(url, {"q": "contrato"}).status_code == 404 and outsider.get(url).status_code == 404
    with subtests.test("other methods"):
        assert member.put(url).status_code == 405 and member.delete(url).status_code == 405


def test_search_routes_preserve_the_facade_and_reject_head(scenario):
    from django.urls import resolve

    from skeleton.web import search, views

    url = page(scenario.a)
    assert resolve(url).func is views.global_search is search.global_search
    assert login(scenario.member).head(url).status_code == 405


def test_the_search_post_requires_the_csrf_token(scenario):
    member = login(scenario.member, enforce_csrf_checks=True)
    url = page(scenario.a)
    assert member.post(url, {"q": "contr"}).status_code == 403
    content = member.get(url).content.decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', content).group(1)
    response = member.post(url, {"q": "contr", "csrfmiddlewaretoken": token})
    assert response.status_code == 200 and "Contrato de locação" in unmark(response.content.decode())


def test_provider_results_on_the_page(scenario, subtests):
    member = login(scenario.member)
    url = page(scenario.a)
    note = reverse("example_notes:note", kwargs={"organization_id": scenario.a.pk, "note_id": scenario.locacao.pk})
    records = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    with subtests.test("group of the example app: title, detail and the app's own page"):
        response = member.post(url, {"q": "S-1"})
        content = response.content.decode()
        assert response.status_code == 200 and "Anotações por código" in content
        assert (
            f'<a href="{note}">Contrato de locação</a><span class="block text-xs text-body-subtle">S-1</span>'
            in unmark(content)
        )
        assert member.get(note).status_code == 200
        assert_term_in_no_address(response, "S-1")
    with subtests.test("only that group: the result never opens web:record"):
        content = member.post(url, {"q": "S-1", "group": CODES}).content.decode()
        assert f'href="{note}"' in content and records not in content  # No generic record page in this group.
    with subtests.test("in its order, before the group of the table"):
        scenario.create(scenario.a, owner=scenario.member, code="alfa", title="Alfa em andamento")
        content = member.post(url, {"q": "alfa"}).content.decode()
        content = content[content.index("<main") :]  # The menu names the app too (#1483).
        assert 0 < content.index("Anotações por código") < content.index(">Anotações<")
    with subtests.test("A/B, private of another person, default deny"):
        assert "Anotações por código" not in member.post(url, {"q": "B-1"}).content.decode()
        assert "Anotações por código" not in member.post(url, {"q": "S-3"}).content.decode()
        assert "Anotações por código" not in login(scenario.denied).post(url, {"q": "S-1"}).content.decode()
        assert "Anotações por código" in member.post(page(scenario.b), {"q": "B-1"}).content.decode()
    with subtests.test("application disabled"):
        with scenario.application_disabled():
            content = member.post(url, {"q": "S-1"}).content.decode()
        assert "Anotações por código" not in content and "Nenhum resultado." in content
    with subtests.test("people: the provider's own list where the search goes on, without the term"):
        admin = login(scenario.admin_a)
        term = "global-search-web.example.test"
        response = admin.post(url, {"q": term, "limit": "2"})
        content = response.content.decode()
        members = reverse("web:access-list", kwargs={"organization_id": scenario.a.pk, "resource": "memberships"})
        assert "Pessoas" in content and f'href="{members}"' in content and "Ver todos os resultados" in content
        assert "Ver mais resultados" not in content
        assert scenario.admin_a.email in content  # The e-mail is the title of a person without a name.
        assert_term_in_no_address(response, term)
        assert admin.get(members).status_code == 200
        assert "Pessoas" not in member.post(url, {"q": term}).content.decode()


def test_a_failing_provider_and_a_bad_address_do_not_reach_the_page(scenario, subtests):
    member = login(scenario.member)
    url = page(scenario.a)

    def broken(*, actor, term, limit):
        raise RuntimeError(f"secret detail about {term}")

    def links(*, actor, term, limit):
        return ProviderResults(
            hits=(
                ProviderHit(label="Fora da origem", url="https://evil.test/o/x/"),
                ProviderHit(label="Sem esquema", url="//evil.test/o/x/"),
                ProviderHit(label="Script", url="javascript:alert(1)"),
                ProviderHit(label="Termo na URL", url=f"/o/x/?q={term}"),
                ProviderHit(label="<b>Dentro</b>", url="/o/x/inside/", detail="<i>detalhe</i>"),
            )
        )

    with subtests.test("exception: the other groups come and the answer is 200"), isolated_search_providers():
        register_search_provider(
            SearchProvider(name="example_notes.broken", owner_app="example_notes", label="Quebrado", search=broken)
        )
        response = member.post(url, {"q": "contrato"})
        content = response.content.decode()
        assert response.status_code == 200 and "Contrato de locação" in unmark(content)
        assert "Quebrado" not in content and "secret detail" not in content
    with subtests.test("addresses outside the origin are discarded, text is escaped"), isolated_search_providers():
        register_search_provider(
            SearchProvider(name="example_notes.links", owner_app="example_notes", label="Links", search=links)
        )
        response = member.post(url, {"q": "inexistente"})
        content = response.content.decode()
        assert response.status_code == 200 and "Links" in content
        assert '<a href="/o/x/inside/">&lt;b&gt;Dentro&lt;/b&gt;</a>' in content
        assert "&lt;i&gt;detalhe&lt;/i&gt;" in content and "<i>detalhe</i>" not in content
        for gone in ("Fora da origem", "Sem esquema", "Script", "Termo na URL", "evil.test", "javascript:"):
            assert gone not in content
        assert_term_in_no_address(response, "inexistente")
    with subtests.test("a group at the largest limit says so and links nothing with the term"):
        many = tuple(ProviderHit(label=f"Achado {index}", url=f"/o/x/{index}/") for index in range(25))
        with isolated_search_providers():
            register_search_provider(
                SearchProvider(
                    name="example_notes.many",
                    owner_app="example_notes",
                    label="Muitos",
                    search=lambda *, actor, term, limit: ProviderResults(hits=many),
                )
            )
            first = member.post(url, {"q": "inexistente"}).content.decode()
            assert "Achado 4" in first and "Achado 5" not in first and "Ver mais resultados" in first
            capped = member.post(url, {"q": "inexistente", "limit": "20", "group": "example_notes.many"})
        content = capped.content.decode()
        assert "Achado 19" in content and "Achado 20" not in content
        assert "Estes são os 20 primeiros resultados." in content and "Ver mais resultados" not in content
        assert "Abrir a lista" not in content  # Only a table has a list of its own.
        assert_term_in_no_address(capped, "inexistente")


def test_a_table_group_at_the_largest_limit_links_its_list_without_the_term(scenario, monkeypatch):
    from skeleton.records import search

    monkeypatch.setattr(search, "MAX_LIMIT", 2)  # Three readable notes match: the group is capped at two.
    admin = login(scenario.admin_a)
    response = admin.post(page(scenario.a), {"q": "contrato", "limit": "2", "group": KEY})
    content = response.content.decode()
    records = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    assert response.status_code == 200 and "Estes são os 2 primeiros resultados." in content
    assert f'<a href="{records}">Abrir a lista' in content and "Ver mais resultados" not in content
    assert_term_in_no_address(response, "contrato")


def test_header_search_box(scenario, subtests):
    member = login(scenario.member)
    dashboard = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
    with subtests.test("organization pages carry the box, sent by POST with the CSRF token"):
        content = member.get(dashboard).content.decode()
        box = re.search(r'<form class="header-search".*?</form>', content, re.DOTALL).group(0)
        assert f'method="post" action="{page(scenario.a)}"' in box and 'name="csrfmiddlewaretoken"' in box
        assert 'name="q"' in box and 'autocomplete="off"' in box
        assert f'class="header-link header-search-link" href="{page(scenario.a)}"' in content
    with subtests.test("the box searches from any page and leaves no term in an address"):
        csrf = login(scenario.member, enforce_csrf_checks=True)
        content = csrf.get(dashboard).content.decode()
        box = re.search(r'<form class="header-search".*?</form>', content, re.DOTALL).group(0)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', box).group(1)
        response = csrf.post(page(scenario.a), {"q": "contr", "csrfmiddlewaretoken": token}, HTTP_REFERER=dashboard)
        assert response.status_code == 200 and "Contrato de locação" in unmark(response.content.decode())
        assert_term_in_no_address(response, "contr")
    with subtests.test("home page does not"):
        assert BOX not in member.get(reverse("web:home")).content.decode()
    with subtests.test("a provider alone, without a marked table, brings the box"):
        with table_spec_override(KEY, global_search=None):
            assert BOX in member.get(dashboard).content.decode()  # example_notes.codes, gated by the read permission.
            assert BOX in login(scenario.admin_a).get(dashboard).content.decode()
            # No permission on the table and no members.view: no provider is for this person.
            assert BOX not in login(scenario.denied).get(dashboard).content.decode()
            content = member.post(page(scenario.a), {"q": "S-1"}).content.decode()
            assert "Anotações por código" in content and ">Anotações<" not in content[content.index("<main") :]
    with subtests.test("no marked table and no provider, no box"):
        with table_spec_override(KEY, global_search=None), isolated_search_providers(keep_existing=False):
            assert BOX not in member.get(dashboard).content.decode()
            assert BOX not in login(scenario.admin_a).get(dashboard).content.decode()
    with subtests.test("only the core's own provider: the box is for whom reads the member list"):
        with table_spec_override(KEY, global_search=None), isolated_search_providers():
            from skeleton.system import search_providers

            search_providers.unregister_search_provider(CODES)
            assert BOX not in member.get(dashboard).content.decode()
            assert BOX in login(scenario.admin_a).get(dashboard).content.decode()
    with subtests.test("the box costs no query"):
        member.get(dashboard)  # Warm the per-process caches.
        with CaptureQueriesContext(connection) as marked:
            member.get(dashboard)
        with table_spec_override(KEY, global_search=None):
            with CaptureQueriesContext(connection) as provider_only:
                member.get(dashboard)
            with isolated_search_providers(keep_existing=False):
                with CaptureQueriesContext(connection) as nothing:
                    member.get(dashboard)
        assert len(marked) == len(provider_only) == len(nothing)


def test_a_restricted_organization_still_searches(scenario):
    """The search only reads: its POST passes where every other POST is refused (#395, #1245)."""
    from skeleton.common.entitlements import NO_OPINION, AccessLevel, override_policy

    class Restricted:
        def entitled_apps(self, organization_id, app_labels):
            return dict.fromkeys(app_labels, True)

        def organization_access(self, organization_id):
            return AccessLevel.RESTRICTED if organization_id == scenario.a.pk else AccessLevel.ACTIVE

        def storage_quota(self, organization_id):
            return NO_OPINION

        def may_use_exempt_routes(self, organization_id, user):
            return False

    member = login(scenario.member)
    with override_policy(Restricted()):
        response = member.post(page(scenario.a), {"q": "contr"})
        assert response.status_code == 200 and "Contrato de locação" in unmark(response.content.decode())
        create = reverse("example_notes:home", kwargs={"organization_id": scenario.a.pk})
        assert member.post(create, {"code": "R-1", "title": "Recusada"}).status_code == 403
        api = reverse("api:search", kwargs={"organization_id": scenario.a.pk})
        assert member.get(api, {"q": "contr"}).status_code == 200
        assert member.post(api, {"q": "contr"}).status_code == 403  # Not the page: the exemption is not for it.


PALETTE = 'id="search-palette"'


def palette_url(organization):
    return reverse("web:search-palette", kwargs={"organization_id": organization.pk})


def test_command_palette(scenario, subtests):
    """The Ctrl K palette (#1257): drawn with the header box, searched by POST with CSRF into a fragment."""
    dashboard = reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})
    with subtests.test("the dialog comes with the header box and names its fragment route"):
        content = login(scenario.member).get(dashboard).content.decode()
        dialog = re.search(r'<dialog class="palette".*?</dialog>', content, re.DOTALL).group(0)
        assert f'data-palette-url="{palette_url(scenario.a)}"' in dialog
        assert f'method="post" action="{page(scenario.a)}"' in dialog and 'name="csrfmiddlewaretoken"' in dialog
        assert 'role="combobox"' in dialog and 'aria-controls="search-palette-results"' in dialog
        assert "data-palette-hint hidden" in content  # The shortcut hint shows only once site.js runs.
    with subtests.test("no box, no dialog and no shortcut hint"):
        with table_spec_override(KEY, global_search=None), isolated_search_providers(keep_existing=False):
            content = login(scenario.member).get(dashboard).content.decode()
            assert PALETTE not in content and "data-palette-hint" not in content
        assert PALETTE not in login(scenario.member).get(reverse("web:home")).content.decode()
    with subtests.test("POST with the CSRF token answers the groups as a fragment, without the shell"):
        csrf = login(scenario.member, enforce_csrf_checks=True)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', csrf.get(dashboard).content.decode()).group(1)
        response = csrf.post(palette_url(scenario.a), {"q": "contr", "csrfmiddlewaretoken": token})
        content = response.content.decode()
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert "<html" not in content and "app-header" not in content
        assert 'role="option"' in content and "Contrato de locação" in unmark(content)
        assert "Contrato confidencial" not in unmark(content) and "outra organização" not in content
        assert "<script>alert(1)</script>" not in content and "&lt;script&gt;" in content
        assert_term_in_no_address(response, "contr")
    with subtests.test("without the token the POST is refused"):
        assert (
            login(scenario.member, enforce_csrf_checks=True).post(palette_url(scenario.a), {"q": "contr"}).status_code
            == 403
        )
    with subtests.test("GET never searches"):
        assert login(scenario.member).get(palette_url(scenario.a), {"q": "contr"}).status_code == 405
    with subtests.test("a short term says how long it must be"):
        content = login(scenario.member).post(palette_url(scenario.a), {"q": "c"}).content.decode()
        assert "Use de 2 a 200 caracteres." in content and 'role="option"' not in content
    with subtests.test("no match"):
        assert (
            "Nenhum resultado." in login(scenario.member).post(palette_url(scenario.a), {"q": "zzzz"}).content.decode()
        )
    with subtests.test("another organization's route stays closed"):
        assert login(scenario.admin_a).post(palette_url(scenario.b), {"q": "contr"}).status_code == 404


def test_context_signals_render_on_search_page_and_palette(scenario, subtests):
    """Signals (#1382): pill badges and priority ordering on search.html and palette-results.html, escaped."""
    from skeleton.system.search_providers import HitBadge, SearchSignal, Signal, register_search_signal

    extra = scenario.create(scenario.a, owner=scenario.member, code="S-20", title="Contrato prioritário")
    member = login(scenario.member)
    with isolated_search_providers():
        register_search_signal(
            SearchSignal(
                name="example_notes.web_badge",
                owner_app="example_notes",
                concept=KEY,
                providers=(KEY,),
                annotate=lambda *, actor, refs: {
                    extra.pk: Signal(badge=HitBadge("Aguardando <script>x</script>", "warning"), weight=80),
                },
            )
        )
        with subtests.test("search page without JS shows the badge escaped and puts the weighted hit first"):
            response = member.post(page(scenario.a), {"q": "contrato"})
            content = response.content.decode()
            assert response.status_code == 200
            assert "badge badge-warning badge-dot" in content
            assert "Aguardando &lt;script&gt;x&lt;/script&gt;" in content
            assert "<script>x</script>" not in content
            assert unmark(content).index("Contrato prioritário") < unmark(content).index("Contrato de locação")
        with subtests.test("palette renders the weighted hit as the first option with its badge"):
            response = member.post(palette_url(scenario.a), {"q": "contrato"})
            content = response.content.decode()
            assert response.status_code == 200
            assert "badge badge-warning badge-dot" in content
            assert "Aguardando &lt;script&gt;x&lt;/script&gt;" in content
            first_option = re.search(r'<a class="palette-option" role="option"[^>]*>.*?</a>', content, re.DOTALL).group(
                0
            )
            assert "Contrato prioritário" in unmark(first_option)
            assert "badge-warning" in first_option


def unmark(html):
    """Mantém o teste do HTML e de escapes mesmo com destaques entre palavras."""
    return html.replace('<mark class="search-mark">', "").replace("</mark>", "")
