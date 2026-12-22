"""Timeline of a record (#185): audit and attachments, each filtered for the reader."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from skeleton.records.timeline import timeline_for
from skeleton.system import registry
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import request_context, system_context, tenant_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
KEY = "example_notes.note"


@pytest.fixture
def scenario(monkeypatch):

    from examples.notes.models import Note

    with table_spec_override(KEY, attachments=AttachmentPolicy(max_bytes=500, types=("image/png",))):
        yield build_service_scenario(Note, slug="timeline")


def note_by(user, organization):
    from uuid import uuid4

    from examples.notes.models import Note

    with request_context(actor=user, request_id=uuid4(), source="test:timeline"):
        with tenant_context(organization_id=organization.pk, actor=user, source="test:timeline"):
            note = Note(organization=organization, owner=user, visibility="organization", code="T-1", title="Um")
            note.save()
            note.title = "Dois"
            note.save(update_fields={"title"})
    return note


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def attach(client, organization, note):
    url = reverse("api:attachments", kwargs={"organization_id": organization.pk, "table_key": KEY, "sysid": note.pk})
    response = client.post(url, {"file": SimpleUploadedFile("foto.png", PNG)})
    assert response.status_code == 201, response.content


def detail_url(organization, note):
    return reverse("web:record", kwargs={"organization_id": organization.pk, "table_key": KEY, "sysid": note.pk})


def kinds(user, organization, note):
    from examples.notes.models import Note

    with request_context(actor=user, request_id=None, source="test:timeline-read"):
        with tenant_context(organization_id=organization.pk, actor=user, source="test:timeline-read"):
            record = Note.objects.get(pk=note.pk)
            return [(item.kind, item.title) for item in timeline_for(user, registry.get_spec(KEY), record)]


def test_timeline_joins_audit_and_attachments_most_recent_first(scenario):
    note = note_by(scenario.member, scenario.a)
    attach(login(scenario.member), scenario.a, note)
    items = kinds(scenario.admin_a, scenario.a, note)
    assert items[0] == ("attachment", "Anexo adicionado")
    assert [kind for kind, _ in items].count("audit") == 2
    page = login(scenario.admin_a).get(detail_url(scenario.a, note)).content.decode()
    assert "Linha do tempo" in page and "foto.png" in page and 'data-timeline-kind="audit"' in page


def test_without_the_audit_permission_only_the_attachments_appear(scenario):
    from skeleton.access.models import TablePermission

    note = note_by(scenario.member, scenario.a)
    attach(login(scenario.member), scenario.a, note)
    with system_context(reason="test:timeline-revoke-audit", organization_id=scenario.a.pk):
        TablePermission.objects.filter(table__model_label=KEY, action="audit").delete()
    assert {kind for kind, _ in kinds(scenario.member, scenario.a, note)} == {"attachment"}
    page = login(scenario.member).get(detail_url(scenario.a, note)).content.decode()
    assert 'data-timeline-kind="audit"' not in page and 'data-timeline-kind="attachment"' in page


def test_the_record_of_another_organization_has_no_timeline_for_outsiders(scenario):
    note = note_by(scenario.member, scenario.a)
    assert login(scenario.admin_b).get(detail_url(scenario.a, note)).status_code == 404
    assert login(scenario.denied).get(detail_url(scenario.a, note)).status_code == 403  # No table permission.


def test_the_timeline_says_what_happened_and_the_detail_names_people(scenario):
    """#1301: verbs and field labels instead of operations and column names; people, not sysids."""
    note = note_by(scenario.member, scenario.a)
    items = kinds(scenario.admin_a, scenario.a, note)
    assert [title for kind, title in items if kind == "audit"] == ["Alterou o registro", "Criou o registro"]
    page = login(scenario.admin_a).get(detail_url(scenario.a, note)).content.decode()
    # Before and after, in words (#1488).
    assert "Título: " in page and "</span>Um <span" in page and "</span> Dois</p>" in page
    assert "owning_group_id" not in page and "Created at" not in page
    member = str(scenario.member.pk)  # Owner and authors are named; the sysid only in a tooltip.
    assert page.count(member) == page.count(f'title="{member}"')
    assert "Responsável" in page and "Criado por" in page and "Referência indisponível" not in page


def test_the_edit_form_puts_remove_at_the_other_end_only_for_who_may_remove(scenario):
    """#1279: the destructive action at the end of the form bar, as the detail page offers it."""
    from skeleton.access.models import TablePermission

    note = note_by(scenario.member, scenario.a)
    url = reverse("web:record-edit", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk})
    delete = reverse("web:record-delete", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk})
    page = login(scenario.admin_a).get(url).content.decode()
    assert f'class="btn btn-danger-outline form-actions-end" href="{delete}"' in page
    with system_context(reason="test:form-bar-revoke-delete", organization_id=scenario.a.pk):
        TablePermission.objects.filter(table__model_label=KEY, action="delete").delete()
    page = login(scenario.member).get(url).content.decode()
    assert "form-actions-end" not in page
