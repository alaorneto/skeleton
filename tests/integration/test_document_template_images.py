"""Images of the texts of a document template (#1392): sent by its administrator, read by the members, printed."""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.links import inline_image_path, template_image_path
from skeleton.documents import services
from skeleton.documents import templates as service
from skeleton.documents.models import Document, DocumentTemplate, DocumentTemplateImage
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support
from tests.documents_support import make_png

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="doc-template-images")


def create(scenario, organization=None, admin=None, **data):
    values = {"code": "laudo", "name": "Laudo", **data}
    with acting_as(admin or scenario.admin_a, organization or scenario.a) as actor:
        return service.create_template(actor=actor, data=values)


def reread(organization, model, pk):
    with system_context(reason="test:doc-template-images", organization_id=organization.pk):
        return model.objects.with_deleted().get(pk=pk)


def upload(scenario, template, *, color=(10, 120, 200), revision=None, admin=None, organization=None):
    with acting_as(admin or scenario.admin_a, organization or scenario.a) as actor:
        return service.upload_text_image(
            actor=actor,
            template_id=template.pk,
            stream=io.BytesIO(make_png(color=color)),
            expected_revision=template.revision if revision is None else revision,
        )


def update(scenario, template, **data):
    with acting_as(scenario.admin_a, scenario.a) as actor:
        return service.update_template(
            actor=actor, template_id=template.pk, data=data, expected_revision=template.revision
        )


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD)


def upload_url(organization, template, revision):
    url = reverse(
        "documents:template-text-image-upload", kwargs={"organization_id": organization.pk, "template_id": template.pk}
    )
    return f"{url}?revision={revision}"


def image_url(organization, image_id):
    return reverse("documents:template-text-image", kwargs={"organization_id": organization.pk, "image_id": image_id})


def post_image(client, url, content=None, *, csrf=True):
    data = {"file": SimpleUploadedFile("assinatura.png", content or make_png())}
    if csrf:
        data["csrfmiddlewaretoken"] = client.cookies["csrftoken"].value
    return client.post(url, data)


def test_the_administrator_sends_an_image_and_members_read_it_inline(scenario):
    template = create(scenario)
    admin = login(scenario.admin_a)
    response = post_image(admin, upload_url(scenario.a, template, template.revision))
    assert response.status_code == 201, response.content
    data = response.json()
    image_id = data["url"].rstrip("/").rsplit("/", 1)[1]
    assert data["url"] == template_image_path(scenario.a.pk, image_id)
    assert (data["width"], data["height"], data["state"]) == (40, 20, "available")
    image = reread(scenario.a, DocumentTemplateImage, image_id)
    assert image.storage_key.startswith(f"org/{scenario.a.pk}/documents/")
    # The revision is compared, never changed: the open form still saves.
    assert reread(scenario.a, DocumentTemplate, template.pk).revision == template.revision
    member = login(scenario.member)
    shown = member.get(image_url(scenario.a, image_id))
    assert shown.status_code == 200
    assert shown["Content-Type"] == "image/png" and shown["Content-Disposition"] == "inline"
    assert shown["Cache-Control"] == "private, no-cache" and shown["X-Content-Type-Options"] == "nosniff"
    assert shown["ETag"] == f'"{image.sha256}"'
    assert b"".join(shown.streaming_content) == make_png()
    again = member.get(image_url(scenario.a, image_id), HTTP_IF_NONE_MATCH=shown["ETag"])
    assert again.status_code == 304
    # Another organization's member does not see it.
    assert login(scenario.admin_b).get(image_url(scenario.b, image_id)).status_code == 404
    assert login(scenario.admin_b).get(image_url(scenario.a, image_id)).status_code in (403, 404)


def test_the_same_image_twice_is_the_same_row(scenario):
    template = create(scenario)
    first, second = upload(scenario, template), upload(scenario, template)
    assert first.pk == second.pk


def test_sending_needs_the_capability_the_revision_the_csrf_and_the_lock_open(scenario, monkeypatch):
    template = create(scenario)
    member = login(scenario.member)
    assert post_image(member, upload_url(scenario.a, template, template.revision)).status_code == 403
    admin = login(scenario.admin_a)
    assert post_image(admin, upload_url(scenario.a, template, template.revision), csrf=False).status_code == 403
    stale = post_image(admin, upload_url(scenario.a, template, template.revision - 1))
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "conflict"
    svg = post_image(admin, upload_url(scenario.a, template, template.revision), b"<svg/>")
    assert svg.status_code == 400 and svg.json()["error"]["code"] == "invalid_type"
    with pytest.raises(ConcurrentUpdate):
        upload(scenario, template, revision=template.revision + 5)
    from skeleton.tenancy import setting_locks

    monkeypatch.setattr(setting_locks, "locked_values", lambda *args, **kwargs: {"documents.templates": None})
    assert post_image(admin, upload_url(scenario.a, template, template.revision)).status_code == 400
    with pytest.raises(ValidationError):
        upload(scenario, template)
    with system_context(reason="test:doc-template-images", organization_id=scenario.a.pk):
        assert not DocumentTemplateImage.objects.exists()


def test_a_template_text_cites_only_its_own_images(scenario):
    template, other = create(scenario), create(scenario, code="outro", name="Outro")
    own = upload(scenario, template)
    foreign = upload(scenario, other)
    path = template_image_path(scenario.a.pk, own.pk)
    template = update(
        scenario, template, body_markdown=f"Assinado:\n\n![Assinatura]({path})", footer_markdown=f"![]({path})"
    )
    assert path in template.body_markdown
    for src in (template_image_path(scenario.a.pk, foreign.pk), inline_image_path(scenario.a.pk, own.pk)):
        with pytest.raises(ValidationError) as caught:
            update(scenario, template, body_markdown=f"![x]({src})")
        assert "body_markdown" in caught.value.message_dict
    with pytest.raises(ValidationError):
        create(scenario, code="novo", name="Novo", header_markdown=f"![x]({path})")


