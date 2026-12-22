"""Document templates shipped by apps (#1189): offered where the app is effective, issued and copied."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.urls import reverse

from skeleton.documents import app_templates, services
from skeleton.documents import templates as template_service
from skeleton.documents.models import Document, DocumentTemplate
from skeleton.service_api.documents import DocumentService
from skeleton.system.app_registry import AppDocumentTemplateDeclaration
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"
MODEL = "org.skeleton.example-notes.recibo"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def manifest(directory):
    return SimpleNamespace(
        app_label="example_notes",
        app_id="org.skeleton.example-notes",
        label="Anotações",
        document_templates=(AppDocumentTemplateDeclaration("recibo", str(directory)),),
    )


@pytest.fixture
def model(tmp_path, monkeypatch):
    """One model of the example app, put in the registry of app templates as the loader builds it."""
    directory = tmp_path / "recibo"
    directory.mkdir()
    (directory / "document-template.json").write_text(
        json.dumps(
            {
                "name": "Recibo da app",
                "page_size": "A5",
                "header_markdown": "**{organizacao}**",
                "body_markdown": "Recibo da anotação {codigo}.",
            }
        ),
        encoding="utf-8",
    )
    (directory / "logo.png").write_bytes(PNG)
    template, message = app_templates.check_declared_template(
        manifest(directory), manifest(directory).document_templates[0]
    )
    assert template is not None, message
    monkeypatch.setitem(app_templates._CACHE, "templates", {template.id: template})
    return template


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="doc-app-templates")


@pytest.fixture
def renders(monkeypatch):
    from skeleton.documents import rendering

    calls = []

    def fake(spec, **kwargs):
        calls.append({"spec": spec, **kwargs})
        return rendering.RenderedPdf(b"%PDF-1.7 app", 1)

    monkeypatch.setattr(rendering, "render_pdf", fake)
    return calls


def test_the_model_is_offered_issued_with_its_images_and_copied(scenario, model, renders):
    record = scenario.create(scenario.a, owner=scenario.member, code="AT-1", title="T")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        offered = service.list_templates(actor=actor, table_key=TABLE)
        assert [(item.code, item.source, item.name) for item in offered] == [(MODEL, "app", "Recibo da app")]
        info = service.issue(actor=actor, table_key=TABLE, record_id=record.pk, template=MODEL, title="Recibo")
    run_pending_jobs()
    assert renders[0]["spec"].page_size == "A5" and renders[0]["body_markdown"] == "Recibo da anotação {codigo}."
    assert renders[0]["assets"]["logo"].content == PNG
    with system_context(reason="test:doc-app", organization_id=scenario.a.pk):
        document = Document.objects.get(pk=info.sysid)
    assert document.template_id is None and document.template_code == MODEL and document.state == "available"
    with acting_as(scenario.admin_a, scenario.a) as admin:
        copy = template_service.copy_app_template(actor=admin, model_id=MODEL)
    assert (copy.code, copy.based_on, copy.page_size, copy.logo_type) == ("recibo", MODEL, "A5", "image/png")
    assert copy.logo_key.startswith(f"org/{scenario.a.pk}/documents/")
    with acting_as(scenario.admin_a, scenario.a) as admin:
        again = template_service.copy_app_template(actor=admin, model_id=MODEL)
    assert again.code == "recibo-2"
    with acting_as(scenario.member, scenario.a) as actor:
        codes = [item.code for item in service.list_templates(actor=actor, table_key=TABLE)]
        assert codes == ["recibo", "recibo-2"]  # The copies take the model's place.
        resolved = services.resolve_template(services.document_spec(TABLE), MODEL)
        assert resolved.template is not None and resolved.template.pk == copy.pk


def test_without_the_app_effective_there_is_no_model(scenario, model, monkeypatch):
    monkeypatch.setattr(app_templates, "_effective", lambda label: False)
    record = scenario.create(scenario.a, owner=scenario.member, code="AT-2", title="T")
    with acting_as(scenario.member, scenario.a) as actor:
        assert DocumentService().list_templates(actor=actor, table_key=TABLE) == ()
        with pytest.raises(Exception) as error:
            DocumentService().issue(actor=actor, table_key=TABLE, record_id=record.pk, template=MODEL, title="X")
        assert type(error.value).__name__ == "InvalidInput"
    with acting_as(scenario.admin_a, scenario.a) as admin, pytest.raises(DocumentTemplate.DoesNotExist):
        template_service.copy_app_template(actor=admin, model_id=MODEL)


def test_a_member_cannot_copy_and_the_page_copies_with_csrf(scenario, model):
    from django.core.exceptions import PermissionDenied

    with acting_as(scenario.member, scenario.a) as actor, pytest.raises(PermissionDenied):
        template_service.copy_app_template(actor=actor, model_id=MODEL)
    listing = reverse("documents:templates", kwargs={"organization_id": scenario.a.pk})
    copy_url = reverse("documents:app-template-copy", kwargs={"organization_id": scenario.a.pk, "model_id": MODEL})
    client = support.login(scenario.admin_a, password=FIXTURE_PASSWORD)
    page = client.get(listing).content.decode()
    assert "Prontos nos aplicativos" in page and copy_url in page
    assert client.post(copy_url).status_code == 403
    response = client.post(copy_url, {"csrfmiddlewaretoken": client.cookies["csrftoken"].value})
    with system_context(reason="test:doc-app", organization_id=scenario.a.pk):
        copy = DocumentTemplate.objects.get(based_on=MODEL)
    assert response.status_code == 302 and str(copy.pk) in response["Location"]
    assert "Ver a cópia" in client.get(listing).content.decode()
    member = support.login(scenario.member, password=FIXTURE_PASSWORD)
    member.get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk}))
    token = member.cookies["csrftoken"].value
    assert member.post(copy_url, {"csrfmiddlewaretoken": token}).status_code in (403, 404)


def test_an_invalid_model_is_reported_by_e064(tmp_path):
    directory = tmp_path / "ruim"
    directory.mkdir()
    (directory / "document-template.json").write_text(
        json.dumps({"name": "Ruim", "body_markdown": "Oi {campo_que_ninguem_declara}"}), encoding="utf-8"
    )
    problems = app_templates.declared_template_problems(manifest(directory))
    assert len(problems) == 1 and problems[0][0] == "recibo"
