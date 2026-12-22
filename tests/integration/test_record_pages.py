"""The generic pages of a record say what it is (#1488): lists, search, forms, picker and catalog."""

import re

import pytest
from django.urls import reverse

from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="record-pages")


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def url(name, organization, **kwargs):
    return reverse(f"web:{name}", kwargs={"organization_id": organization.pk, **kwargs})


def test_the_list_says_where_it_searches_and_keeps_the_term_out_of_the_address(scenario, subtests):
    for number in range(27):
        scenario.create(scenario.a, owner=scenario.member, code=f"C-{number}", title=f"Contrato {number}")
    scenario.create(scenario.a, owner=scenario.member, code="X-1", title="Recibo solto")
    scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="Contrato de fora")
    client, address = login(scenario.member), url("records", scenario.a, table_key=KEY)
    html = client.get(address).content.decode()
    assert 'placeholder="Buscar por código e título"' in html and "Recibo solto" not in html.split("<main")[0]
    with subtests.test("the search posts its term and pages by post"):
        html = client.post(address, {"q": "contrato"}).content.decode()
        assert "Recibo solto" not in html and "Contrato de fora" not in html
        assert not re.search(r'(?:href|action)="[^"]*contrato', html, re.IGNORECASE)
        assert 'name="page" value="2"' in html
        second = client.post(address, {"q": "contrato", "page": "2"}).content.decode()
        assert "<strong>26–27</strong>" in second
    with subtests.test("the export takes the search being shown"):
        form = re.search(r'<form id="records-export".*?</form>', html, re.DOTALL).group(0)
        assert '<input type="hidden" name="q" value="contrato">' in form
    with subtests.test("nothing else is accepted, and a table without search takes no post"):
        assert client.post(address, {"q": "contrato", "owner": "x"}).status_code == 400
        assert client.post(address, {"q": "contrato", "page": "0"}).status_code == 400
        with table_spec_override(KEY, search_fields=()):
            assert "records-search" not in client.get(address).content.decode()
            assert client.post(address, {"q": "contrato"}).status_code == 400
    with subtests.test("without permission the search answers like the list"):
        assert login(scenario.denied).post(address, {"q": "contrato"}).status_code == 403
        assert login(scenario.admin_b).post(address, {"q": "contrato"}).status_code == 404


def test_the_forms_name_the_record(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="C-9", title="Contrato da sala")
    client = login(scenario.admin_a)
    page = client.get(url("record", scenario.a, table_key=KEY, sysid=note.pk)).content.decode()
    assert '<p class="page-description">Código C-9</p>' in page
    # Removing left the header for the "…" menu.
    remove = url("record-delete", scenario.a, table_key=KEY, sysid=note.pk)
    assert f'<a class="nav-link menu-item-danger" href="{remove}">' in page
    audit = url("audit", scenario.a) + f"?record_sysid={note.pk}"
    assert f'href="{audit}"' in page
    page = client.get(url("record-edit", scenario.a, table_key=KEY, sysid=note.pk)).content.decode()
    assert "<h1>Editar Contrato da sala</h1>" in page and "Salvar registro</button>" in page
    record = url("record", scenario.a, table_key=KEY, sysid=note.pk)
    assert f'<li><a href="{record}">Contrato da sala</a></li>' in page
    assert "<h1>Criar registro</h1>" in client.get(url("record-create", scenario.a, table_key=KEY)).content.decode()
    assert "<h1>Remover Contrato da sala</h1>" in client.get(remove).content.decode()


def test_the_audit_link_of_the_record_needs_the_audit_permission(scenario):
    from skeleton.access.models import TablePermission
    from skeleton.tenancy.context import system_context

    note = scenario.create(scenario.a, owner=scenario.member, code="C-8", title="Contrato")
    with system_context(reason="test:record-pages", organization_id=scenario.a.pk):
        TablePermission.objects.filter(table__model_label=KEY, action="audit").delete()
    page = login(scenario.member).get(url("record", scenario.a, table_key=KEY, sysid=note.pk)).content.decode()
    assert "Ver tudo na Auditoria" not in page


def test_the_picker_says_what_is_chosen_and_names_people(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="C-7", title="Contrato da sala")
    address = url("reference-picker", scenario.a, table_key=KEY, field_name="owner")
    client = login(scenario.admin_a)
    page = client.get(address, {"record": str(note.pk), "access": "1"}).content.decode()
    assert "<h1>Escolher responsável</h1>" in page and "Para “Contrato da sala”." in page
    assert "Só aparecem as pessoas que você pode ver." in page and "UUID" not in page
    assert f'data-reference-choice="{scenario.member.pk}"' in page
    assert f'<span class="cell-primary">{scenario.member.pk}</span>' not in page
    assert scenario.admin_b.email not in page and str(scenario.admin_b.pk) not in page


def test_the_catalog_counts_only_what_the_person_reads(scenario):
    for number in range(3):
        scenario.create(scenario.a, owner=scenario.admin_a, code=f"P-{number}", title="T", visibility="private")
    scenario.create(scenario.a, owner=scenario.member, code="M-1", title="T")
    scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="T")
    address = url("catalog", scenario.a)
    page = login(scenario.member).get(address).content.decode()
    assert '<span class="link-card-text">1 registro</span>' in page
    assert reverse("transfer:import-start", kwargs={"organization_id": scenario.a.pk}) in page
    assert '<span class="link-card-text">4 registros</span>' in login(scenario.admin_a).get(address).content.decode()
    assert login(scenario.admin_b).get(address).status_code == 404
    assert KEY not in login(scenario.denied).get(address).content.decode()


def test_the_catalog_count_is_bounded(scenario, monkeypatch):
    from skeleton.web import views

    monkeypatch.setattr(views, "CATALOG_COUNT_LIMIT", 2)
    for number in range(4):
        scenario.create(scenario.a, owner=scenario.member, code=f"L-{number}", title="T")
    assert "Mais de 2 registros" in login(scenario.member).get(url("catalog", scenario.a)).content.decode()
