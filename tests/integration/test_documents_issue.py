"""Issuing printable documents from records (#1186): authorization, job, seal, audit and pages."""

from __future__ import annotations

import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.http import Http404
from django.urls import reverse

from skeleton.documents import services
from skeleton.documents import templates as template_service
from skeleton.documents.models import Document
from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"
PDF = b"%PDF-1.7 issued"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="doc-issue")
    for organization, admin in ((scenario.a, scenario.admin_a), (scenario.b, scenario.admin_b)):
        with acting_as(admin, organization) as actor:
            template_service.create_template(
                actor=actor,
                data={
                    "code": "declaracao",
                    "name": "Declaração",
                    "header_markdown": "**{organizacao}**",
                    "body_markdown": "Declaramos que a anotação {codigo} ({anotacao}) existe.",
                },
            )
    return scenario


@pytest.fixture
def renders(monkeypatch):
    """The renderer as a fake: the job, storage and seal are real; WeasyPrint is tested apart (#1184)."""
    from skeleton.documents import rendering

    calls = []

    def fake(spec, **kwargs):
        calls.append({"spec": spec, **kwargs})
        return rendering.RenderedPdf(PDF, 2)

    monkeypatch.setattr(rendering, "render_pdf", fake)
    return calls


def note(scenario, organization=None, **values):
    values = {"code": "N-1", "title": "Primeira <b>nota</b>", **values}
    return scenario.create(organization or scenario.a, **values)


def issue(scenario, record, *, user=None, organization=None, **kwargs):
    arguments = {"template": "declaracao", "title": "Declaração da nota", **kwargs}
    with acting_as(user or scenario.member, organization or scenario.a) as actor:
        return services.issue(actor=actor, table_key=TABLE, record_sysid=record.pk, **arguments)


def reread(organization, document_id):
    with system_context(reason="test:doc-issue", organization_id=organization.pk):
        return Document.objects.with_deleted().get(pk=document_id)


def test_issue_renders_stores_seals_and_notifies(scenario, renders):
    from skeleton.files.quota import usage_for
    from skeleton.notifications.models import Notification

    record = note(scenario)
    document = issue(scenario, record, number="DOC-7")
    assert document.state == "pending" and document.template_code == "declaracao"
    assert document.values["codigo"] == "N-1" and document.values["anotacao"] == "Primeira <b>nota</b>"
    assert document.values["titulo"] == "Declaração da nota" and document.values["numero"] == "DOC-7"
    assert document.template_snapshot["header_markdown"] == "**{organizacao}**"
    run_pending_jobs()
    assert len(renders) == 1
    call = renders[0]
    assert call["body_markdown"] == "Declaramos que a anotação {codigo} ({anotacao}) existe."
    assert call["header_markdown"] == "**{organizacao}**" and call["values"]["codigo"] == "N-1"
    document = reread(scenario.a, document.pk)
    assert (document.state, document.page_count, document.size) == ("available", 2, len(PDF))
    assert document.storage_key.startswith(f"org/{scenario.a.pk}/documents/")
    assert document.sealed_at is not None and len(document.seal_digest) == 64
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        assert usage_for(scenario.a.pk).bytes_used >= len(PDF)
        notices = list(Notification.objects.filter(type_code="documents.ready"))
    assert [notice.payload["document"] for notice in notices] == [str(document.pk)]


def test_the_seal_freezes_the_document_whoever_writes(scenario, renders):
    from skeleton.common.exceptions import RecordSealed

    document = issue(scenario, note(scenario))
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        document.title = "Outro título"
        with pytest.raises((RecordSealed, ValidationError)):
            document.save(update_fields={"title"})
        with pytest.raises(Exception):  # noqa: B017 - the database guard, whatever the driver raises
            from django.db import transaction

            with transaction.atomic():
                Document.objects.filter(pk=document.pk).update(title="Outro")
        with pytest.raises(Exception):  # noqa: B017
            from django.db import transaction

            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE skeleton.sk_documents_document SET body_markdown = 'x' WHERE sysid = %s", [document.pk]
                )
        with pytest.raises(Exception):  # noqa: B017
            from django.db import transaction

            with transaction.atomic():
                Document.objects.get(pk=document.pk).delete()
    fresh = reread(scenario.a, document.pk)
    assert fresh.title == "Declaração da nota" and fresh.deleted_at is None


def test_other_organizations_and_people_without_read_see_nothing(scenario, renders):
    record = note(scenario)
    document = issue(scenario, record)
    run_pending_jobs()
    for user, organization in ((scenario.admin_b, scenario.b), (scenario.denied, scenario.a)):
        with acting_as(user, organization) as actor:
            with pytest.raises(Http404):
                services.issue(actor=actor, table_key=TABLE, record_sysid=record.pk, template="declaracao", title="x")
            with pytest.raises(Http404):
                services.readable_document(document.pk, user=actor)
            assert Document.objects.filter(pk=document.pk).count() == (0 if organization == scenario.b else 1)
    # B has the same code and a note of its own: nothing of A leaks into its list.
    other = note(scenario, scenario.b, code="N-B")
    with acting_as(scenario.member, scenario.b) as actor:
        spec = services.document_spec(TABLE)
        assert list(services.documents_for(spec, other.pk, user=actor)) == []


def test_reading_without_the_issue_action_is_forbidden_to_issue(scenario, monkeypatch, renders):
    from skeleton.system import registry

    record = note(scenario)
    spec = registry.get_spec(TABLE)
    policy = registry.DocumentPolicy(fields=spec.documents.fields, values=spec.documents.values, issue_action="update")
    monkeypatch.setitem(registry._registry, TABLE, registry.TableSpec(**{**spec.__dict__, "documents": policy}))
    from skeleton.access.models import TablePermission

    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        for permission in TablePermission.objects.filter(action="update"):
            permission.delete()
    with pytest.raises(PermissionDenied):
        issue(scenario, record)


