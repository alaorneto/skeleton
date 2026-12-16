"""Images of the record in the PDF of a document (#1391): authorized in the job, read from memory, sealed."""

from __future__ import annotations

import io

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from skeleton.common.links import inline_image_path
from skeleton.documents import services
from skeleton.documents import templates as template_service
from skeleton.documents.models import Document
from skeleton.files import inline_images
from skeleton.files.models import Attachment
from skeleton.system import registry
from skeleton.system.registry import AttachmentPolicy, DocumentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support
from tests.documents_support import make_png

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"
PDF = b"%PDF-1.7 with images"


def _values(note):
    return {"codigo": note.code, "texto": note.body}


@pytest.fixture
def scenario(settings, tmp_path):
    from examples.notes.models import Note

    settings.STORAGES = {
        **settings.STORAGES,
        "skeleton_files": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "files"), "base_url": None},
        },
    }
    settings.SKELETON_FILES_SCANNER = "none"
    attachments = AttachmentPolicy(max_bytes=200_000, types=("application/pdf",), image_fields=("body",))
    documents = DocumentPolicy(fields=("codigo", "texto"), markdown_fields=("texto",), values=_values)
    with table_spec_override(TABLE, attachments=attachments, documents=documents):
        scenario = build_service_scenario(Note, slug="doc-images")
        for organization, admin in ((scenario.a, scenario.admin_a), (scenario.b, scenario.admin_b)):
            with acting_as(admin, organization) as actor:
                template_service.create_template(
                    actor=actor, data={"code": "laudo", "name": "Laudo", "body_markdown": "Laudo {codigo}."}
                )
        yield scenario


@pytest.fixture
def renders(monkeypatch):
    """The renderer as a fake that keeps what the job handed it; the job, storage and seal are real."""
    from skeleton.documents import rendering

    calls = []

    def fake(spec, **kwargs):
        calls.append(kwargs)
        return rendering.RenderedPdf(PDF, 1)

    monkeypatch.setattr(rendering, "render_pdf", fake)
    return calls


def note(scenario, organization=None, **values):
    return scenario.create(organization or scenario.a, **{"code": "N-1", "title": "Nota", **values})


def upload(scenario, record, *, organization=None, user=None, color=(10, 120, 200)):
    organization = organization or scenario.a
    user = user or scenario.member
    with acting_as(user, organization) as actor:
        image = inline_images.upload_image(
            registry.get_spec(TABLE),
            "body",
            user=actor,
            stream=io.BytesIO(make_png(color=color)),
            filename="figura.png",
            record_id=record.pk,
        )
    return image, inline_image_path(organization.pk, image.pk)


def issue(scenario, record, *, user=None, organization=None, **kwargs):
    arguments = {"template": "laudo", "title": "Laudo da nota", **kwargs}
    with acting_as(user or scenario.member, organization or scenario.a) as actor:
        return services.issue(actor=actor, table_key=TABLE, record_sysid=record.pk, **arguments)


def reread(organization, document_id):
    with system_context(reason="test:doc-images", organization_id=organization.pk):
        return Document.objects.with_deleted().get(pk=document_id)


def test_the_job_hands_the_images_bytes_and_seals_what_it_printed(scenario, renders):
    from skeleton.common.sealing import digest
    from skeleton.records.sealing import seal_payload, verify_seal

    record = note(scenario)
    image, src = upload(scenario, record)
    document = issue(scenario, record, body_markdown=f"Figura:\n\n![Corte axial]({src})\n\n![De novo]({src})")
    run_pending_jobs()
    (call,) = renders
    assert list(call["images"]) == [src]
    assert call["images"][src].content == make_png(color=(10, 120, 200))
    assert call["images"][src].content_type == "image/png"
    document = reread(scenario.a, document.pk)
    assert document.state == "available"
    assert document.images == [{"sysid": str(image.pk), "sha256": image.sha256, "kind": "record"}]
    with system_context(reason="test:doc-images", organization_id=scenario.a.pk):
        assert verify_seal(document)
        changed = Document.objects.get(pk=document.pk)
        changed.images = [{"sysid": str(image.pk), "sha256": "0" * 64}]
        assert digest(seal_payload(changed)) != document.seal_digest


def test_the_html_cites_the_images_only_as_assets_of_memory(scenario):
    from skeleton.testing.documents import pdf_engine_double

    record = note(scenario)
    _, src = upload(scenario, record)
    document = issue(scenario, record, body_markdown=f"![Corte <axial>]({src})")
    with pdf_engine_double() as engine:
        run_pending_jobs()
    assert reread(scenario.a, document.pk).state == "available"
    html = engine.rendered[0]
    assert '<img src="skeleton-asset:image-1" alt="Corte &lt;axial&gt;"' in html
    assert src not in html


def test_a_markdown_field_alone_on_a_line_prints_the_formatted_text_and_its_images(scenario, renders):
    record = note(scenario)
    _, src = upload(scenario, record)
    with scenario.acting(scenario.member, scenario.a):
        from examples.notes.models import Note

        Note.objects.filter(pk=record.pk).update(body=f"## Achados\n\n**Normal** {{sem marcador}}\n\n![Figura]({src})")
    document = issue(scenario, record, body_markdown="Laudo {codigo}:\n{texto}\nResumo: {texto}")
    assert document.body_markdown == (
        f"Laudo {{codigo}}:\n\n## Achados\n\n**Normal** {{{{sem marcador}}}}\n\n![Figura]({src})\n\nResumo: {{texto}}"
    )
    run_pending_jobs()
    (call,) = renders
    assert list(call["images"]) == [src]
    assert call["values"]["texto"].startswith("## Achados")
    assert reread(scenario.a, document.pk).state == "available"


