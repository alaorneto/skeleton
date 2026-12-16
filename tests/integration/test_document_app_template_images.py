"""Images in the texts of document models shipped by apps (#1393): issue, read route, PDF and "Usar como base"."""

from __future__ import annotations

import hashlib
import io
import json
from types import SimpleNamespace

import pytest
from django.urls import reverse

from skeleton.common.links import model_image_path, template_image_path
from skeleton.documents import app_templates, services
from skeleton.documents import templates as template_service
from skeleton.documents.models import Document, DocumentTemplate, DocumentTemplateImage
from skeleton.system.app_registry import AppDocumentTemplateDeclaration
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"
MODEL = "org.skeleton.example-notes.laudo"
pytest.importorskip("PIL")


def png(color=(180, 20, 20), size=(60, 30)):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


SEAL = png()


def manifest(directory):
    return SimpleNamespace(
        app_label="example_notes",
        app_id="org.skeleton.example-notes",
        label="Anotações",
        document_templates=(AppDocumentTemplateDeclaration("laudo", str(directory)),),
    )


def load(directory):
    template, message = app_templates.check_declared_template(
        manifest(directory), manifest(directory).document_templates[0]
    )
    assert template is not None, message
    return template


@pytest.fixture
def directory(tmp_path):
    directory = tmp_path / "laudo"
    (directory / "images").mkdir(parents=True)
    (directory / "document-template.json").write_text(
        json.dumps(
            {
                "name": "Laudo da app",
                "footer_markdown": "![Selo](model-image:selo) Página {pagina}",
                "body_markdown": "Laudo da anotação {codigo}.\n\n![Selo](model-image:selo)",
            }
        ),
        encoding="utf-8",
    )
    (directory / "images" / "selo.png").write_bytes(SEAL)
    return directory


@pytest.fixture
def model(directory, monkeypatch):
    template = load(directory)
    monkeypatch.setitem(app_templates._CACHE, "templates", {template.id: template})
    return template


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="doc-app-template-images")


@pytest.fixture
def renders(monkeypatch):
    from skeleton.documents import rendering

    calls = []

    def fake(spec, **kwargs):
        calls.append(kwargs)
        return rendering.RenderedPdf(b"%PDF-1.7 app images", 2)

    monkeypatch.setattr(rendering, "render_pdf", fake)
    return calls


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD)


def image_url(organization, name="selo", model_id=MODEL):
    return reverse(
        "documents:model-text-image",
        kwargs={"organization_id": organization.pk, "model_id": model_id, "name": name},
    )


def issue(scenario, record, user=None):
    with acting_as(user or scenario.member, scenario.a) as actor:
        return services.issue(actor=actor, table_key=TABLE, record_sysid=record.pk, template=MODEL, title="Laudo")


def test_the_loader_keeps_the_images_and_e064_refuses_an_unknown_citation(directory):
    template = load(directory)
    assert template.text_images == (
        ("selo", "images/selo.png", "image/png", len(SEAL), hashlib.sha256(SEAL).hexdigest()),
    )
    data = json.loads((directory / "document-template.json").read_text(encoding="utf-8"))
    data["body_markdown"] = "![x](model-image:outra)"
    (directory / "document-template.json").write_text(json.dumps(data), encoding="utf-8")
    ((slug, message),) = app_templates.declared_template_problems(manifest(directory))
    assert slug == "laudo" and message.startswith("unknown_image")


def test_the_issue_page_and_the_route_show_the_images_where_the_app_is_effective(scenario, model, monkeypatch):
    record = scenario.create(scenario.a, owner=scenario.member, code="AI-1", title="T")
    path = model_image_path(scenario.a.pk, MODEL, "selo")
    member = login(scenario.member)
    page = member.get(
        reverse("documents:issue", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE, "sysid": record.pk}),
        {"template": MODEL},
    ).content.decode()
    assert path in page and "model-image:" not in page
    shown = member.get(image_url(scenario.a))
    assert shown.status_code == 200 and shown.content == SEAL
    assert shown["Content-Type"] == "image/png" and shown["Content-Disposition"] == "inline"
    assert shown["Cache-Control"] == "private, no-cache" and shown["X-Content-Type-Options"] == "nosniff"
    assert shown["Content-Security-Policy"] == "sandbox"
    assert member.get(image_url(scenario.a), HTTP_IF_NONE_MATCH=shown["ETag"]).status_code == 304
    assert member.get(image_url(scenario.a, name="outra")).status_code == 404
    assert member.get(image_url(scenario.a, model_id="org.other.app.laudo")).status_code == 404
    # A member of another organization does not read through this organization's route.
    assert login(scenario.admin_b).get(image_url(scenario.a)).status_code in (403, 404)
    # Once the app is not effective, the images stop being served, also for the 304.
    monkeypatch.setattr(app_templates, "_effective", lambda label: False)
    assert member.get(image_url(scenario.a)).status_code == 404
    assert member.get(image_url(scenario.a), HTTP_IF_NONE_MATCH=shown["ETag"]).status_code == 404


