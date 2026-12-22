"""REST global search: ``GET /api/v1/o/<org>/search/`` (#582), with the search providers of apps (#1245)."""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"
CODES = "example_notes.codes"
NOTE_READ = "example_notes.note:read"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="global-search-api")
    scenario.locacao = scenario.create(scenario.a, owner=scenario.member, code="S-1", title="Contrato de locação")
    scenario.create(scenario.a, owner=scenario.member, code="S-2", title="Ação judicial trabalhista")
    scenario.create(scenario.a, owner=scenario.admin_a, code="S-3", title="Contrato confidencial", visibility="private")
    scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="Contrato da outra organização")
    return scenario


def login(user):
    client = Client()
    client.post(reverse("account_login"), {"login": user.email, "password": FIXTURE_PASSWORD})
    return client


def url(organization):
    return reverse("api:search", kwargs={"organization_id": organization.pk})


def token_client(user, scopes):
    from skeleton.integrations.tokens.services import issue_personal_token
    from skeleton.tenancy.context import request_context

    with request_context(actor=user, request_id=uuid4(), source="test:global-search-api"):
        issued = issue_personal_token(
            actor=user, name="CLI", scopes=list(scopes), expires_at=timezone.now() + timedelta(days=1)
        )
    return Client(HTTP_AUTHORIZATION=f"Bearer {issued.text}")


def labels(response):
    return {item["label"] for group in response.json()["results"] for item in group["items"]}


def test_session_search(scenario, subtests):
    member = login(scenario.member)
    with subtests.test("authorized member, prefix of the last word"):
        response = member.get(url(scenario.a), {"q": "contr"})
        assert response.status_code == 200 and response.headers["X-Request-ID"]
        record = reverse(
            "web:record", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": scenario.locacao.pk}
        )
        assert response.json() == {
            "results": [
                {
                    "key": KEY,
                    "table_key": KEY,
                    "label": "Anotações",
                    "has_more": False,
                    "items": [
                        {
                            "sysid": str(scenario.locacao.pk),
                            "label": "Contrato de locação",
                            "url": record,
                            "detail": "",
                            "badges": [],
                        }
                    ],
                }
            ]
        }
    with subtests.test("limit and has_more"):
        admin = login(scenario.admin_a)
        group = admin.get(url(scenario.a), {"q": "contrato", "limit": "1"}).json()["results"][0]
        assert len(group["items"]) == 1 and group["has_more"] is True
        assert labels(admin.get(url(scenario.a), {"q": "contrato"})) == {"Contrato de locação", "Contrato confidencial"}
    with subtests.test("no match"):
        response = member.get(url(scenario.a), {"q": "inexistente"})
        assert response.status_code == 200 and response.json() == {"results": []}
    with subtests.test("A/B and private of another person"):
        assert "Contrato da outra organização" not in labels(member.get(url(scenario.a), {"q": "contrato"}))
        assert "Contrato confidencial" not in labels(member.get(url(scenario.a), {"q": "contrato"}))
        assert labels(member.get(url(scenario.b), {"q": "contrato"})) == {"Contrato da outra organização"}
    with subtests.test("default deny"):
        response = login(scenario.denied).get(url(scenario.a), {"q": "contrato"})
        assert response.status_code == 200 and response.json() == {"results": []}
    for params in (
        {},
        {"q": "a"},
        {"q": "x" * 201},
        {"q": "contr", "limit": "0"},
        {"q": "contr", "limit": "21"},
        {"q": "contr", "limit": "abc"},
        {"q": "contr", "page": "1"},
        {"q": ["contr", "loc"]},
    ):
        with subtests.test("invalid", params=params):
            response = member.get(url(scenario.a), params)
            assert response.status_code == 400 and response.json()["code"] == "invalid_filter"
    with subtests.test("POST is not allowed"):
        assert member.post(url(scenario.a), {}, content_type="application/json").status_code == 405
    with subtests.test("anonymous"):
        response = Client().get(url(scenario.a), {"q": "contrato"})
        assert response.status_code in {401, 403} and "results" not in response.json()
    with subtests.test("no membership in the organization"):
        assert login(scenario.outsider).get(url(scenario.a), {"q": "contrato"}).status_code == 404


def test_token_scopes_limit_the_tables(scenario):
    reader = token_client(scenario.member, [NOTE_READ])
    assert labels(reader.get(url(scenario.a), {"q": "contrato"})) == {"Contrato de locação"}
    writer = token_client(scenario.member, ["example_notes.note:create"])
    response = writer.get(url(scenario.a), {"q": "contrato"})
    assert response.status_code == 200 and response.json() == {"results": []}


def groups_by_key(response):
    assert response.status_code == 200
    return {group["key"]: group for group in response.json()["results"]}