def test_a_revoked_reader_gets_a_failed_document(scenario, renders):
    from skeleton.access.models import TablePermission

    document = issue(scenario, note(scenario))
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        for permission in TablePermission.objects.all():
            permission.delete()
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    assert (document.state, document.error_code, document.storage_key) == ("failed", "forbidden", "")
    assert renders == []


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"template": "inexistente"}, "template"),
        ({"title": "  "}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"body_markdown": "{desconhecido}"}, "body_markdown"),
        ({"body_markdown": "{pagina}"}, "body_markdown"),
        ({"values": {"outro": "x"}}, "values"),
        ({"number": "n" * 61}, "number"),
    ],
)
def test_invalid_issues_are_refused_by_field(scenario, kwargs, field):
    with pytest.raises(ValidationError) as caught:
        issue(scenario, note(scenario), **kwargs)
    assert field in caught.value.error_dict


def test_an_inactive_template_is_not_offered_nor_accepted(scenario):
    with acting_as(scenario.admin_a, scenario.a) as actor:
        template = template_service.active_templates()[0]
        template_service.set_active(
            actor=actor, template_id=template.pk, active=False, expected_revision=template.revision
        )
    with acting_as(scenario.member, scenario.a):
        assert services.offered_templates(services.document_spec(TABLE)) == []
    with pytest.raises(ValidationError):
        issue(scenario, note(scenario))


def test_idempotency_key_returns_the_same_document_and_one_job(scenario):
    from skeleton.jobs.models import Job

    record = note(scenario)
    first = issue(scenario, record, idempotency_key="k-1")
    again = issue(scenario, record, idempotency_key="k-1", title="Outro")
    assert again.pk == first.pk
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        assert Job.objects.filter(job_type="documents.render").count() == 1
    with pytest.raises(ValidationError):
        issue(scenario, note(scenario, code="N-2"), idempotency_key="k-1")


@pytest.mark.parametrize("code", ["too_many_pages", "too_large", "renderer_unavailable"])
def test_rendering_failures_end_failed_without_bytes(scenario, monkeypatch, code):
    from skeleton.documents import rendering

    def failing(spec, **kwargs):
        raise rendering.RenderError(code, "x")

    monkeypatch.setattr(rendering, "render_pdf", failing)
    document = issue(scenario, note(scenario))
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    assert (document.state, document.error_code, document.storage_key, document.sealed_at) == ("failed", code, "", None)


def test_quota_exceeded_deletes_the_object(scenario, monkeypatch, renders):
    from skeleton.files import quota
    from skeleton.files.storage import list_prefix

    def full(organization_id, size):
        raise quota.QuotaExceeded()

    monkeypatch.setattr(quota, "reserve", full)
    document = issue(scenario, note(scenario))
    run_pending_jobs()
    document = reread(scenario.a, document.pk)
    assert (document.state, document.error_code) == ("failed", "quota_exceeded")
    assert list_prefix(f"org/{scenario.a.pk}/documents/") == []


def test_the_audit_names_no_personal_text(scenario, renders):
    from skeleton.audit.models import AuditEvent

    document = issue(scenario, note(scenario, title="Maria da Silva"), title="Declaração de Maria da Silva")
    run_pending_jobs()
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        events = list(AuditEvent.objects.filter(record_sysid=document.pk))
    text = json.dumps([event.changes for event in events])
    assert events and "Maria da Silva" not in text
    assert "storage_key" in text and reread(scenario.a, document.pk).storage_key not in text


def test_orphans_keep_issued_pdfs(scenario, renders):
    from datetime import timedelta

    from django.utils import timezone

    from skeleton.files.orphans import orphan_keys

    document = issue(scenario, note(scenario))
    run_pending_jobs()
    key = reread(scenario.a, document.pk).storage_key
    with system_context(reason="test:doc-issue", organization_id=scenario.a.pk):
        assert key not in orphan_keys(scenario.a.pk, now=timezone.now() + timedelta(days=2))


# Pages


def page_urls(organization, document):
    kwargs = {"organization_id": organization.pk, "document_id": document.pk}
    return (
        reverse("documents:document", kwargs=kwargs),
        reverse("documents:document-status", kwargs=kwargs),
        reverse("documents:download", kwargs=kwargs),
    )


def test_pages_follow_the_document_until_the_download(scenario, renders):
    document = issue(scenario, note(scenario))
    page, status, download = page_urls(scenario.a, document)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    response = client.get(page)
    assert response.status_code == 200 and status in response.content.decode()
    assert client.get(status).json()["state"] == "pending"
    assert client.get(download).status_code == 404
    run_pending_jobs()
    body = client.get(status).json()
    assert body["state"] == "done" and body["next_url"] == page
    response = client.get(download)
    content = response.getvalue() if hasattr(response, "getvalue") else b"".join(response.streaming_content)
    assert response.status_code == 200 and content == PDF
    assert (
        response["Content-Disposition"].startswith("attachment")
        and "declaracao-da-nota.pdf" in response["Content-Disposition"]
    )
    assert response["X-Content-Type-Options"] == "nosniff" and response["Cache-Control"] == "no-store"
    for user in (scenario.admin_b, scenario.denied):
        other = support.login(user, password=FIXTURE_PASSWORD)
        assert other.get(page).status_code == 404 and other.get(download).status_code == 404
