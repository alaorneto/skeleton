"""DocumentService of the core service API (#1187)."""

from __future__ import annotations

import pytest

from skeleton.documents import templates as template_service
from skeleton.service_api.documents import DocumentService
from skeleton.service_api.errors import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import (
    acting_as,
    assert_rejects_other_actor,
    assert_service_contract,
    assert_tenant_isolated,
    build_service_scenario,
)

pytestmark = pytest.mark.usefixtures("skeleton_db")
TABLE = "example_notes.note"
PDF = b"%PDF-1.7 service"


def test_contract():
    assert_service_contract(DocumentService)


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="doc-service")
    for organization, admin in ((scenario.a, scenario.admin_a), (scenario.b, scenario.admin_b)):
        with acting_as(admin, organization) as actor:
            template_service.create_template(
                actor=actor,
                data={"code": "recibo", "name": "Recibo", "body_markdown": "Recibo de {anotacao}."},
            )
    return scenario


@pytest.fixture
def renders(monkeypatch):
    from skeleton.documents import rendering

    monkeypatch.setattr(rendering, "render_pdf", lambda spec, **kwargs: rendering.RenderedPdf(PDF, 1))


def issue(service, actor, record, **kwargs):
    arguments = {"template": "recibo", "title": "Recibo", **kwargs}
    return service.issue(actor=actor, table_key=TABLE, record_id=record.pk, **arguments)


@pytest.mark.needs_example_app
def test_templates_issue_get_list_and_download_url(scenario, renders):
    record = scenario.create(scenario.a, owner=scenario.member, code="DS-1", title="Nota")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        templates = service.list_templates(actor=actor, table_key=TABLE)
        assert [(item.code, item.source) for item in templates] == [("recibo", "organization")]
        info = issue(service, actor, record, number="R-1", idempotency_key="pedido-1")
        assert (info.state, info.template_code, info.number, info.sealed) == ("pending", "recibo", "R-1", False)
        assert issue(service, actor, record, idempotency_key="pedido-1").sysid == info.sysid
        with pytest.raises(NotFound):
            service.download_url(actor=actor, document_id=info.sysid)
    run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        done = service.get(actor=actor, document_id=info.sysid)
        assert (done.state, done.page_count, done.size, done.sealed) == ("available", 1, len(PDF), True)
        page = service.list_for_record(actor=actor, table_key=TABLE, record_id=record.pk)
        assert [item.sysid for item in page.items] == [info.sysid]
        url = service.download_url(actor=actor, document_id=info.sysid)
    assert url.endswith(f"/documents/{info.sysid}/download/")


@pytest.mark.needs_example_app
def test_default_deny_isolation_and_invalid_input(scenario, renders):
    shared = scenario.create(scenario.a, owner=scenario.admin_a, code="DS-2", title="T", visibility="organization")
    own = scenario.create(scenario.a, owner=scenario.member, code="DS-3", title="T")
    other = scenario.create(scenario.a, owner=scenario.member, code="DS-5", title="T")
    foreign = scenario.create(scenario.b, owner=scenario.member, code="DS-4", title="B secret")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(Forbidden):
            issue(service, actor, shared)
        with pytest.raises(NotFound):
            issue(service, actor, foreign)
        with pytest.raises(NotFound):
            service.list_templates(actor=actor, table_key="sk_accounts.user")
        with pytest.raises(InvalidInput):
            issue(service, actor, own, template="inexistente")
        with pytest.raises(InvalidInput):
            issue(service, actor, own, body_markdown="Oi {desconhecido}")
        issue(service, actor, own, idempotency_key="chave-a")
        with pytest.raises(Conflict) as reused:
            issue(service, actor, other, idempotency_key="chave-a")
        assert reused.value.code == "idempotency_conflict"
    with acting_as(scenario.member, scenario.b) as actor_b:
        foreign_doc = issue(service, actor_b, foreign)
    assert_tenant_isolated(
        scenario.caller(lambda actor: service.list_for_record(actor=actor, table_key=TABLE, record_id=shared.pk)),
        foreign=[foreign, foreign_doc.sysid],
    )
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(NotFound):
            service.get(actor=actor, document_id=foreign_doc.sysid)
    with acting_as(scenario.denied, scenario.a) as denied:
        with pytest.raises(NotFound):
            service.list_for_record(actor=denied, table_key=TABLE, record_id=own.pk)
    assert_rejects_other_actor(
        scenario.caller(lambda actor: service.list_for_record(actor=scenario.denied, table_key=TABLE, record_id=own.pk))
    )
