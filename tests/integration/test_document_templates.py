"""Templates of documents of the organization (#1185): services, isolation, CAS, audit and pages."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.documents import templates as service
from skeleton.documents.models import DocumentPreview, DocumentTemplate
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support
from tests.documents_support import make_png

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="doc-templates")


def create(scenario, organization=None, admin=None, **data):
    values = {"code": "declaracao", "name": "Declaração", **data}
    with acting_as(admin or scenario.admin_a, organization or scenario.a) as actor:
        return service.create_template(actor=actor, data=values)


def reread(organization, template_id):
    with system_context(reason="test:doc-templates", organization_id=organization.pk):
        return DocumentTemplate.objects.with_deleted().get(pk=template_id)


def png_upload(name="logo.png", content=None):
    return SimpleUploadedFile(name, content if content is not None else make_png())


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD)


def test_admin_creates_a_template_with_defaults_and_the_audit_hides_the_image_keys(scenario):
    from skeleton.audit.models import AuditEvent

    template = create(
        scenario,
        header_markdown="**{organizacao}**",
        footer_markdown="Página {pagina} de {paginas}",
        body_markdown="Declaramos que {titulo}.",
    )
    assert (template.page_size, template.orientation, template.margin_top_mm) == ("A4", "portrait", 25)
    assert template.page_spec().problems() == []
    with acting_as(scenario.admin_a, scenario.a) as actor:
        template = service.replace_image(
            actor=actor, template_id=template.pk, image="logo", upload=png_upload(), expected_revision=1
        )
    assert template.logo_key.startswith(f"org/{scenario.a.pk}/documents/") and template.logo_type == "image/png"
    with system_context(reason="test:doc-templates", organization_id=scenario.a.pk):
        events = list(AuditEvent.objects.filter(record_sysid=template.pk).order_by("created_at"))
    assert [event.operation for event in events] == ["create", "update"]
    assert events[1].changes["logo_key"]["new"] == "[REDACTED]"
    assert template.logo_key not in json.dumps(events[1].changes)
    assert events[0].changes["code"]["new"] == "declaracao"  # Positive control.


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"code": "Com Espaço"}, "code"),
        ({"name": "   "}, "name"),
        ({"margin_top_mm": 2}, "margin_top_mm"),
        ({"page_size": "A3"}, "page_size"),
        ({"font_family": "comic"}, "font_family"),
        ({"page_number_format": "{pagina} de {total}"}, "page_number_format"),
        ({"header_markdown": "{cliente}"}, "header_markdown"),
        ({"footer_markdown": "chave { solta"}, "footer_markdown"),
        ({"body_markdown": "{desconhecido}"}, "body_markdown"),
        ({"header_markdown": "x" * 2_001}, "header_markdown"),
        ({"css": "body{}"}, "css"),
    ],
)
def test_invalid_values_are_refused_by_field(scenario, data, field):
    with pytest.raises(ValidationError) as caught:
        create(scenario, **data)
    assert field in caught.value.error_dict


def test_markup_in_texts_is_kept_as_text_for_the_renderer(scenario):
    template = create(scenario, body_markdown='<script>alert(1)</script> <img src="file:///etc/passwd">')
    assert "<script>" in template.body_markdown  # Stored as typed; the dialect renders it as text (#1184).


def test_code_is_unique_among_live_templates_and_restore_rechecks_it(scenario):
    first = create(scenario)
    with pytest.raises(ValidationError) as caught:
        create(scenario, name="Outra")
    assert "code" in caught.value.error_dict
    with acting_as(scenario.admin_a, scenario.a) as actor:
        service.delete_template(actor=actor, template_id=first.pk, expected_revision=first.revision)
    second = create(scenario, name="Nova")
    deleted = reread(scenario.a, first.pk)
    assert deleted.deleted_at is not None
    with acting_as(scenario.admin_a, scenario.a) as actor, pytest.raises(ValidationError):
        service.restore_template(actor=actor, template_id=first.pk, expected_revision=deleted.revision)
    with acting_as(scenario.admin_a, scenario.a) as actor:
        service.delete_template(actor=actor, template_id=second.pk, expected_revision=second.revision)
        restored = service.restore_template(actor=actor, template_id=first.pk, expected_revision=deleted.revision)
    assert restored.pk == first.pk and restored.deleted_at is None


def test_the_same_code_lives_in_two_organizations_and_each_sees_only_its_own(scenario):
    mine = create(scenario)
    theirs = create(scenario, organization=scenario.b, admin=scenario.admin_b)
    with acting_as(scenario.admin_b, scenario.b) as actor:
        assert [row.pk for row in service.manageable_templates(actor=actor)] == [theirs.pk]
        with pytest.raises(DocumentTemplate.DoesNotExist):
            service.managed_template(actor=actor, template_id=mine.pk)
        with pytest.raises(DocumentTemplate.DoesNotExist):
            service.update_template(actor=actor, template_id=mine.pk, data={"name": "x"}, expected_revision=1)
        assert DocumentTemplate.objects.filter(pk=mine.pk).count() == 0
    assert reread(scenario.a, mine.pk).name == "Declaração"


def test_members_without_the_capability_cannot_read_or_write(scenario):
    template = create(scenario)
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(PermissionDenied):
            service.manageable_templates(actor=actor)
        with pytest.raises(PermissionDenied):
            service.update_template(actor=actor, template_id=template.pk, data={"name": "x"}, expected_revision=1)
        with pytest.raises(PermissionDenied):
            service.create_template(actor=actor, data={"code": "x", "name": "x"})
        # Issuing reads the active templates without the capability (#1186).
        assert [row.pk for row in service.active_templates()] == [template.pk]


def test_two_updates_with_the_same_revision_have_one_winner(scenario):
    template = create(scenario)
    with acting_as(scenario.admin_a, scenario.a) as actor:
        service.update_template(actor=actor, template_id=template.pk, data={"name": "Primeira"}, expected_revision=1)
        with pytest.raises(ConcurrentUpdate):
            service.update_template(actor=actor, template_id=template.pk, data={"name": "Segunda"}, expected_revision=1)
        unchanged = service.update_template(
            actor=actor, template_id=template.pk, data={"name": "Primeira"}, expected_revision=2
        )
    assert unchanged.revision == 2  # Nothing changed, nothing written.
    assert reread(scenario.a, template.pk).name == "Primeira"


def test_one_default_per_organization_and_deactivation_drops_it(scenario):
    first = create(scenario)
    second = create(scenario, code="recibo", name="Recibo")
    with acting_as(scenario.admin_a, scenario.a) as actor:
        first = service.set_default(actor=actor, template_id=first.pk, expected_revision=first.revision)
        second = service.set_default(actor=actor, template_id=second.pk, expected_revision=second.revision)
        assert [row.code for row in service.active_templates()] == ["recibo", "declaracao"]
        assert not DocumentTemplate.objects.get(pk=first.pk).is_default
        second = service.set_active(actor=actor, template_id=second.pk, active=False, expected_revision=second.revision)
        assert (second.state, second.is_default) == ("inactive", False)
        with pytest.raises(ValidationError):
            service.set_default(actor=actor, template_id=second.pk, expected_revision=second.revision)
        assert [row.code for row in service.active_templates()] == ["declaracao"]


def test_duplicate_copies_page_texts_and_images_but_never_the_default(scenario):
    template = create(scenario, page_size="A5", body_markdown="Corpo {titulo}")
    with acting_as(scenario.admin_a, scenario.a) as actor:
        template = service.replace_image(
            actor=actor, template_id=template.pk, image="letterhead", upload=png_upload(), expected_revision=1
        )
        template = service.set_default(actor=actor, template_id=template.pk, expected_revision=template.revision)
        copy = service.duplicate_template(actor=actor, template_id=template.pk, code="copia", name="Cópia")
    assert (copy.page_size, copy.body_markdown, copy.letterhead_key) == (
        "A5",
        "Corpo {titulo}",
        template.letterhead_key,
    )
    assert copy.is_default is False and copy.pk != template.pk


@pytest.mark.parametrize(
    ("content", "name"),
    [
        (SVG, "logo.svg"),
        (SVG, "logo.png"),  # Text disguised as PNG.
        (b"GIF89a" + b"\x00" * 100, "logo.gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 200, "logo.webp"),  # WebP is not printable here.
        (make_png() + b"\x00" * (2 * 1024 * 1024), "logo.png"),  # Above 2 MB.
    ],
)
def test_invalid_images_are_refused(scenario, content, name):
    template = create(scenario)
    with acting_as(scenario.admin_a, scenario.a) as actor, pytest.raises(ValidationError):
        service.replace_image(
            actor=actor, template_id=template.pk, image="logo", upload=png_upload(name, content), expected_revision=1
        )
    assert reread(scenario.a, template.pk).logo_key == ""


def test_replaced_images_stay_until_nothing_refers_to_them(scenario):
    from skeleton.files.orphans import orphan_keys

    template = create(scenario)
    with acting_as(scenario.admin_a, scenario.a) as actor:
        template = service.replace_image(
            actor=actor, template_id=template.pk, image="logo", upload=png_upload(), expected_revision=1
        )
        first = template.logo_key
        template = service.replace_image(
            actor=actor, template_id=template.pk, image="logo", upload=png_upload(), expected_revision=2
        )
    later = timezone.now() + timedelta(days=1)
    with system_context(reason="test:doc-templates", organization_id=scenario.a.pk):
        orphans = orphan_keys(scenario.a.pk, now=later)
    assert first in orphans and template.logo_key not in orphans


def test_the_platform_lock_freezes_every_template(scenario, monkeypatch):
    from skeleton.tenancy import setting_locks

    template = create(scenario)
    assert "documents.templates" in setting_locks.lockable_settings()
    monkeypatch.setattr(setting_locks, "locked_values", lambda *args, **kwargs: {"documents.templates": None})
    with acting_as(scenario.admin_a, scenario.a) as actor:
        with pytest.raises(ValidationError):
            service.update_template(actor=actor, template_id=template.pk, data={"name": "x"}, expected_revision=1)
        with pytest.raises(ValidationError):
            service.create_template(actor=actor, data={"code": "novo", "name": "Novo"})
        assert service.locked() is True


# Pages


def urls(organization, template=None):
    kwargs = {"organization_id": organization.pk}
    result = {
        "list": reverse("documents:templates", kwargs=kwargs),
        "create": reverse("documents:template-create", kwargs=kwargs),
    }
    if template is not None:
        kwargs = {**kwargs, "template_id": template.pk}
        result["detail"] = reverse("documents:template", kwargs=kwargs)
        result["preview"] = reverse("documents:template-preview", kwargs=kwargs)
        result["delete"] = reverse("documents:template-action", kwargs={**kwargs, "action": "delete"})
        result["logo"] = reverse("documents:template-image", kwargs={**kwargs, "image": "logo"})
    return result


def form_data(client, **values):
    data = {
        "code": "declaracao",
        "name": "Declaração",
        "description": "",
        "page_size": "A4",
        "orientation": "portrait",
        "margin_top_mm": "25",
        "margin_right_mm": "20",
        "margin_bottom_mm": "25",
        "margin_left_mm": "20",
        "font_family": "serif",
        "font_size_pt": "11",
        "line_height": "14",
        "page_numbers": "bottom_right",
        "page_number_format": "Página {pagina} de {paginas}",
        "logo_position": "left",
        "logo_height_mm": "15",
        "letterhead_pages": "all",
        "header_markdown": "**{organizacao}**",
        "footer_markdown": "",
        "body_markdown": "Declaramos que {titulo}.",
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    }
    data.update(values)
    return data


def test_admin_creates_and_edits_a_template_through_the_pages(scenario):
    admin = login(scenario.admin_a)
    pages = urls(scenario.a)
    response = admin.get(pages["list"])
    assert response.status_code == 200 and "Nenhum modelo cadastrado." in response.content.decode()
    response = admin.get(pages["create"])
    assert response.status_code == 200 and 'name="body_markdown"' in response.content.decode()
    response = admin.post(pages["create"], form_data(admin))
    assert response.status_code == 302
    with acting_as(scenario.admin_a, scenario.a):
        template = DocumentTemplate.objects.get(code="declaracao")
    detail = urls(scenario.a, template)["detail"]
    assert response["Location"] == detail
    response = admin.post(detail, form_data(admin, name="Renomeado", revision="1"))
    assert response.status_code == 302
    response = admin.post(detail, form_data(admin, name="Atrasado", revision="1"))
    assert response.status_code == 409
    response = admin.post(detail, form_data(admin, header_markdown="{cliente}", revision="2"))
    assert response.status_code == 400
    assert reread(scenario.a, template.pk).name == "Renomeado"
    assert "Renomeado" in admin.get(pages["list"]).content.decode()


def test_the_code_comes_from_the_name_and_a_blank_one_keeps_the_stored(scenario):
    """People name a model and the system keeps its code (#1489), also in a copy."""
    admin = login(scenario.admin_a)
    pages = urls(scenario.a)
    for _ in range(2):  # The same name twice: two codes.
        assert admin.post(pages["create"], form_data(admin, name="Recibo Padrão", code="")).status_code == 302
    with acting_as(scenario.admin_a, scenario.a):
        assert set(DocumentTemplate.objects.values_list("code", flat=True)) == {"recibo-padrao", "recibo-padrao-2"}
        template = DocumentTemplate.objects.get(code="recibo-padrao")
    detail = urls(scenario.a, template)["detail"]
    assert admin.post(detail, form_data(admin, name="Outro nome", code="", revision="1")).status_code == 302
    assert reread(scenario.a, template.pk).code == "recibo-padrao"
    duplicate = reverse("documents:template-duplicate", args=[scenario.a.pk, template.pk])
    token = admin.cookies["csrftoken"].value
    assert admin.post(duplicate, {"name": "Recibo de evento", "csrfmiddlewaretoken": token}).status_code == 302
    with acting_as(scenario.admin_a, scenario.a):
        assert DocumentTemplate.objects.filter(code="recibo-de-evento", is_default=False).exists()


def test_pages_are_closed_without_the_capability_and_to_other_organizations(scenario):
    template = create(scenario)
    pages = urls(scenario.a, template)
    member = login(scenario.member)
    for url in (pages["list"], pages["create"], pages["detail"]):
        assert member.get(url).status_code in (403, 404)
    other = login(scenario.admin_b)
    assert other.get(pages["detail"]).status_code == 404
    response = other.post(pages["delete"], {"revision": "1", "csrfmiddlewaretoken": other.cookies["csrftoken"].value})
    assert response.status_code == 404
    assert reread(scenario.a, template.pk).deleted_at is None


def test_the_settings_menu_shows_the_entry_only_to_who_manages_templates(scenario):
    url = reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk})
    target = urls(scenario.a)["list"]

    def tabs(client):
        # The overview links the areas; the templates are a tab of "Comunicação" (#1323).
        return {item["url"] for group in client.get(url).context["groups"] for item in group["items"]}

    assert target in tabs(login(scenario.admin_a))
    assert target not in tabs(login(scenario.member))
    assert f'href="{target}" aria-current="page"' in login(scenario.admin_a).get(target).content.decode()


