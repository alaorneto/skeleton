"""Documents on the record's page (#1188): the deferred panel and the page to issue one."""

from __future__ import annotations

import pytest
from django.urls import reverse

from skeleton.documents import templates as template_service
from skeleton.documents.models import Document
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="doc-pages")
    with acting_as(scenario.admin_a, scenario.a) as actor:
        for code, name in (("declaracao", "Declaração"), ("recibo", "Recibo")):
            template_service.create_template(
                actor=actor,
                data={"code": code, "name": name, "body_markdown": f"{name} da anotação {{codigo}}."},
            )
    return scenario


@pytest.fixture
def renders(monkeypatch):
    from skeleton.documents import rendering

    monkeypatch.setattr(rendering, "render_pdf", lambda spec, **kwargs: rendering.RenderedPdf(b"%PDF-1.7 page", 1))


def urls(organization, record):
    kwargs = {"organization_id": organization.pk, "table_key": TABLE, "sysid": record.pk}
    return (
        reverse("web:record", kwargs=kwargs),
        reverse("documents:record-panel", kwargs=kwargs),
        reverse("documents:issue", kwargs=kwargs),
    )


def documents_of(organization, record):
    with system_context(reason="test:doc-pages", organization_id=organization.pk):
        return list(Document.objects.filter(target_sysid=record.pk))


def test_the_record_page_defers_the_panel_and_the_panel_lists_documents(scenario, renders):
    record = scenario.create(scenario.a, owner=scenario.member, code="P-1", title="Nota")
    detail, panel, issue = urls(scenario.a, record)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    page = client.get(detail).content.decode()
    assert panel in page and "Documentos" in page
    body = client.get(panel).content.decode()
    assert "Nenhum documento emitido." in body and issue in body
    from skeleton.documents import services

    with acting_as(scenario.member, scenario.a) as actor:
        document = services.issue(
            actor=actor, table_key=TABLE, record_sysid=record.pk, template="recibo", title="Recibo <i>1</i>"
        )
    run_pending_jobs()
    body = client.get(panel).content.decode()
    assert "Recibo &lt;i&gt;1&lt;/i&gt;" in body
    assert reverse("documents:document", kwargs={"organization_id": scenario.a.pk, "document_id": document.pk}) in body
    page = client.get(
        reverse("documents:document", kwargs={"organization_id": scenario.a.pk, "document_id": document.pk})
    ).content.decode()
    assert detail in page
    # Which model it came from and who issued it (#1488), with the file's data in a list.
    assert '<p class="page-description">Recibo · emitido por ' in page
    assert "<dt>Páginas</dt><dd>1</dd>" in page and "Baixar PDF" in page
    # Opened as a page of its own, the panel says whose documents they are.
    alone = client.get(panel).content.decode()
    assert "<h1>Documentos de Nota</h1>" in alone and f'<li><a href="{detail}">Nota</a></li>' in alone


def test_a_reader_without_update_sees_the_panel_without_the_button(scenario):
    shared = scenario.create(scenario.a, owner=scenario.admin_a, code="P-2", title="T", visibility="organization")
    _, panel, issue = urls(scenario.a, shared)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    body = client.get(panel).content.decode()
    assert "Nenhum documento emitido." in body and issue not in body
    assert client.get(issue).status_code == 403


def test_other_organizations_and_denied_people_get_404(scenario):
    record = scenario.create(scenario.a, owner=scenario.member, code="P-3", title="T")
    _, panel, issue = urls(scenario.a, record)
    for user in (scenario.admin_b, scenario.denied):
        client = support.login(user, password=FIXTURE_PASSWORD)
        assert client.get(panel).status_code == 404 and client.get(issue).status_code == 404


def test_choose_a_template_write_and_issue(scenario, renders):
    record = scenario.create(scenario.a, owner=scenario.member, code="P-4", title="T")
    _, _, issue = urls(scenario.a, record)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    choice = client.get(issue).content.decode()
    assert f"{issue}?template=declaracao" in choice and f"{issue}?template=recibo" in choice
    assert client.get(f"{issue}?template=inexistente").status_code == 400
    form = client.get(f"{issue}?template=recibo").content.decode()
    assert "Recibo da anotação {codigo}." in form and 'name="body_markdown"' in form
    token = client.cookies["csrftoken"].value
    data = {"template": "recibo", "title": "Recibo final", "number": "R-9", "body_markdown": "Recebi {codigo}."}
    assert client.post(issue, data).status_code == 403
    invalid = client.post(issue, {**data, "body_markdown": "Oi {nada}", "csrfmiddlewaretoken": token})
    assert invalid.status_code == 400 and documents_of(scenario.a, record) == []
    response = client.post(issue, {**data, "csrfmiddlewaretoken": token})
    [document] = documents_of(scenario.a, record)
    assert response.status_code == 302 and response["Location"] == reverse(
        "documents:document", kwargs={"organization_id": scenario.a.pk, "document_id": document.pk}
    )
    assert (document.state, document.title, document.number, document.body_markdown) == (
        "pending",
        "Recibo final",
        "R-9",
        "Recebi {codigo}.",
    )
    run_pending_jobs()
    assert documents_of(scenario.a, record)[0].state == "available"
