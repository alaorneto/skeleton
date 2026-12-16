"""DocumentService of the core service API (#1187)."""

from __future__ import annotations

from pathlib import Path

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


def _stored(scenario, document_id):
    """The stored file of the document, as the local test storage keeps it."""
    from skeleton.documents.models import Document
    from skeleton.files import storage

    with acting_as(scenario.admin_a, scenario.a):
        key = Document.objects.get(pk=document_id).storage_key
    return Path(storage.storage_for_key(key).path(key))


@pytest.mark.needs_example_app
def test_content_returns_the_sealed_pdf_only_when_available(scenario, renders):
    record = scenario.create(scenario.a, owner=scenario.member, code="DS-6", title="Nota")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        info = issue(service, actor, record)
        with pytest.raises(NotFound):
            service.content(actor=actor, document_id=info.sysid)
    run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        assert service.content(actor=actor, document_id=info.sysid) == PDF
        with pytest.raises(InvalidInput):
            service.content(actor=actor, document_id="nao-e-uuid")
    assert _stored(scenario, info.sysid).read_bytes() == PDF


@pytest.mark.needs_example_app
def test_content_follows_the_read_of_the_target(scenario, renders):
    own = scenario.create(scenario.a, owner=scenario.member, code="DS-7", title="T")
    foreign = scenario.create(scenario.b, owner=scenario.member, code="DS-8", title="B secret")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        mine = issue(service, actor, own)
    with acting_as(scenario.member, scenario.b) as actor_b:
        theirs = issue(service, actor_b, foreign)
    run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(NotFound):
            service.content(actor=actor, document_id=theirs.sysid)
    with acting_as(scenario.denied, scenario.a) as denied:
        with pytest.raises(NotFound):
            service.content(actor=denied, document_id=mine.sysid)
    assert_rejects_other_actor(
        scenario.caller(lambda actor: service.content(actor=scenario.denied, document_id=mine.sysid))
    )


@pytest.mark.needs_example_app
@pytest.mark.parametrize(
    "change",
    [
        lambda path: path.write_bytes(PDF[:-1] + b"X"),
        lambda path: path.write_bytes(PDF[:-1]),
        lambda path: path.write_bytes(PDF + b"%"),
        lambda path: path.unlink(),
    ],
    ids=["same-size", "shorter", "longer", "gone"],
)
def test_content_refuses_a_file_that_differs_from_the_seal(scenario, renders, change):
    record = scenario.create(scenario.a, owner=scenario.member, code="DS-9", title="Nota")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        info = issue(service, actor, record)
    run_pending_jobs()
    change(_stored(scenario, info.sysid))
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(Conflict) as refused:
            service.content(actor=actor, document_id=info.sysid)
    assert refused.value.code == "document_changed"


SIGNED = PDF + b"\n1 0 obj << /Type /Sig >> endobj\n%%EOF\n"


def _rendered(scenario, code):
    record = scenario.create(scenario.a, owner=scenario.member, code=code, title="Nota")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        info = issue(service, actor, record)
    run_pending_jobs()
    return record, info


def _objects(scenario):
    from skeleton.files.storage import list_prefix

    return sorted(list_prefix(f"org/{scenario.a.pk}/documents/"))