def test_duplicate_takes_the_images_along(scenario):
    template = create(scenario)
    image = upload(scenario, template)
    path = template_image_path(scenario.a.pk, image.pk)
    template = update(scenario, template, body_markdown=f"![a]({path})", header_markdown=f"![b]({path})")
    with acting_as(scenario.admin_a, scenario.a) as actor:
        copy = service.duplicate_template(actor=actor, template_id=template.pk, code="laudo-2", name="Laudo 2")
    with system_context(reason="test:doc-template-images", organization_id=scenario.a.pk):
        (copied,) = DocumentTemplateImage.objects.filter(template=copy)
    assert copied.pk != image.pk and copied.storage_key == image.storage_key and copied.sha256 == image.sha256
    new_path = template_image_path(scenario.a.pk, copied.pk)
    assert copy.body_markdown == f"![a]({new_path})" and copy.header_markdown == f"![b]({new_path})"
    assert login(scenario.member).get(image_url(scenario.a, copied.pk)).status_code == 200


def test_the_issue_prints_the_images_of_the_snapshot_not_of_the_template_now(scenario, monkeypatch):
    from skeleton.documents import rendering
    from skeleton.records.sealing import verify_seal

    calls = []

    def fake(spec, **kwargs):
        calls.append(kwargs)
        return rendering.RenderedPdf(b"%PDF-1.7 template images", 2)

    monkeypatch.setattr(rendering, "render_pdf", fake)
    template = create(scenario)
    image = upload(scenario, template)
    path = template_image_path(scenario.a.pk, image.pk)
    template = update(
        scenario, template, body_markdown=f"Laudo.\n\n![Assinatura]({path})", footer_markdown=f"![]({path})"
    )
    record = scenario.create(scenario.a, code="N-1", title="Nota")
    with acting_as(scenario.member, scenario.a) as actor:
        document = services.issue(actor=actor, table_key=TABLE, record_sysid=record.pk, template="laudo", title="Laudo")
    assert document.template_snapshot["images"] == [
        {"id": str(image.pk), "key": image.storage_key, "type": "image/png", "size": image.size, "sha256": image.sha256}
    ]
    # The template changes before the job: the pending document keeps what it was issued with.
    replacement = upload(scenario, template, color=(250, 250, 0))
    update(scenario, template, body_markdown=f"![Outra]({template_image_path(scenario.a.pk, replacement.pk)})")
    run_pending_jobs()
    (call,) = calls
    assert list(call["images"]) == [path]
    assert call["images"][path].content == make_png(color=(10, 120, 200))
    document = reread(scenario.a, Document, document.pk)
    assert document.state == "available"
    assert document.images == [{"sysid": str(image.pk), "sha256": image.sha256, "kind": "template"}]
    with system_context(reason="test:doc-template-images", organization_id=scenario.a.pk):
        assert verify_seal(document)


def test_the_issue_page_shows_the_default_body_with_its_images(scenario):
    template = create(scenario)
    image = upload(scenario, template)
    path = template_image_path(scenario.a.pk, image.pk)
    update(scenario, template, body_markdown=f"![Assinatura]({path})")
    record = scenario.create(scenario.a, code="N-1", title="Nota")
    url = reverse("documents:issue", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE, "sysid": record.pk})
    page = login(scenario.member).get(url, {"template": "laudo"}).content.decode()
    assert path in page
    assert f'data-markdown-image-organization="{scenario.a.pk}"' in page


def test_the_template_editor_sends_images_to_the_template_route_with_its_revision(scenario):
    template = create(scenario)
    url = reverse("documents:template", kwargs={"organization_id": scenario.a.pk, "template_id": template.pk})
    page = login(scenario.admin_a).get(url).content.decode()
    assert f'data-markdown-image-upload="{upload_url(scenario.a, template, template.revision)}"' in page.replace(
        "&amp;", "&"
    )
    assert page.count("data-markdown-image-upload=") == 3
    create_page = login(scenario.admin_a).get(
        reverse("documents:template-create", kwargs={"organization_id": scenario.a.pk})
    )
    assert b"data-markdown-image-upload=" not in create_page.content


def test_the_preview_prints_the_images_of_the_template(scenario):
    from skeleton.testing.documents import pdf_engine_double

    template = create(scenario)
    image = upload(scenario, template)
    path = template_image_path(scenario.a.pk, image.pk)
    template = update(scenario, template, header_markdown=f"![Selo]({path})")
    with acting_as(scenario.admin_a, scenario.a) as actor:
        from skeleton.documents.jobs import request_preview

        request_preview(actor=actor, template_id=template.pk)
    with pdf_engine_double() as engine:
        run_pending_jobs()
    (html,) = engine.rendered
    assert '<img src="skeleton-asset:image-1" alt="Selo"' in html
    assert ".sk-header-text img, .sk-footer-text img { max-height: 15mm;" in html


def test_orphans_keep_the_images_of_templates_and_of_waiting_documents(scenario):
    from skeleton.files.orphans import orphan_keys

    template = create(scenario)
    image = upload(scenario, template)
    later = timezone.now() + timedelta(days=1)
    with system_context(reason="test:doc-template-images", organization_id=scenario.a.pk):
        assert image.storage_key not in orphan_keys(scenario.a.pk, now=later)