def test_provider_group_of_the_example_app(scenario, subtests):
    """``example_notes.codes``: the note by its exact code, opening the app's own page (#1245)."""
    member = login(scenario.member)
    note = reverse("example_notes:note", kwargs={"organization_id": scenario.a.pk, "note_id": scenario.locacao.pk})
    with subtests.test("group of the provider: no table_key, no sysid, with detail and the app's address"):
        response = member.get(url(scenario.a), {"q": "S-1"})
        results = response.json()["results"]
        assert results[0] == {
            "key": CODES,
            "label": "Anotações por código",
            "has_more": False,
            "items": [{"label": "Contrato de locação", "url": note, "detail": "S-1", "badges": []}],
        }
        records = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
        assert not note.startswith(records) and member.get(note).status_code == 200  # Never the generic record page.
    with subtests.test("in its order, before the group of the table"):
        scenario.create(scenario.a, owner=scenario.member, code="alfa", title="Alfa em andamento")
        assert list(groups_by_key(member.get(url(scenario.a), {"q": "alfa"}))) == [CODES, KEY]
    with subtests.test("A/B and private of another person"):
        assert CODES not in groups_by_key(member.get(url(scenario.a), {"q": "B-1"}))
        assert CODES not in groups_by_key(member.get(url(scenario.a), {"q": "S-3"}))
        assert CODES in groups_by_key(login(scenario.admin_a).get(url(scenario.a), {"q": "S-3"}))
    with subtests.test("default deny"):
        response = login(scenario.denied).get(url(scenario.a), {"q": "S-1"})
        assert response.status_code == 200 and response.json() == {"results": []}
    with subtests.test("application disabled"):
        with scenario.application_disabled():
            assert member.get(url(scenario.a), {"q": "S-1"}).json() == {"results": []}
    with subtests.test("token with the scope of the table"):
        reader = token_client(scenario.member, [NOTE_READ])
        assert groups_by_key(reader.get(url(scenario.a), {"q": "S-1"}))[CODES]["items"][0]["url"] == note
    with subtests.test("token without the scope of the table: the provider returns nothing"):
        writer = token_client(scenario.member, ["example_notes.note:create"])
        response = writer.get(url(scenario.a), {"q": "S-1"})
        assert response.status_code == 200 and response.json() == {"results": []}


def test_a_failing_provider_does_not_fail_the_request(scenario):
    from skeleton.system.search_providers import SearchProvider, register_search_provider
    from skeleton.testing.registries import isolated_search_providers

    def broken(*, actor, term, limit):
        raise RuntimeError(f"failed for {term}")

    with isolated_search_providers():
        register_search_provider(
            SearchProvider(name="example_notes.broken", owner_app="example_notes", label="Quebrado", search=broken)
        )
        response = login(scenario.member).get(url(scenario.a), {"q": "contrato"})
    assert response.status_code == 200 and list(groups_by_key(response)) == [KEY]
    assert "failed for" not in response.content.decode()


def test_people_group_needs_the_member_list(scenario, subtests):
    """A session of who reads the member list finds a member; a token never has the capability."""
    with subtests.test("administrator"):
        people = groups_by_key(login(scenario.admin_a).get(url(scenario.a), {"q": "denied@"}))["skeleton.people"]
        assert people["label"] == "Pessoas" and "table_key" not in people
        # Without a name the person is shown by the e-mail, not repeated in the detail; the role says who she is (#1484).
        assert [(item["label"], item["detail"]) for item in people["items"]] == [(scenario.denied.email, "Membro")]
        assert all("sysid" not in item and item["url"].startswith("/") for item in people["items"])
    with subtests.test("member without members.view"):
        assert login(scenario.member).get(url(scenario.a), {"q": "denied@"}).json() == {"results": []}
    with subtests.test("token of the administrator"):
        token = token_client(scenario.admin_a, [NOTE_READ])
        assert token.get(url(scenario.a), {"q": "denied@"}).json() == {"results": []}


def test_operation_is_in_the_openapi_schema(scenario):
    schema = login(scenario.member).get(reverse("api:openapi")).json()
    operation = schema["paths"]["/api/v1/o/{organization_id}/search/"]["get"]
    assert {parameter["name"] for parameter in operation["parameters"]} >= {"q", "limit"}
    assert "x-skeleton-undocumented" not in operation
    group = operation["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["results"]["items"]
    assert set(group["properties"]) == {"key", "table_key", "label", "has_more", "items"}
    assert "table_key" not in group["required"] and "key" in group["required"]  # Added, never removed (#1245).
    item = group["properties"]["items"]["items"]
    assert set(item["properties"]) == {"sysid", "label", "url", "detail", "badges"} and "sysid" not in item["required"]


def test_context_signals_in_rest_response(scenario):
    """REST search (#1382): exposes badges without exposing internal weight, ordered by max weight."""
    from skeleton.system.search_providers import HitBadge, SearchSignal, Signal, register_search_signal
    from skeleton.testing.registries import isolated_search_providers

    extra = scenario.create(scenario.a, owner=scenario.member, code="S-99", title="Contrato prioritário")
    member = login(scenario.member)
    with isolated_search_providers():
        register_search_signal(
            SearchSignal(
                name="example_notes.api_signal",
                owner_app="example_notes",
                concept=KEY,
                providers=(KEY,),
                annotate=lambda *, actor, refs: {
                    extra.pk: Signal(badge=HitBadge("Aguardando", "warning"), weight=80),
                },
            )
        )
        response = member.get(url(scenario.a), {"q": "contrato"})
    assert response.status_code == 200
    items = groups_by_key(response)[KEY]["items"]
    assert items[0]["label"] == "Contrato prioritário"
    assert items[0]["badges"] == [{"text": "Aguardando", "tone": "warning"}]
    assert "weight" not in items[0]
    assert items[1]["badges"] == []