@pytest.mark.needs_example_app
def test_derive_stores_an_incremental_update_read_like_the_original(scenario, renders):
    from django.urls import reverse

    from skeleton.testing.service_api import FIXTURE_PASSWORD
    from tests import support

    record, original = _rendered(scenario, "DS-10")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        derived = service.derive(
            actor=actor, document_id=original.sysid, content=SIGNED, label="Assinado digitalmente", idempotency_key="a1"
        )
        assert (derived.state, derived.sealed, derived.derived_from, derived.derivation_label) == (
            "available",
            True,
            original.sysid,
            "Assinado digitalmente",
        )
        assert (derived.table_key, derived.record_id, derived.title, derived.page_count, derived.size) == (
            TABLE,
            record.pk,
            original.title,
            1,
            len(SIGNED),
        )
        assert service.content(actor=actor, document_id=derived.sysid) == SIGNED
        assert service.content(actor=actor, document_id=original.sysid) == PDF
        assert service.get(actor=actor, document_id=original.sysid).derived_from is None
        listed = service.list_for_record(actor=actor, table_key=TABLE, record_id=record.pk).items
        assert {item.sysid for item in listed} == {original.sysid, derived.sysid}
        assert service.download_url(actor=actor, document_id=derived.sysid).endswith(f"/{derived.sysid}/download/")
        again = service.derive(
            actor=actor, document_id=original.sysid, content=SIGNED, label="Assinado digitalmente", idempotency_key="a1"
        )
        assert again.sysid == derived.sysid
        with pytest.raises(Conflict) as reused:
            service.derive(
                actor=actor, document_id=original.sysid, content=SIGNED + b"%", label="Outro", idempotency_key="a1"
            )
        assert reused.value.code == "idempotency_conflict"
        countersigned = service.derive(
            actor=actor,
            document_id=derived.sysid,
            content=SIGNED + b"2 0 obj << >> endobj\n%%EOF",
            label="Assinado duas vezes",
            idempotency_key="a2",
        )
        assert countersigned.derived_from == derived.sysid
    kwargs = {"organization_id": scenario.a.pk, "document_id": derived.sysid}
    page = reverse("documents:document", kwargs=kwargs)
    client = support.login(scenario.member, password=FIXTURE_PASSWORD)
    body = client.get(page).content.decode()
    original_page = reverse("documents:document", kwargs={**kwargs, "document_id": original.sysid})
    assert "Assinado digitalmente" in body and original_page in body
    response = client.get(reverse("documents:download", kwargs=kwargs))
    content = response.getvalue() if hasattr(response, "getvalue") else b"".join(response.streaming_content)
    assert content == SIGNED
    for user in (scenario.admin_b, scenario.denied):
        assert support.login(user, password=FIXTURE_PASSWORD).get(page).status_code == 404


@pytest.mark.needs_example_app
def test_derive_follows_the_read_of_the_target(scenario, renders):
    own = scenario.create(scenario.a, owner=scenario.member, code="DS-11", title="T")
    foreign = scenario.create(scenario.b, owner=scenario.member, code="DS-12", title="B secret")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        mine = issue(service, actor, own)
        with pytest.raises(NotFound):
            service.derive(actor=actor, document_id=mine.sysid, content=SIGNED, label="A", idempotency_key="p1")
    with acting_as(scenario.member, scenario.b) as actor_b:
        theirs = issue(service, actor_b, foreign)
    run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(NotFound):
            service.derive(actor=actor, document_id=theirs.sysid, content=SIGNED, label="A", idempotency_key="p2")
    with acting_as(scenario.denied, scenario.a) as denied:
        with pytest.raises(NotFound):
            service.derive(actor=denied, document_id=mine.sysid, content=SIGNED, label="A", idempotency_key="p3")
    assert_rejects_other_actor(
        scenario.caller(
            lambda actor: service.derive(
                actor=scenario.denied, document_id=mine.sysid, content=SIGNED, label="A", idempotency_key="p4"
            )
        )
    )


@pytest.mark.needs_example_app
@pytest.mark.parametrize(
    ("content", "label", "field"),
    [
        ("texto", "Assinado", "content"),
        (PDF, "Assinado", "content"),
        (b"%PDF-1.7 outro" + b"\n%%EOF", "Assinado", "content"),
        (PDF + b" " * (2 * 1024 * 1024 + 1) + b"%%EOF", "Assinado", "content"),
        (PDF + b"\n1 0 obj << >> endobj\n", "Assinado", "content"),
        (SIGNED, "", "label"),
        (SIGNED, "x" * 81, "label"),
    ],
    ids=["not-bytes", "only-the-original", "other-prefix", "too-large", "no-eof", "no-label", "long-label"],
)
def test_derive_refuses_what_is_not_an_update_of_the_original(scenario, renders, content, label, field):
    _, original = _rendered(scenario, "DS-13")
    before = _objects(scenario)
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(InvalidInput) as refused:
            service.derive(actor=actor, document_id=original.sysid, content=content, label=label, idempotency_key="r1")
        assert field in refused.value.errors
        assert len(service.list_for_record(actor=actor, table_key=TABLE, record_id=original.record_id).items) == 1
    assert _objects(scenario) == before


