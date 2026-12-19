"""Text search on declared fields (#180) and in the reference picker (#181)."""

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from skeleton.system import registry
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"


@pytest.fixture
def scenario():

    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="search")
    scenario.create(scenario.a, owner=scenario.member, code="S-1", title="Contrato de locação")
    scenario.create(scenario.a, owner=scenario.member, code="S-2", title="Ação judicial trabalhista")
    scenario.create(scenario.a, owner=scenario.admin_a, code="S-3", title="Contrato confidencial", visibility="private")
    scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="Contrato da outra organização")
    return scenario


def search(user, organization, term):
    from skeleton.records.services import filter_records, record_queryset

    spec = registry.get_spec(KEY)
    with acting_as(user, organization):
        rows = filter_records(record_queryset(spec, user=user), spec, {"q": term})
        return [note.code for note in rows]


def test_full_text_finds_variations_and_ignores_accents(scenario):
    assert search(scenario.member, scenario.a, "contratos") == ["S-1"]  # Stem: contrato.
    assert search(scenario.member, scenario.a, "acao") == ["S-2", "S-1"]  # Without the accent.
    assert search(scenario.member, scenario.a, "LOCAÇÃO") == ["S-1"]


def test_search_never_crosses_the_authorization_or_the_organization(scenario):
    assert "S-3" not in search(scenario.member, scenario.a, "contrato")  # Private note of another owner.
    assert set(search(scenario.admin_a, scenario.a, "contrato")) == {"S-1", "S-3"}
    assert search(scenario.admin_b, scenario.b, "locação") == []
    client = Client()
    client.post(reverse("account_login"), {"login": scenario.member.email, "password": FIXTURE_PASSWORD})
    api = reverse("api:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    data = client.get(api, {"q": "contrato"}).json()
    assert data["count"] == 1 and [row["code"] for row in data["results"]] == ["S-1"]
    page = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    content = client.get(page, {"q": "contrato"}).content.decode()
    assert "S-1" in content and "S-2" not in content and "B-1" not in content


def test_every_word_matches_as_a_prefix(scenario):
    assert search(scenario.member, scenario.a, "contr") == ["S-1"]
    assert search(scenario.member, scenario.a, "contrato loc") == ["S-1"]
    assert search(scenario.member, scenario.a, "loc contrato") == ["S-1"]
    assert search(scenario.member, scenario.a, "trabalh") == ["S-2"]
    assert set(search(scenario.admin_a, scenario.a, "contr")) == {"S-1", "S-3"}
    assert search(scenario.admin_b, scenario.b, "contr") == ["B-1"]


def test_special_characters_and_stop_words_never_fail(scenario):
    for term in ("contr:* & !x | (y)", "d'agua", "a\\b", "<-> contr", "100%"):
        assert isinstance(search(scenario.member, scenario.a, term), list)
    assert search(scenario.member, scenario.a, "de") == []


def test_short_terms_and_tables_without_search_are_refused(scenario, monkeypatch):
    with pytest.raises(ValidationError):
        search(scenario.member, scenario.a, "a")
    with table_spec_override(KEY, search_fields=()):
        with pytest.raises(ValidationError):
            search(scenario.member, scenario.a, "contrato")


def test_search_fields_must_be_readable_non_sensitive_text(monkeypatch):

    from skeleton.system.checks import record_contract_checks

    with table_spec_override(KEY, search_fields=("body",)):
        assert any(error.id == "skeleton.E031" for error in record_contract_checks(None))


def test_label_search_escapes_like_wildcards(scenario, subtests):
    """Picker LIKE matches ``%``, ``_`` and ``\\`` literally (#912)."""
    from skeleton.records.services import record_queryset
    from skeleton.system import search as search_mod

    scenario.create(scenario.a, owner=scenario.member, code="P-1", title="50% desconto especial")
    scenario.create(scenario.a, owner=scenario.member, code="P-2", title="500 reais de entrada")
    scenario.create(scenario.a, owner=scenario.member, code="P-3", title="a_b literal")
    scenario.create(scenario.a, owner=scenario.member, code="P-4", title="axb diferente")
    spec = registry.get_spec(KEY)

    with acting_as(scenario.member, scenario.a):
        with subtests.test("percent literal"):
            rows = search_mod.apply_label_search(record_queryset(spec, user=scenario.member), "title", "50%")
            assert [row.code for row in rows] == ["P-1"]
        with subtests.test("underscore literal"):
            rows = search_mod.apply_label_search(record_queryset(spec, user=scenario.member), "title", "a_b")
            assert [row.code for row in rows] == ["P-3"]


def test_search_language_fragment_rank_and_isolation(scenario):
    scenario.create(scenario.a, owner=scenario.member, code="NF-2026-001234", title="Locação do contrato")
    scenario.create(scenario.a, owner=scenario.member, code="Contrato", title="Acordo")

    def find(term):
        return search(scenario.member, scenario.a, term)

    assert find("contrato")[0] == "Contrato"
    assert find('"contrato de locação"') == ["S-1"]
    assert find('"contrato de locação" -acordo OU "ação judicial" -trabalhista') == ["S-1"]
    assert set(find("locacao contratos")) == {"S-1", "NF-2026-001234"}
    assert find("1234") == ["NF-2026-001234"]
    assert "S-1" in find("cntrato")
    assert find("contrato -locação") == ["Contrato"]
    assert set(find("1234 OU acordo OU confidencial OU outra")) == {"NF-2026-001234", "Contrato"}
    assert find("de um") == []
    with pytest.raises(ValidationError, match="ao menos"):
        find("-locação")


def test_search_app_contract_and_live_route(scenario):
    from skeleton.records.services import record_queryset
    from skeleton.service_api import search_queryset

    spec = registry.get_spec(KEY)
    with acting_as(scenario.member, scenario.a):
        rows = record_queryset(spec, user=scenario.member)
        for name in ("owner", "owner__email", "body", "revision", "missing"):
            with pytest.raises(ValidationError):
                search_queryset(rows, fields=(name,), term="contrato")
        hits = search_queryset(rows.filter(code="S-1"), fields=("title",), term="contr OU acao")
        assert [row.code for row in hits] == ["S-1"]
    client = Client()
    client.post(reverse("account_login"), {"login": scenario.member.email, "password": FIXTURE_PASSWORD})
    endpoint = reverse("example_notes:search-options", kwargs={"organization_id": scenario.a.pk})
    response = client.post(endpoint, {"q": "contr"})
    assert [row["detail"] for row in response.json()["results"]] == ["S-1"]


def test_search_fuzz_and_stems(scenario):
    import random

    from django.db import connection

    from skeleton.common.text_match import stem

    rng = random.Random(1369)
    for _ in range(30):
        value = "abc" + "".join(rng.choices("áçxyz \\&|!:*()<>\"'%_-", k=20))
        try:
            search(scenario.member, scenario.a, value)
        except ValidationError:
            pass
    with acting_as(scenario.member, scenario.a), connection.cursor() as cursor:
        for word in ("faturas", "contratos", "faturamento", "locacao"):
            cursor.execute("SELECT tsvector_to_array(to_tsvector('portuguese',%s))", [word])
            assert cursor.fetchone()[0] == [stem(word)]


def test_search_web_count_and_pagination_use_only_authorized_matches(scenario):
    for n in range(25):
        scenario.create(scenario.a, owner=scenario.member, code=f"P-{n:02}", title="Contrato de aluguel")
    client = Client()
    client.force_login(scenario.member)
    page = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    seen = set()
    for number, size in ((1, 25), (2, 1)):
        response = client.get(page, {"q": "contrato OU confidencial", "page": number})
        rows = response.context["rows"]
        assert rows.paginator.count == 26 and len(rows) == size
        seen.update(row.code for row in rows)
    assert seen == {"S-1", *(f"P-{n:02}" for n in range(25))}


def test_fragment_page_loads_body_only_for_the_authorized_page(scenario):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    scenario.create(scenario.a, owner=scenario.member, code="NF-001234", title="Nota pública")
    scenario.create(scenario.b, owner=scenario.admin_b, code="NF-001234", title="Outra organização")
    client = Client()
    client.force_login(scenario.member)
    page = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
    with CaptureQueriesContext(connection) as captured:
        response = client.get(page, {"q": "1234"})
    rows = response.context["rows"]
    assert rows.paginator.count == 1
    assert [row.title for row in rows] == ["Nota pública"]
    queries = [q["sql"] for q in captured if 'FROM "example_notes_note"' in q["sql"] and "to_tsvector" in q["sql"]]
    assert len(queries) == 2
    assert '"body"' not in queries[0] and "LIMIT 25" in queries[0]
    assert '"body"' in queries[1] and '"sysid" IN' in queries[1]
