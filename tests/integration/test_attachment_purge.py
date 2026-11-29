"""Purge of deleted attachments' bytes after the retention window (#192)."""

from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.files.purge import purge_deleted
from skeleton.files.storage import private_storage
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PDF = b"%PDF-1.4\n" + b"0" * 64
KEY = "example_notes.note"


@pytest.fixture
def scenario(monkeypatch):

    from examples.notes.models import Note

    with table_spec_override(KEY, attachments=AttachmentPolicy(max_bytes=500, types=("application/pdf",))):
        yield build_service_scenario(Note, slug="purge")


def login(user):
    client = Client(enforce_csrf_checks=True)
    client.get(reverse("account_login"))
    client.post(
        reverse("account_login"),
        {"login": user.email, "password": FIXTURE_PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    return client


def attachment(scenario, organization, owner, *, delete=True):
    note = scenario.create(organization, owner=owner, code="P-1", title="T")
    client = login(owner)
    url = reverse("api:attachments", kwargs={"organization_id": organization.pk, "table_key": KEY, "sysid": note.pk})
    csrf = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
    data = client.post(url, {"file": SimpleUploadedFile("doc.pdf", PDF)}, **csrf).json()
    detail = url + f"{data['sysid']}/"
    if delete:
        assert client.delete(detail, HTTP_IF_MATCH='"1"', **csrf).status_code == 204
    return client, detail, csrf, data["sysid"]


def row(organization, sysid):
    from skeleton.files.models import Attachment

    with system_context(reason="test:purge-read", organization_id=organization.pk):
        return Attachment.objects.with_deleted().get(pk=sysid)


def purge(organization, *, days):
    with system_context(reason="test:purge", organization_id=organization.pk):
        return purge_deleted(now=timezone.now() + timedelta(days=days))


def test_expired_deleted_attachments_lose_their_bytes_and_cannot_be_restored(scenario):
    client, detail, csrf, sysid = attachment(scenario, scenario.a, scenario.member)
    key = row(scenario.a, sysid).storage_key
    assert purge(scenario.a, days=30) == 0  # Inside the window.
    assert private_storage().exists(key)
    assert purge(scenario.a, days=91) == 1
    assert row(scenario.a, sysid).state == "purged" and not private_storage().exists(key)
    current = f'"{row(scenario.a, sysid).revision}"'
    restored = client.post(detail + "restore/", "{}", content_type="application/json", HTTP_IF_MATCH=current, **csrf)
    assert restored.status_code == 400
    assert row(scenario.a, sysid).deleted_at is not None
    assert purge(scenario.a, days=200) == 0  # Already purged.


def test_live_attachments_and_other_organizations_are_never_touched(scenario):
    _, _, _, live = attachment(scenario, scenario.a, scenario.member, delete=False)
    _, _, _, foreign = attachment(scenario, scenario.b, scenario.admin_b)
    live_key = row(scenario.a, live).storage_key
    assert purge(scenario.a, days=365) == 0
    assert private_storage().exists(live_key) and row(scenario.a, live).state == "available"
    assert row(scenario.b, foreign).state == "available"  # Purging A never reaches B.


def test_a_restored_attachment_is_skipped(scenario):
    client, detail, csrf, sysid = attachment(scenario, scenario.a, scenario.member)
    restored = client.post(detail + "restore/", "{}", content_type="application/json", HTTP_IF_MATCH='"2"', **csrf)
    assert restored.status_code == 200
    assert purge(scenario.a, days=365) == 0
    assert row(scenario.a, sysid).state == "available"


def test_a_stamped_tombstone_is_never_looked_up_again(scenario, monkeypatch):
    """#903: one storage lookup on the first purge, none on the following runs."""
    from skeleton.files import storage as storage_module

    _, _, _, sysid = attachment(scenario, scenario.a, scenario.member)
    calls = []
    original = storage_module.delete

    def counting(key):
        calls.append(key)
        return original(key)

    monkeypatch.setattr(storage_module, "delete", counting)
    assert purge(scenario.a, days=91) == 1
    assert len(calls) == 1 and row(scenario.a, sysid).bytes_deleted_at is not None
    for _ in range(2):
        assert purge(scenario.a, days=200) == 0
    assert len(calls) == 1


def test_a_failed_deletion_is_retried_until_stamped(scenario, monkeypatch):
    from skeleton.files import storage as storage_module

    _, _, _, sysid = attachment(scenario, scenario.a, scenario.member)
    original = storage_module.delete

    def failing(key):
        raise OSError("storage down")

    monkeypatch.setattr(storage_module, "delete", failing)
    assert purge(scenario.a, days=91) == 1
    assert row(scenario.a, sysid).state == "purged" and row(scenario.a, sysid).bytes_deleted_at is None
    monkeypatch.setattr(storage_module, "delete", original)
    assert purge(scenario.a, days=92) == 0
    assert row(scenario.a, sysid).bytes_deleted_at is not None


def test_an_upload_racing_a_location_change_keeps_nothing(scenario, monkeypatch):
    """#903: under the organization lock the upload sees another location and refuses (409)."""
    from uuid import uuid4

    from skeleton.files import locations
    from skeleton.files.storage import list_prefix

    monkeypatch.setattr(locations, "assigned_location_id", lambda organization_id: uuid4())
    note = scenario.create(scenario.a, owner=scenario.member, code="P-R", title="T")
    client = login(scenario.member)
    url = reverse("api:attachments", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk})
    csrf = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
    response = client.post(url, {"file": SimpleUploadedFile("doc.pdf", PDF)}, **csrf)
    assert response.status_code == 409 and response.json()["code"] == "storage_changed"
    assert list_prefix(f"org/{scenario.a.pk}/") == []