def test_csrf_is_required_to_write(scenario):
    admin = login(scenario.admin_a)
    data = form_data(admin)
    data.pop("csrfmiddlewaretoken")
    assert admin.post(urls(scenario.a)["create"], data).status_code == 403


def test_logo_upload_and_delete_through_the_pages(scenario):
    template = create(scenario)
    pages = urls(scenario.a, template)
    admin = login(scenario.admin_a)
    token = admin.cookies["csrftoken"].value
    assert admin.get(pages["logo"]).status_code == 200
    response = admin.post(pages["logo"], {"revision": "1", "file": png_upload(), "csrfmiddlewaretoken": token})
    assert response.status_code == 302 and reread(scenario.a, template.pk).logo_key
    response = admin.post(pages["logo"], {"revision": "2", "remove": "1", "csrfmiddlewaretoken": token})
    assert response.status_code == 302 and reread(scenario.a, template.pk).logo_key == ""
    assert admin.get(pages["delete"]).status_code == 200  # The confirmation.
    response = admin.post(pages["delete"], {"revision": "3", "csrfmiddlewaretoken": token})
    assert response.status_code == 302 and reread(scenario.a, template.pk).deleted_at is not None


def test_preview_is_rendered_by_a_job_and_downloaded_as_attachment(scenario, monkeypatch):
    from skeleton.documents import rendering

    calls = []

    def fake_render(spec, **kwargs):
        calls.append(kwargs)
        return rendering.RenderedPdf(b"%PDF-1.7 fake", 1)

    monkeypatch.setattr(rendering, "render_pdf", fake_render)
    template = create(scenario, body_markdown="Declaramos que {titulo}, em {data}.")
    pages = urls(scenario.a, template)
    admin = login(scenario.admin_a)
    response = admin.post(pages["preview"], {"csrfmiddlewaretoken": admin.cookies["csrftoken"].value})
    assert response.status_code == 302
    page = response["Location"]
    with acting_as(scenario.admin_a, scenario.a):
        preview = DocumentPreview.objects.get(template=template)
    status_url = reverse(
        "documents:preview-status", kwargs={"organization_id": scenario.a.pk, "preview_id": preview.pk}
    )
    assert admin.get(status_url).json()["state"] == "pending"
    assert admin.get(page).status_code == 200
    run_pending_jobs()
    assert calls and calls[0]["values"]["titulo"] == "Declaração"
    assert calls[0]["body_markdown"] == "Declaramos que {titulo}, em {data}." and calls[0]["values"]["data"]
    body = admin.get(status_url).json()
    assert body["state"] == "done" and body["next_url"] == page
    download = reverse(
        "documents:preview-download", kwargs={"organization_id": scenario.a.pk, "preview_id": preview.pk}
    )
    response = admin.get(download)
    content = response.getvalue() if hasattr(response, "getvalue") else b"".join(response.streaming_content)
    assert response.status_code == 200 and content == b"%PDF-1.7 fake"
    assert response["Content-Disposition"].startswith("attachment")
    assert response["X-Content-Type-Options"] == "nosniff" and response["Cache-Control"] == "no-store"
    # Only the administrator who asked sees the preview.
    assert login(scenario.admin_b).get(download).status_code == 404


