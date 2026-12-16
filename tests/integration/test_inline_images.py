"""Images of formatted text stored as attachments of the record and shown inline (#1372)."""

import io
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from skeleton.files import inline_images, services
from skeleton.files.models import Attachment
from skeleton.files.storage import open_object
from skeleton.system import registry
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

KEY = "example_notes.note"
GPS = 0x8825


def _png(size=(8, 6)):
    buffer = io.BytesIO()
    Image.new("RGB", size, (0, 120, 255)).save(buffer, "PNG")
    return buffer.getvalue()


def _camera_jpeg():
    exif = Image.Exif()
    exif[0x010F] = "CameraDeTeste"
    exif[GPS] = {1: "S", 2: (23.0, 33.0, 1.0), 3: "W", 4: (46.0, 38.0, 1.0)}
    buffer = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 30, 30)).save(buffer, "JPEG", exif=exif.tobytes())
    return buffer.getvalue()


def _gif():
    buffer = io.BytesIO()
    Image.new("P", (4, 4)).save(buffer, "GIF")
    return buffer.getvalue()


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
    policy = AttachmentPolicy(max_bytes=20_000, types=("application/pdf",), image_fields=("body",))
    with table_spec_override(KEY, attachments=policy):
        yield build_service_scenario(Note, slug="inline")


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD)


def send(client, organization, content, *, name="image.png", csrf=True, **fields):
    data = {"file": SimpleUploadedFile(name, content), "table": KEY, "field": "body", **fields}
    extra = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value} if csrf else {}
    return client.post(reverse("files:image-upload", kwargs={"organization_id": organization.pk}), data, **extra)


def image_id(response):
    return response.json()["url"].rstrip("/").rsplit("/", 1)[1]


def show(client, organization, identifier, **headers):
    return client.get(
        reverse("files:image", kwargs={"organization_id": organization.pk, "image_id": identifier}), **headers
    )


def row(organization, identifier):
    with system_context(reason="test:inline-image", organization_id=organization.pk):
        return Attachment.objects.with_deleted().get(pk=identifier)


def draft_for(scenario, user):
    with scenario.acting(user, scenario.a):
        return inline_images.draft_token(registry.get_spec(KEY), user=user)