def test_the_inline_use_of_a_markdown_field_is_escaped_text(scenario):
    from skeleton.testing.documents import pdf_engine_double

    record = note(scenario, body="**forte** <b>x</b>")
    issue(scenario, record, body_markdown="Resumo: {texto}")
    with pdf_engine_double() as engine:
        run_pending_jobs()
    main = engine.rendered[0].split("<main>", 1)[1]
    assert "Resumo: **forte** &lt;b&gt;x&lt;/b&gt;" in main and "<strong>" not in main


def test_images_of_another_record_or_organization_are_refused_at_issue(scenario, renders):
    record, other = note(scenario), note(scenario, code="N-2")
    _, foreign = upload(scenario, other)
    with pytest.raises(ValidationError) as caught:
        issue(scenario, record, body_markdown=f"![x]({foreign})")
    assert "body_markdown" in caught.value.message_dict
    record_b = note(scenario, organization=scenario.b)
    with pytest.raises(ValidationError):
        issue(scenario, record_b, user=scenario.admin_b, organization=scenario.b, body_markdown=f"![x]({foreign})")
    assert renders == []


def _soft_delete(scenario, image):
    with system_context(reason="test:doc-images", organization_id=scenario.a.pk):
        row = Attachment.objects.get(pk=image.pk)
        row.delete()


def _overwrite(image, settings):
    import pathlib

    root = pathlib.Path(settings.STORAGES["skeleton_files"]["OPTIONS"]["location"])
    (root / image.storage_key).write_bytes(make_png(color=(1, 2, 3)))


@pytest.mark.parametrize("change", ["deleted", "bytes_changed", "access_revoked"])
def test_an_image_lost_before_the_job_fails_the_document_without_pdf(scenario, settings, renders, change):
    from skeleton.files.storage import list_prefix

    record = note(scenario)
    image, src = upload(scenario, record)
    document = issue(scenario, record, body_markdown=f"![x]({src})")
    if change == "deleted":
        _soft_delete(scenario, image)
    elif change == "bytes_changed":
        _overwrite(image, settings)
    else:
        from skeleton.access.models import TablePermission

        with system_context(reason="test:doc-images", organization_id=scenario.a.pk):
            for permission in TablePermission.objects.all():
                permission.delete()
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    expected = "forbidden" if change == "access_revoked" else "image_unavailable"
    assert (document.state, document.error_code, document.storage_key, document.sealed_at) == (
        "failed",
        expected,
        "",
        None,
    )
    assert renders == []
    assert list_prefix(f"org/{scenario.a.pk}/documents/") == []


def test_more_images_than_the_limit_are_refused_at_issue_and_in_the_job(scenario, settings, renders):
    record = note(scenario)
    sources = [upload(scenario, record, color=(index, 0, 0))[1] for index in range(3)]
    body = "\n\n".join(f"![{index}]({src})" for index, src in enumerate(sources))
    settings.SKELETON_DOCUMENTS_MAX_IMAGES = 2
    with pytest.raises(ValidationError):
        issue(scenario, record, body_markdown=body)
    settings.SKELETON_DOCUMENTS_MAX_IMAGES = 3
    document = issue(scenario, record, body_markdown=body)
    settings.SKELETON_DOCUMENTS_MAX_IMAGES = 2
    run_pending_jobs()
    assert reread(scenario.a, document.pk).error_code == "too_many_images"


def test_images_heavier_than_the_limit_fail_the_document(scenario, settings, renders):
    record = note(scenario)
    _, src = upload(scenario, record)
    document = issue(scenario, record, body_markdown=f"![x]({src})")
    settings.SKELETON_DOCUMENTS_MAX_IMAGE_BYTES = 10
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    assert (document.state, document.error_code) == ("failed", "images_too_large")
    assert renders == []


def test_a_derived_pdf_keeps_the_images_of_its_original(scenario, renders):
    record = note(scenario)
    image, src = upload(scenario, record)
    original = issue(scenario, record, body_markdown=f"![x]({src})")
    run_pending_jobs()
    original = reread(scenario.a, original.pk)
    with acting_as(scenario.member, scenario.a) as actor:
        derived = services.derive(
            actor=actor, document_id=original.pk, content=PDF + b"\n%%EOF\n", label="Assinado", idempotency_key="d-1"
        )
    assert derived.images == original.images == [{"sysid": str(image.pk), "sha256": image.sha256, "kind": "record"}]


def test_the_issue_page_sends_images_with_the_upload_context_of_the_record(scenario):
    record = note(scenario)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    url = reverse("documents:issue", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE, "sysid": record.pk})
    page = client.get(url, {"template": "laudo"}).content.decode()
    assert 'data-markdown-features="' in page and " image" in page.split('data-markdown-features="', 1)[1][:200]
    assert f'data-markdown-image-record="{record.pk}"' in page
    assert 'data-markdown-image-field="body"' in page


@pytest.mark.needs_pdf_engine
def test_the_sealed_pdf_contains_the_stored_bytes_of_the_image(scenario):
    PIL = pytest.importorskip("PIL")
    from PIL import Image

    assert PIL
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(buffer, "JPEG", quality=90)
    record = note(scenario)
    with acting_as(scenario.member, scenario.a) as actor:
        image = inline_images.upload_image(
            registry.get_spec(TABLE),
            "body",
            user=actor,
            stream=io.BytesIO(buffer.getvalue()),
            filename="foto.jpg",
            record_id=record.pk,
        )
    document = issue(scenario, record, body_markdown=f"![Foto]({inline_image_path(scenario.a.pk, image.pk)})")
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    assert document.state == "available", document.error_code
    with system_context(reason="test:doc-images", organization_id=scenario.a.pk):
        pdf = services.sealed_content(document)
        stored = inline_images.image_content(Attachment.objects.get(pk=image.pk))
    assert stored in pdf
