"""Generated documents in the portal (#1445): only through the table's external reader, download only.

Runs on PostgreSQL with the runtime role.
"""

import dataclasses
import logging

import pytest
from django.urls import reverse

from examples.notes.models import Note
from skeleton.documents import templates as template_service
from skeleton.service_api import Forbidden, NotFound
from skeleton.service_api.documents import DocumentService
from skeleton.system.registry import get_spec
from skeleton.tenancy.context import system_context
from skeleton.testing.external import acting_external, enable_portal, grant_external_access
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario

pytestmark = [pytest.mark.needs_example_app, pytest.mark.no_api_contract]
KEY = "example_notes.note"
PDF = b"%PDF-1.7 portal document"
SHARED = "Compartilhado"


def shared_only(record, user):
    return record.title == SHARED


@pytest.fixture
def renders(monkeypatch):
    from skeleton.documents import rendering

    monkeypatch.setattr(rendering, "render_pdf", lambda spec, **kwargs: rendering.RenderedPdf(PDF, 1))


@pytest.fixture
def portal(skeleton_db, renders, request):
    from allauth.account.models import EmailAddress

    from skeleton.accounts.services import create_identity

    reader = getattr(request, "param", shared_only)
    policy = dataclasses.replace(get_spec(KEY).documents, external_reader=reader)
    with table_spec_override(KEY, documents=policy):
        scenario = build_service_scenario(Note, slug="portal-docs")
        for organization, admin in ((scenario.a, scenario.admin_a), (scenario.b, scenario.admin_b)):
            with acting_as(admin, organization) as actor:
                template_service.create_template(
                    actor=actor, data={"code": "recibo", "name": "Recibo", "body_markdown": "Recibo de {anotacao}."}
                )
        with system_context(reason="test:portal-person"):
            person = create_identity(email="person@portal-docs.example.test", password=FIXTURE_PASSWORD)
            EmailAddress.objects.create(user=person, email=person.email, verified=True, primary=True)
        for organization in (scenario.a, scenario.b):
            enable_portal(organization)
        grant_external_access(scenario.a, person)
        yield scenario, person


def issue(scenario, organization, title, *, render=True):
    import uuid

    note = scenario.create(organization, code=uuid.uuid4().hex[:8], title=title, visibility="organization")
    with acting_as(scenario.member, organization) as actor:
        info = DocumentService().issue(actor=actor, table_key=KEY, record_id=note.pk, template="recibo", title=title)
    if render:
        run_pending_jobs()
    return note, info


def url(organization, document_id):
    return reverse("documents:portal-download", kwargs={"organization_id": organization.pk, "document_id": document_id})


def client_for(user):
    from tests import support

    return support.login(user, password=FIXTURE_PASSWORD)


def test_the_reader_decides_on_the_live_record(portal, caplog):
    scenario, person = portal
    _, shared = issue(scenario, scenario.a, SHARED)
    _, private = issue(scenario, scenario.a, "Particular")
    client = client_for(person)
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        response = client.get(url(scenario.a, shared.sysid))
    assert response.status_code == 200 and b"".join(response.streaming_content) == PDF
    assert response["Content-Disposition"].startswith("attachment")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Content-Type"] == "application/pdf"
    # Audited without content: the event and the document's sysid, never its title or bytes.
    events = [record for record in caplog.records if getattr(record, "event", "") == "documents.portal_download"]
    assert len(events) == 1 and events[0].target_sysid == str(shared.sysid)
    assert all(SHARED not in str(value) for value in vars(events[0]).values())
    assert client.get(url(scenario.a, private.sysid)).status_code == 404
    with acting_external(person, scenario.a) as actor:
        assert DocumentService().external_download_url(actor=actor, document_id=shared.sysid) == url(
            scenario.a, shared.sysid
        )
        with pytest.raises(NotFound):
            DocumentService().external_download_url(actor=actor, document_id=private.sysid)
    with acting_as(scenario.member, scenario.a) as member, pytest.raises(Forbidden) as error:
        DocumentService().external_download_url(actor=member, document_id=shared.sysid)
    assert error.value.code == "external_only"