def test_editor_sends_an_image_and_reads_it_inline_with_safe_headers(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-1", title="T")
    client = login(scenario.member)
    response = send(client, scenario.a, _png(), record=str(note.pk))
    assert response.status_code == 201, response.content
    data = response.json()
    assert (data["width"], data["height"], data["state"]) == (8, 6, "available")
    assert data["url"] == f"/o/{scenario.a.pk}/images/{image_id(response)}/"
    shown = show(client, scenario.a, image_id(response))
    assert shown.status_code == 200
    assert shown["Content-Type"] == "image/png"
    assert shown["Content-Disposition"] == "inline"
    assert shown["X-Content-Type-Options"] == "nosniff"
    assert shown["Content-Security-Policy"] == "sandbox"
    assert shown["Cache-Control"] == "private, no-cache"
    stored = row(scenario.a, image_id(response))
    assert shown["ETag"] == f'"{stored.sha256}"'
    assert b"".join(shown.streaming_content) == _png()
    assert stored.purpose == "inline_image" and stored.provisional_until is None
    again = show(client, scenario.a, image_id(response), HTTP_IF_NONE_MATCH=shown["ETag"])
    assert again.status_code == 304 and again["ETag"] == shown["ETag"]


def test_images_never_show_in_the_attachments_panel_or_api(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-2", title="T")
    client = login(scenario.member)
    assert send(client, scenario.a, _png(), record=str(note.pk)).status_code == 201
    api = reverse("api:attachments", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk})
    assert client.get(api).json()["results"] == []
    with scenario.acting(scenario.member, scenario.a):
        assert list(services.attachments_for(registry.get_spec(KEY), note.pk, user=scenario.member)) == []


def test_reader_without_update_gets_403_and_unknown_table_or_field_404(scenario):
    other = scenario.create(scenario.a, owner=scenario.admin_a, code="IM-3", title="T", visibility="organization")
    client = login(scenario.member)
    assert send(client, scenario.a, _png(), record=str(other.pk)).status_code == 403
    assert send(client, scenario.a, _png(), record=str(other.pk), field="title").status_code == 404
    assert send(client, scenario.a, _png(), record=str(other.pk), table="sk_files.attachment").status_code == 404
    with table_spec_override(KEY, attachments=AttachmentPolicy(max_bytes=20_000, types=("image/png",))):
        assert send(client, scenario.a, _png(), record=str(other.pk)).status_code == 404
    foreign = scenario.create(scenario.b, owner=scenario.member, code="IM-4", title="T")
    assert send(client, scenario.a, _png(), record=str(foreign.pk)).status_code == 404


def test_missing_csrf_is_refused(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-5", title="T")
    client = login(scenario.member)
    client.handler.enforce_csrf_checks = True
    assert send(client, scenario.a, _png(), record=str(note.pk), csrf=False).status_code == 403


def test_content_decides_the_type_and_limits_answer_400_or_413(scenario, settings):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-6", title="T")
    client = login(scenario.member)
    record = str(note.pk)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
    assert send(client, scenario.a, svg, name="image.svg", record=record).status_code == 400
    assert send(client, scenario.a, b"<html><script>x</script>", name="page.png", record=record).status_code == 400
    assert send(client, scenario.a, _gif(), name="moving.gif", record=record).status_code == 400  # Not in the policy.
    assert send(client, scenario.a, _png()[:30], record=record).status_code == 400  # Truncated.
    too_big = send(client, scenario.a, _png() + b"\x00" * 21_000, record=record)
    assert too_big.status_code == 413
    settings.SKELETON_INLINE_IMAGE_MAX_PIXELS = 40
    pixels = send(client, scenario.a, _png(), record=record)
    assert pixels.status_code == 400 and pixels.json()["error"]["code"] == "too_many_pixels"


def test_camera_jpeg_loses_its_gps_before_it_is_stored(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-7", title="T")
    client = login(scenario.member)
    response = send(client, scenario.a, _camera_jpeg(), name="photo.jpg", record=str(note.pk))
    assert response.status_code == 201
    stored = row(scenario.a, image_id(response))
    with open_object(stored.storage_key) as handle:
        content = handle.read()
    assert b"CameraDeTeste" not in content
    with Image.open(io.BytesIO(content)) as image:
        assert GPS not in image.getexif()


def test_another_person_organization_deleted_record_and_revocation_answer_404(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="IM-8", title="T", visibility="organization")
    response = send(login(scenario.member), scenario.a, _png(), record=str(note.pk))
    identifier = image_id(response)
    assert show(login(scenario.admin_a), scenario.a, identifier).status_code == 200
    assert show(login(scenario.denied), scenario.a, identifier).status_code == 404
    assert show(login(scenario.admin_b), scenario.b, identifier).status_code == 404
    reader = login(scenario.admin_a)
    from examples.notes.models import Note

    with system_context(reason="test:inline-image-delete", organization_id=scenario.a.pk):
        Note.objects.get(pk=note.pk).delete()
    assert show(reader, scenario.a, identifier).status_code == 404


def test_revoked_reader_stops_seeing_the_image_on_the_next_request(scenario):
    from examples.notes.models import Note

    note = scenario.create(scenario.a, owner=scenario.admin_a, code="IM-9", title="T", visibility="organization")
    identifier = image_id(send(login(scenario.admin_a), scenario.a, _png(), record=str(note.pk)))
    reader = login(scenario.member)
    first = show(reader, scenario.a, identifier)
    assert first.status_code == 200
    with system_context(reason="test:inline-image-revoke", organization_id=scenario.a.pk):
        Note.objects.filter(pk=note.pk).update(visibility="private")
    assert show(reader, scenario.a, identifier, HTTP_IF_NONE_MATCH=first["ETag"]).status_code == 404


def test_provisional_image_is_its_senders_only_and_expires(scenario):
    client = login(scenario.member)
    response = send(client, scenario.a, _png(), draft=draft_for(scenario, scenario.member))
    assert response.status_code == 201, response.content
    identifier = image_id(response)
    stored = row(scenario.a, identifier)
    assert stored.provisional_until is not None
    assert show(client, scenario.a, identifier).status_code == 200
    assert show(login(scenario.admin_a), scenario.a, identifier).status_code == 404
    # A draft signed for someone else, or a forged one, is refused.
    other = send(client, scenario.a, _png(), draft=draft_for(scenario, scenario.admin_a))
    assert other.status_code == 400 and other.json()["error"]["code"] == "draft_expired"
    assert send(client, scenario.a, _png(), draft="forged").status_code == 400
    # Without create on the table, a draft gives nothing.
    assert send(login(scenario.denied), scenario.a, _png(), draft=draft_for(scenario, scenario.denied)).status_code in {
        403,
        404,
    }
    from skeleton.files.orphans import clean_orphans
    from skeleton.files.quota import usage_for

    with system_context(reason="test:inline-image-orphans", organization_id=scenario.a.pk):
        used = usage_for(scenario.a.pk).bytes_used
        clean_orphans(now=timezone.now() + timedelta(hours=1))
        assert Attachment.objects.filter(pk=identifier).exists()  # Inside its deadline.
        clean_orphans(now=timezone.now() + timedelta(hours=25))
        assert not Attachment.objects.filter(pk=identifier).exists()
        assert usage_for(scenario.a.pk).bytes_used == used - stored.size
    assert row(scenario.a, identifier).deleted_at is not None
    assert show(client, scenario.a, identifier).status_code == 404


def test_quota_and_antivirus_apply_like_attachments(scenario, settings, monkeypatch):
    from skeleton.files import scanning

    note = scenario.create(scenario.a, owner=scenario.member, code="IM-10", title="T")
    client = login(scenario.member)
    settings.SKELETON_FILES_ORG_QUOTA_BYTES = 10
    refused = send(client, scenario.a, _png(), record=str(note.pk))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "quota_exceeded"
    settings.SKELETON_FILES_ORG_QUOTA_BYTES = None
    settings.SKELETON_FILES_SCANNER = "clamav"
    monkeypatch.setattr(scanning, "enqueue_scan", lambda attachment: None)
    monkeypatch.setattr(services, "enqueue_scan", lambda attachment: None)
    pending = send(client, scenario.a, _png(), record=str(note.pk))
    assert pending.status_code == 201 and pending.json()["state"] == "pending"
    assert show(client, scenario.a, image_id(pending)).status_code == 404