def test_a_failed_rendering_has_a_readable_reason(scenario, monkeypatch):
    from skeleton.documents import rendering

    def unavailable(spec, **kwargs):
        raise rendering.RenderError("renderer_unavailable", "no engine")

    monkeypatch.setattr(rendering, "render_pdf", unavailable)
    template = create(scenario)
    admin = login(scenario.admin_a)
    admin.post(urls(scenario.a, template)["preview"], {"csrfmiddlewaretoken": admin.cookies["csrftoken"].value})
    run_pending_jobs()
    with acting_as(scenario.admin_a, scenario.a):
        preview = DocumentPreview.objects.get(template=template)
    assert (preview.state, preview.error_code, preview.file_key) == ("failed", "renderer_unavailable", "")
    status_url = reverse(
        "documents:preview-status", kwargs={"organization_id": scenario.a.pk, "preview_id": preview.pk}
    )
    body = admin.get(status_url).json()
    assert body["state"] == "failed" and "gerador de PDF" in body["message"]


def test_expired_previews_leave_with_their_bytes(scenario):
    import io

    from skeleton.documents.jobs import clean_previews
    from skeleton.documents.storage import object_key
    from skeleton.files.storage import private_storage, put_stream

    template = create(scenario)
    key = object_key(scenario.a.pk)
    put_stream(key, io.BytesIO(b"%PDF"), max_bytes=10)
    with acting_as(scenario.admin_a, scenario.a) as actor:
        DocumentPreview(
            organization=scenario.a,
            template=template,
            requester=actor,
            state="available",
            file_key=key,
            expires_at=timezone.now() - timedelta(minutes=1),
        ).save()
    with system_context(reason="test:doc-templates", organization_id=scenario.a.pk):
        assert clean_previews() == 1
        assert not DocumentPreview.objects.exists()
    assert not private_storage().exists(key)