def test_the_reader_is_asked_again_on_every_request(portal):
    scenario, person = portal
    note, shared = issue(scenario, scenario.a, SHARED)
    client = client_for(person)
    assert client.get(url(scenario.a, shared.sysid)).status_code == 200
    with system_context(reason="test:portal-docs-unshare", organization_id=scenario.a.pk):
        Note.objects.filter(pk=note.pk).update(title="Retirado")
    assert client.get(url(scenario.a, shared.sysid)).status_code == 404
    with system_context(reason="test:portal-docs-delete", organization_id=scenario.a.pk):
        Note.objects.filter(pk=note.pk).update(title=SHARED)
        Note.objects.get(pk=note.pk).delete()
    assert client.get(url(scenario.a, shared.sysid)).status_code == 404  # A deleted target.


def test_pending_foreign_and_member_requests_are_404(portal):
    scenario, person = portal
    _, shared = issue(scenario, scenario.a, SHARED)
    _, foreign = issue(scenario, scenario.b, SHARED)
    _, pending = issue(scenario, scenario.a, SHARED, render=False)  # Last: no job renders it.
    client = client_for(person)
    assert client.get(url(scenario.a, pending.sysid)).status_code == 404  # Not available yet.
    assert client.get(url(scenario.b, foreign.sysid)).status_code == 404  # No access in B.
    assert client.get(url(scenario.a, foreign.sysid)).status_code == 404  # B's document through A.
    assert client_for(scenario.member).get(url(scenario.a, shared.sysid)).status_code == 404  # A member.
    with acting_external(person, scenario.a) as actor:
        for document in (pending, foreign):
            with pytest.raises(NotFound):
                DocumentService().external_download_url(actor=actor, document_id=document.sysid)


def test_download_only(portal):
    scenario, person = portal
    _, shared = issue(scenario, scenario.a, SHARED)
    client = client_for(person)
    token = client.cookies["csrftoken"].value if "csrftoken" in client.cookies else ""
    assert client.post(url(scenario.a, shared.sysid), {"csrfmiddlewaretoken": token}).status_code in (403, 405)
    assert client.post(f"/portal/{scenario.a.pk}/documents/{shared.sysid}/issue/").status_code == 404


def test_an_app_turned_off_closes_its_documents(portal):
    from skeleton.system.applications import application_state, configure_application

    scenario, person = portal
    _, shared = issue(scenario, scenario.a, SHARED)
    with acting_as(scenario.admin_a, scenario.a):
        state = application_state("example_notes")
        configure_application(
            "example_notes",
            user=scenario.admin_a,
            enabled=False,
            configuration=state["configuration"],
            revision=state["revision"],
        )
    assert client_for(person).get(url(scenario.a, shared.sysid)).status_code == 404


@pytest.mark.parametrize("portal", [None], indirect=True)
def test_without_an_external_reader_nothing_leaves(portal):
    scenario, person = portal
    _, shared = issue(scenario, scenario.a, SHARED)
    assert client_for(person).get(url(scenario.a, shared.sysid)).status_code == 404
    with acting_external(person, scenario.a) as actor, pytest.raises(NotFound):
        DocumentService().external_download_url(actor=actor, document_id=shared.sysid)


def test_the_person_lists_the_available_documents_of_a_record_the_reader_allows(portal):
    scenario, person = portal
    note, shared = issue(scenario, scenario.a, SHARED)
    other, _private = issue(scenario, scenario.a, "Particular")
    with acting_as(scenario.member, scenario.a) as actor:
        pending = DocumentService().issue(
            actor=actor, table_key=KEY, record_id=note.pk, template="recibo", title=SHARED
        )
    with acting_external(person, scenario.a) as actor:
        (listed,) = DocumentService().external_documents(actor=actor, table_key=KEY, record_id=note.pk)
        assert listed.sysid == shared.sysid and listed.state == "available" and pending.sysid != listed.sysid
        for table, record in ((KEY, other.pk), (KEY, scenario.a.pk), ("example_notes.missing", note.pk)):
            with pytest.raises(NotFound):
                DocumentService().external_documents(actor=actor, table_key=table, record_id=record)
    with acting_as(scenario.member, scenario.a) as member, pytest.raises(Forbidden) as error:
        DocumentService().external_documents(actor=member, table_key=KEY, record_id=note.pk)
    assert error.value.code == "external_only"