def test_the_pdf_gets_the_images_of_the_package_and_the_seal_records_them(scenario, model, renders):
    from skeleton.records.sealing import verify_seal

    record = scenario.create(scenario.a, owner=scenario.member, code="AI-2", title="T")
    path = model_image_path(scenario.a.pk, MODEL, "selo")
    document = issue(scenario, record)
    digest = hashlib.sha256(SEAL).hexdigest()
    assert document.template_snapshot["app_images"] == [
        {"name": "selo", "type": "image/png", "size": len(SEAL), "sha256": digest}
    ]
    assert document.template_snapshot["footer_markdown"] == f"![Selo]({path}) Página {{pagina}}"
    assert path in document.body_markdown
    run_pending_jobs()
    (call,) = renders
    assert list(call["images"]) == [path] and call["images"][path].content == SEAL
    assert call["footer_markdown"] == f"![Selo]({path}) Página {{pagina}}"
    with system_context(reason="test:app-images", organization_id=scenario.a.pk):
        document = Document.objects.get(pk=document.pk)
        assert document.state == "available"
        assert document.images == [{"name": "selo", "sha256": digest, "kind": "model"}]
        assert verify_seal(document)


@pytest.mark.parametrize("change", ["bytes_changed", "app_not_effective"])
def test_a_changed_package_or_an_app_no_longer_effective_fails_the_job(
    scenario, model, renders, directory, monkeypatch, change
):
    record = scenario.create(scenario.a, owner=scenario.member, code="AI-3", title="T")
    document = issue(scenario, record)
    if change == "bytes_changed":
        (directory / "images" / "selo.png").write_bytes(png((0, 0, 0)))
    else:
        monkeypatch.setattr(app_templates, "_effective", lambda label: False)
    run_pending_jobs()
    with system_context(reason="test:app-images", organization_id=scenario.a.pk):
        document = Document.objects.get(pk=document.pk)
    assert (document.state, document.error_code, document.sealed_at) == ("failed", "image_unavailable", None)
    assert not renders


def test_an_image_route_of_another_model_or_organization_is_refused_at_issue(scenario, model):
    from django.core.exceptions import ValidationError

    record = scenario.create(scenario.a, owner=scenario.member, code="AI-5", title="T")
    for src in (
        model_image_path(scenario.b.pk, MODEL, "selo"),
        model_image_path(scenario.a.pk, "org.skeleton.example-notes.outro", "selo"),
        model_image_path(scenario.a.pk, MODEL, "outra"),
    ):
        with acting_as(scenario.member, scenario.a) as actor, pytest.raises(ValidationError) as refused:
            services.issue(
                actor=actor,
                table_key=TABLE,
                record_sysid=record.pk,
                template=MODEL,
                title="Laudo",
                body_markdown=f"![x]({src})",
            )
        assert "body_markdown" in refused.value.message_dict, src


def test_use_as_base_copies_the_images_and_rewrites_the_citations(scenario, model):
    with acting_as(scenario.admin_a, scenario.a) as actor:
        copy = template_service.copy_app_template(actor=actor, model_id=MODEL)
    with system_context(reason="test:app-images", organization_id=scenario.a.pk):
        (row,) = DocumentTemplateImage.objects.filter(template=copy)
        copy = DocumentTemplate.objects.get(pk=copy.pk)
    path = template_image_path(scenario.a.pk, row.pk)
    assert copy.footer_markdown == f"![Selo]({path}) Página {{pagina}}"
    assert copy.body_markdown == f"Laudo da anotação {{codigo}}.\n\n![Selo]({path})"
    assert row.sha256 == hashlib.sha256(SEAL).hexdigest() and (row.width, row.height) == (60, 30)
    shown = login(scenario.member).get(
        reverse("documents:template-text-image", kwargs={"organization_id": scenario.a.pk, "image_id": row.pk})
    )
    assert shown.status_code == 200 and b"".join(shown.streaming_content) == SEAL
    # The copy prints its own image, from the organization's storage.
    with acting_as(scenario.admin_a, scenario.a) as actor:
        template_service.update_template(
            actor=actor, template_id=copy.pk, data={"name": "Laudo"}, expected_revision=copy.revision
        )


def test_an_organization_template_cannot_cite_a_model_image(scenario, model):
    from django.core.exceptions import ValidationError

    path = model_image_path(scenario.a.pk, MODEL, "selo")
    with acting_as(scenario.admin_a, scenario.a) as actor, pytest.raises(ValidationError) as refused:
        template_service.create_template(actor=actor, data={"code": "x", "name": "X", "body_markdown": f"![x]({path})"})
    assert "body_markdown" in refused.value.message_dict


@pytest.mark.needs_pdf_engine
def test_the_footer_image_of_a_model_prints_on_every_page(scenario, model):
    from pypdf import PdfReader

    record = scenario.create(scenario.a, owner=scenario.member, code="AI-7", title="T")
    long_body = "\n\n".join(f"Parágrafo {index}. " + "texto de exemplo " * 40 for index in range(40))
    with acting_as(scenario.member, scenario.a) as actor:
        document = services.issue(
            actor=actor, table_key=TABLE, record_sysid=record.pk, template=MODEL, title="Laudo", body_markdown=long_body
        )
    run_pending_jobs()
    with system_context(reason="test:app-images", organization_id=scenario.a.pk):
        document = Document.objects.get(pk=document.pk)
        assert document.state == "available", document.error_code
        content = services.sealed_content(document)
    reader = PdfReader(io.BytesIO(content))
    assert len(reader.pages) >= 3
    for page in reader.pages:
        assert page["/Resources"]["/XObject"], "every page draws the seal of the footer"