@pytest.mark.needs_example_app
def test_derive_refuses_a_changed_original_and_a_full_quota(scenario, renders, monkeypatch):
    from skeleton.files import quota

    _, original = _rendered(scenario, "DS-14")
    service = DocumentService()
    path = _stored(scenario, original.sysid)
    path.write_bytes(PDF[:-1] + b"X")
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(Conflict) as changed:
            service.derive(
                actor=actor, document_id=original.sysid, content=SIGNED, label="Assinado", idempotency_key="c1"
            )
    assert changed.value.code == "document_changed"
    path.write_bytes(PDF)
    before = _objects(scenario)

    def full(organization_id, size):
        raise quota.QuotaExceeded()

    monkeypatch.setattr(quota, "reserve", full)
    with acting_as(scenario.member, scenario.a) as actor:
        with pytest.raises(Conflict) as exceeded:
            service.derive(
                actor=actor, document_id=original.sysid, content=SIGNED, label="Assinado", idempotency_key="c2"
            )
    assert exceeded.value.code == "quota_exceeded"
    assert _objects(scenario) == before


@pytest.mark.needs_example_app
@pytest.mark.parametrize("column", ["derived_from_id", "derivation_label"])
def test_the_database_guard_keeps_the_origin_of_a_derived_document(scenario, renders, column):
    """Whoever writes: the guard refuses a change to the origin or the label (#1394), the ORM before it."""
    from django.db import DatabaseError, connection, transaction

    from skeleton.common.exceptions import UnsafeBulkMutation
    from skeleton.documents.models import Document
    from skeleton.tenancy.context import system_context

    _, original = _rendered(scenario, "DS-15")
    service = DocumentService()
    with acting_as(scenario.member, scenario.a) as actor:
        derived = service.derive(
            actor=actor, document_id=original.sysid, content=SIGNED, label="Assinado", idempotency_key="g1"
        )
    with system_context(reason="test:doc-derive", organization_id=scenario.a.pk):
        with pytest.raises(UnsafeBulkMutation), transaction.atomic():
            Document.objects.filter(pk=derived.sysid).update(**{column: None if column == "derived_from_id" else "x"})
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            value = "NULL" if column == "derived_from_id" else "'Outro'"
            cursor.execute(
                f"UPDATE skeleton.sk_documents_document SET {column} = {value}, revision = revision + 1 "
                "WHERE sysid = %s",
                [derived.sysid],
            )
        fresh = Document.objects.get(pk=derived.sysid)
    assert (fresh.derived_from_id, fresh.derivation_label) == (original.sysid, "Assinado")


@pytest.mark.needs_example_app
def test_the_public_engine_double_renders_seals_reads_and_derives_without_weasyprint(scenario):
    """#1397: an app's test with ``skeleton.testing.documents``, the core's render job and seal untouched."""
    from skeleton.testing.documents import minimal_pdf, pdf_engine_double

    record = scenario.create(scenario.a, owner=scenario.member, code="DS-20", title="Nota")
    service = DocumentService()
    with pdf_engine_double(pages=2) as engine:
        with acting_as(scenario.member, scenario.a) as actor:
            info = issue(service, actor, record, number="R-20")
        run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        rendered = service.get(actor=actor, document_id=info.sysid)
        assert (rendered.state, rendered.sealed, rendered.page_count) == ("available", True, 2)
        content = service.content(actor=actor, document_id=info.sysid)
        assert content == minimal_pdf(2)
        assert rendered.size == len(content)
        signed = content + b"\n1 0 obj << /Type /Sig >> endobj\n%%EOF\n"
        derived = service.derive(
            actor=actor, document_id=info.sysid, content=signed, label="Assinado digitalmente", idempotency_key="d20"
        )
        assert (derived.state, derived.derived_from, derived.page_count) == ("available", info.sysid, 2)
        assert service.content(actor=actor, document_id=derived.sysid) == signed
    assert len(engine.rendered) == 1
    assert "<p>Recibo de Nota.</p>" in engine.rendered[0]
