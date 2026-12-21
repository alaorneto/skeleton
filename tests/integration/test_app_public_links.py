"""Public links of apps (#1204): one record, one purpose, no account, one neutral refusal.

PostgreSQL with the runtime role. ``example_notes`` declares the scope ``confirm`` and its handler
shows the note title and records the confirmation (examples/notes/integrations.py).
"""

import hashlib
import re
import threading
import time
import uuid
from datetime import timedelta

import pytest
from django.db import connections
from django.http import HttpResponse
from django.test import Client
from django.utils import timezone

from skeleton.integrations.public_links import services
from skeleton.integrations.public_links.models import PublicLink
from skeleton.service_api.errors import Forbidden, InvalidInput, NotFound
from skeleton.service_api.public_links import IssuedLink, PublicLinkService, PublicLinkVisit
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import acting_as, assert_service_contract, build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "examples.notes.integrations"
NOTE = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="public-links")


@pytest.fixture
def note(scenario):
    return scenario.create(scenario.a, code="n-1", title="Leia esta anotação")


def issue(organization, record_id, *, actor=None, **kwargs):
    values = {"scope": "confirm", "table_key": NOTE, "expires_at": timezone.now() + timedelta(days=1), **kwargs}
    call = as_module(APP, PublicLinkService().issue)
    if actor is None:
        with system_context(reason="job:example_notes.process_provider", organization_id=organization.pk):
            return call(actor=None, record_id=record_id, **values)
    with acting_as(actor, organization) as acting:
        return call(actor=acting, record_id=record_id, **values)


def stored(organization):
    with system_context(reason="test:public-links", organization_id=organization.pk):
        return list(PublicLink.objects.all())


def form_token(page):
    """The CSRF token of the page's own form, as the browser sends it."""
    return re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)


def confirm(client, path):
    page = client.get(path)
    assert page.status_code == 200, page.status_code
    # A browser posts the page's form with the Origin of the page (the Referrer-Policy keeps it).
    return client.post(path, {"csrfmiddlewaretoken": form_token(page)}, HTTP_ORIGIN="http://testserver")


def test_contract():
    assert_service_contract(PublicLinkService)


def test_issue_stores_only_the_digest_and_the_link_opens_without_login(scenario, note, settings):
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    link = issue(scenario.a, note.pk)
    assert isinstance(link, IssuedLink) and link.path == f"/l/{scenario.a.pk}/{link.token}/"
    assert link.url == "https://app.example.test" + link.path and link.token not in repr(link).replace(link.path, "")
    [row] = stored(scenario.a)
    assert row.token_digest == hashlib.sha256(link.token.encode()).hexdigest()
    assert link.token not in repr(row.__dict__)
    client = Client(enforce_csrf_checks=True)  # An anonymous browser: no session, CSRF enforced.
    for _ in range(2):  # A GET (a mail scanner, a preview) never spends the use.
        page = client.get(link.path)
        assert page.status_code == 200 and "Leia esta anotação" in page.content.decode()
        assert page["Referrer-Policy"] == "same-origin" and "no-store" in page["Cache-Control"]
    done = client.post(link.path, {"csrfmiddlewaretoken": form_token(page)}, HTTP_ORIGIN="http://testserver")
    assert done.status_code == 200 and "Leitura confirmada" in done.content.decode()
    [row] = stored(scenario.a)
    assert (row.uses, row.last_used_at is not None) == (1, True)
    assert client.get(link.path).status_code == 404  # Used up.
    fresh = issue(scenario.a, note.pk)
    assert Client(enforce_csrf_checks=True).post(fresh.path).status_code == 403  # CSRF still applies.


def test_issue_with_an_actor_checks_that_the_person_reads_the_record(scenario, note):
    assert issue(scenario.a, note.pk, actor=scenario.member).scope == "confirm"
    with pytest.raises(NotFound):
        issue(scenario.a, note.pk, actor=scenario.denied)


def test_issue_refuses_invalid_scope_table_validity_uses_and_foreign_records(scenario, note):
    foreign = scenario.create(scenario.b, code="b-1", title="Outra organização")
    for kwargs, error in (
        ({"scope": "undeclared"}, InvalidInput),
        ({"table_key": "sk_tenancy.organization"}, Forbidden),
        ({"table_key": "unknown.table"}, NotFound),
        ({"expires_at": timezone.now() - timedelta(seconds=1)}, InvalidInput),
        ({"expires_at": timezone.now() + timedelta(days=91)}, InvalidInput),
        ({"max_uses": 0}, InvalidInput),
        ({"max_uses": 101}, InvalidInput),
    ):
        with pytest.raises(error):
            issue(scenario.a, note.pk, **kwargs)
    with pytest.raises(NotFound):
        issue(scenario.a, foreign.pk)
    with pytest.raises(NotFound):
        issue(scenario.a, uuid.uuid4())
    with system_context(reason="test:not-an-app", organization_id=scenario.a.pk), pytest.raises(Forbidden):
        PublicLinkService().issue(
            actor=None,
            scope="confirm",
            table_key=NOTE,
            record_id=note.pk,
            expires_at=timezone.now() + timedelta(days=1),
        )
    assert stored(scenario.a) == []


def test_unknown_expired_used_revoked_altered_or_foreign_links_get_the_same_neutral_page(scenario, note, monkeypatch):
    used = issue(scenario.a, note.pk)
    confirm(Client(), used.path)
    revoked = issue(scenario.a, note.pk)
    revoke = as_module(APP, PublicLinkService().revoke)
    with system_context(reason="job:example_notes", organization_id=scenario.a.pk):
        assert revoke(actor=None, link_id=revoked.sysid) is True
        assert revoke(actor=None, link_id=revoked.sysid) is False
        with pytest.raises(NotFound):
            revoke(actor=None, link_id=uuid.uuid4())
    live = issue(scenario.a, note.pk)
    altered = live.token[:-1] + ("A" if live.token[-1] != "A" else "B")
    paths = [
        used.path,
        revoked.path,
        f"/l/{scenario.a.pk}/{altered}/",
        f"/l/{scenario.a.pk}/short/",
        f"/l/{scenario.b.pk}/{live.token}/",  # The token of A under another organization.
        f"/l/{uuid.uuid4()}/{live.token}/",
    ]
    answers = [Client().get(path) for path in paths]
    assert {answer.status_code for answer in answers} == {404}
    assert len({answer.content for answer in answers}) == 1
    assert Client().get(live.path).status_code == 200
    # Expired: the same page.
    later = timezone.now() + timedelta(days=2)
    monkeypatch.setattr(services.timezone, "now", lambda: later)
    expired = Client().get(live.path)
    assert (expired.status_code, expired.content) == (404, answers[0].content)
    # A disabled app: the same page.
    monkeypatch.undo()
    with scenario.application_disabled():
        disabled = Client().get(live.path)
    assert (disabled.status_code, disabled.content) == (404, answers[0].content)


def test_the_handler_sees_only_the_visit_and_a_refused_form_spends_nothing(scenario, note, monkeypatch):
    seen = []

    def handler(visit):
        seen.append(visit)
        return HttpResponse("invalid form", status=400) if visit.form.get("answer") == "no" else HttpResponse("ok")

    monkeypatch.setitem(
        services._handlers,
        ("example_notes", "confirm"),
        services.PublicLinkRegistration("example_notes", "confirm", handler),
    )
    link = issue(scenario.a, note.pk, max_uses=2)
    client = Client()
    assert client.post(link.path, {"answer": "no"}).status_code == 400
    assert stored(scenario.a)[0].uses == 0
    assert client.post(link.path, {"answer": "yes"}).status_code == 200
    visit = seen[-1]
    assert isinstance(visit, PublicLinkVisit)
    assert (visit.organization_id, visit.scope, visit.table_key, visit.record_id) == (
        scenario.a.pk,
        "confirm",
        NOTE,
        note.pk,
    )
    assert (visit.method, visit.form, visit.uses_left) == ("POST", {"answer": "yes"}, 1)
    assert not hasattr(visit, "request") and not hasattr(visit, "user") and not hasattr(visit, "session")

    def broken(visit):
        raise RuntimeError("handler failed")

    monkeypatch.setitem(
        services._handlers,
        ("example_notes", "confirm"),
        services.PublicLinkRegistration("example_notes", "confirm", broken),
    )
    with pytest.raises(RuntimeError):
        client.post(link.path, {"answer": "yes"})
    assert stored(scenario.a)[0].uses == 1  # The failed action and the use roll back together.


def test_two_simultaneous_posts_of_a_single_use_link_have_one_winner(scenario, note, monkeypatch):
    from examples.notes import integrations

    def slow(visit):
        time.sleep(0.5)  # Holds the row lock while the other POST waits on it.
        return integrations.confirm(visit)

    monkeypatch.setitem(
        services._handlers,
        ("example_notes", "confirm"),
        services.PublicLinkRegistration("example_notes", "confirm", slow),
    )
    link = issue(scenario.a, note.pk)
    statuses, start = [], threading.Barrier(2)

    def visit():
        try:
            start.wait()
            statuses.append(Client().post(link.path).status_code)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=visit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [200, 404]
    assert stored(scenario.a)[0].uses == 1


def test_get_and_post_are_rate_limited(scenario, note, monkeypatch):
    monkeypatch.setattr(services, "ATTEMPTS_PER_MINUTE", 2)
    link = issue(scenario.a, note.pk)
    client = Client()
    assert [client.get(link.path).status_code for _ in range(3)] == [200, 200, 429]
    assert client.post(link.path).status_code == 429
    assert stored(scenario.a)[0].uses == 0


def test_issuance_and_use_are_audited_without_the_token(scenario, note):
    from skeleton.audit.models import AuditEvent

    link = issue(scenario.a, note.pk)
    confirm(Client(), link.path)
    with system_context(reason="test:audit", organization_id=scenario.a.pk):
        events = list(AuditEvent.objects.filter(record_sysid=link.sysid).order_by("created_at"))
    assert [event.operation for event in events] == ["create", "update"]
    assert events[1].source == "system:public_link:validated"
    assert events[0].changes["token_digest"]["redacted"]
    digest = hashlib.sha256(link.token.encode()).hexdigest()
    assert link.token not in repr([event.changes for event in events]) and digest not in repr(
        [event.changes for event in events]
    )


def test_the_organization_host_serves_the_link_and_e068_checks_the_handlers(scenario, monkeypatch):
    from types import SimpleNamespace

    from skeleton.system.checks.app_integrations import public_link_checks
    from skeleton.tenancy.site_middleware import allowed_global

    site = SimpleNamespace(organization_id=scenario.a.pk)
    assert allowed_global(f"/l/{scenario.a.pk}/token/", site)
    assert allowed_global(f"/hooks/{scenario.a.pk}/example_notes/provider/", site)
    assert not allowed_global(f"/l/{scenario.b.pk}/token/", site)
    assert public_link_checks() == []
    monkeypatch.setattr(services, "_handlers", {})
    # confirm, verify, kiosk
    assert [error.id for error in public_link_checks()] == ["skeleton.E068", "skeleton.E068", "skeleton.E068"]
    services.register("example_notes.confirm", lambda visit: None)
    services.register("example_notes.verify", lambda visit: None)
    services.register("example_notes.kiosk", lambda visit: None)
    services.register("example_notes.undeclared", lambda visit: None)
    assert [error.id for error in public_link_checks()] == ["skeleton.E068"]


# Permanent links (#1404): no validity, GET only, the declared query and the attached document.


def permanent(organization, record_id, *, actor=None):
    return issue(organization, record_id, actor=actor, scope="verify", expires_at=None)


def recording(monkeypatch, scope, answer):
    """Swap the handler of ``scope`` for one that records each visit and answers ``answer(visit)``."""
    seen = []

    def handler(visit):
        seen.append(visit)
        return answer(visit)

    monkeypatch.setitem(
        services._handlers, ("example_notes", scope), services.PublicLinkRegistration("example_notes", scope, handler)
    )
    return seen


@pytest.fixture
def document(scenario, note):
    """A rendered document of the note, read by the scenario's member."""
    from skeleton.documents import templates as template_service
    from skeleton.service_api.documents import DocumentService
    from skeleton.testing.documents import pdf_engine_double
    from skeleton.testing.jobs import run_pending_jobs

    with acting_as(scenario.admin_a, scenario.a) as actor:
        template_service.create_template(
            actor=actor, data={"code": "recibo", "name": "Recibo", "body_markdown": "Recibo de {anotacao}."}
        )
    with acting_as(scenario.member, scenario.a) as actor:
        info = DocumentService().issue(
            actor=actor, table_key=NOTE, record_id=note.pk, template="recibo", title="Recibo"
        )
    with pdf_engine_double():
        run_pending_jobs()
    with acting_as(scenario.member, scenario.a) as actor:
        return info.sysid, DocumentService().content(actor=actor, document_id=info.sysid)


def attach(scenario, link, document_id, *, actor=None):
    call = as_module(APP, PublicLinkService().attach_document)
    with acting_as(actor or scenario.member, scenario.a) as acting:
        return call(actor=acting, link_id=link.sysid, document_id=document_id)


def test_a_permanent_link_has_no_validity_and_answers_only_get(scenario, note, monkeypatch):
    seen = recording(monkeypatch, "verify", lambda visit: HttpResponse("ok"))
    link = permanent(scenario.a, note.pk)
    assert (link.permanent, link.expires_at) == (True, None)
    [row] = stored(scenario.a)
    assert (row.permanent, row.expires_at, row.document_id) == (True, None, None)
    client = Client()
    assert client.get(link.path).status_code == 200
    assert client.head(link.path).status_code == 200
    later = timezone.now() + timedelta(days=400)
    monkeypatch.setattr(services.timezone, "now", lambda: later)
    assert client.get(link.path).status_code == 200  # Past any validity a common link may have.
    monkeypatch.undo()
    seen = recording(monkeypatch, "verify", lambda visit: HttpResponse("ok"))
    unknown = client.get(f"/l/{scenario.a.pk}/{'x' * 43}/")
    posted = client.post(link.path)
    assert (posted.status_code, posted.content) == (404, unknown.content)
    assert seen == [] and stored(scenario.a)[0].uses == 0  # The handler never saw the POST.
    with system_context(reason="job:example_notes", organization_id=scenario.a.pk):
        assert as_module(APP, PublicLinkService().revoke)(actor=None, link_id=link.sysid) is True
    revoked = client.get(link.path)
    assert (revoked.status_code, revoked.content) == (404, unknown.content)


def test_the_validity_follows_the_kind_of_scope(scenario, note):
    with pytest.raises(InvalidInput):
        issue(scenario.a, note.pk, scope="verify", expires_at=timezone.now() + timedelta(days=1))
    with pytest.raises(InvalidInput):
        issue(scenario.a, note.pk, scope="confirm", expires_at=None)
    assert stored(scenario.a) == []


def test_a_get_hands_the_handler_only_the_declared_query(scenario, note, monkeypatch, settings):
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    seen = recording(monkeypatch, "verify", lambda visit: HttpResponse("ok"))
    link = permanent(scenario.a, note.pk)
    client = Client()
    client.get(link.path, {"code": ["first", "second"], "other": "x", "_format": "json"})
    client.get(link.path, {"code": "a" * 300})
    client.get(link.path)
    assert [visit.query for visit in seen] == [{"code": "first"}, {"code": "a" * 256}, {}]
    assert all(visit.permanent and visit.method == "GET" and not visit.has_document for visit in seen)
    # The handler gets its own address, to point a page back at itself, but never in a repr.
    assert {visit.url for visit in seen} == {link.url} and link.token not in repr(seen[0])
    # A scope that declares no query gets none, and a POST of a common link neither.
    confirmed = recording(monkeypatch, "confirm", lambda visit: HttpResponse("ok"))
    common = issue(scenario.a, note.pk, max_uses=2)
    client.get(common.path, {"code": "x"})
    client.post(f"{common.path}?code=x")
    assert [(visit.method, visit.query) for visit in confirmed] == [("GET", {}), ("POST", {})]


def test_the_attached_document_is_handed_over_to_whoever_has_the_code(scenario, note, document):
    document_id, content = document
    link = permanent(scenario.a, note.pk)
    client = Client()
    neutral = client.get(f"/l/{scenario.a.pk}/{'x' * 43}/").content
    # Before the attachment: the right code finds no document.
    assert client.get(link.path, {"code": note.code}).status_code == 401
    assert attach(scenario, link, document_id) is True
    assert attach(scenario, link, document_id) is False  # The same one again: nothing changes.
    assert stored(scenario.a)[0].document_id == document_id
    page = client.get(link.path)
    assert page.status_code == 200 and "Código da anotação" in page.content.decode()
    wrong = client.get(link.path, {"code": "errado"})
    assert wrong.status_code == 401 and content not in wrong.content
    pdf = client.get(link.path, {"code": note.code})
    assert (pdf.status_code, pdf["Content-Type"], pdf.content) == (200, "application/pdf", content)
    assert pdf["Content-Disposition"] == 'inline; filename="documento.pdf"'
    assert "no-store" in pdf["Cache-Control"] and pdf["Referrer-Policy"] == "same-origin"
    assert pdf["X-Content-Type-Options"] == "nosniff"
    # A file that no longer matches the seal is never handed over.
    from tests.integration.test_document_service import _stored

    _stored(scenario, document_id).write_bytes(content[:-1] + b"X")
    changed = client.get(link.path, {"code": note.code})
    assert (changed.status_code, changed.content) == (404, neutral)


def test_a_handler_that_answers_the_document_without_one_gets_the_neutral_page(scenario, note, monkeypatch):
    from skeleton.service_api.public_links import PublicLinkDocument

    recording(monkeypatch, "verify", lambda visit: PublicLinkDocument())
    link = permanent(scenario.a, note.pk)
    client = Client()
    neutral = client.get(f"/l/{scenario.a.pk}/{'x' * 43}/").content
    answer = client.get(link.path)
    assert (answer.status_code, answer.content) == (404, neutral)


def rendered_document(scenario, record):
    from skeleton.service_api.documents import DocumentService
    from skeleton.testing.documents import pdf_engine_double
    from skeleton.testing.jobs import run_pending_jobs

    with acting_as(scenario.member, scenario.a) as actor:
        info = DocumentService().issue(
            actor=actor, table_key=NOTE, record_id=record.pk, template="recibo", title="Recibo"
        )
    with pdf_engine_double():
        run_pending_jobs()
    return info.sysid


def test_attach_document_refuses_what_the_person_does_not_read_and_a_second_document(scenario, note, document):
    from skeleton.service_api.documents import DocumentService
    from skeleton.service_api.errors import Conflict

    document_id, _ = document
    link = permanent(scenario.a, note.pk)
    with pytest.raises(NotFound):
        attach(scenario, link, document_id, actor=scenario.denied)
    with pytest.raises(NotFound):
        attach(scenario, link, uuid.uuid4())
    with pytest.raises(InvalidInput):
        attach(scenario, link, "nao-e-uuid")
    with pytest.raises(NotFound):
        attach(scenario, IssuedLink(uuid.uuid4(), "verify", "", "", None, 1, "x" * 43), document_id)
    with acting_as(scenario.member, scenario.a) as acting, pytest.raises(Forbidden):
        PublicLinkService().attach_document(actor=acting, link_id=link.sysid, document_id=document_id)
    # A document of organization B, which the same person reads there.
    foreign = scenario.create(scenario.b, owner=scenario.member, code="b-2", title="De B")
    with acting_as(scenario.admin_b, scenario.b) as actor:
        from skeleton.documents import templates as template_service

        template_service.create_template(
            actor=actor, data={"code": "recibo", "name": "Recibo", "body_markdown": "Recibo de {anotacao}."}
        )
    with acting_as(scenario.member, scenario.b) as actor:
        theirs = DocumentService().issue(
            actor=actor, table_key=NOTE, record_id=foreign.pk, template="recibo", title="B"
        )
    with pytest.raises(NotFound):
        attach(scenario, link, theirs.sysid)
    # Not available yet.
    other = scenario.create(scenario.a, owner=scenario.member, code="n-2", title="Outra")
    with acting_as(scenario.member, scenario.a) as actor:
        pending = DocumentService().issue(actor=actor, table_key=NOTE, record_id=other.pk, template="recibo", title="R")
    with pytest.raises(NotFound):
        attach(scenario, link, pending.sysid)
    assert stored(scenario.a)[0].document_id is None
    # Once attached, the link keeps that document.
    assert attach(scenario, link, document_id) is True
    second = rendered_document(scenario, other)
    with pytest.raises(Conflict) as refused:
        attach(scenario, link, second)
    assert refused.value.code == "document_attached"
    # A revoked link takes no document.
    revoked = permanent(scenario.a, note.pk)
    with system_context(reason="job:example_notes", organization_id=scenario.a.pk):
        as_module(APP, PublicLinkService().revoke)(actor=None, link_id=revoked.sysid)
    with pytest.raises(NotFound):
        attach(scenario, revoked, document_id)


# A kiosk (#1453): a permanent link that takes a form, without spending a use, until too many refusals.


def kiosk(organization, record_id):
    return issue(organization, record_id, scope="kiosk", expires_at=None)


def post_code(client, path, code):
    page = client.get(path)
    assert page.status_code == 200, page.status_code
    return client.post(path, {"csrfmiddlewaretoken": form_token(page), "code": code}, HTTP_ORIGIN="http://testserver")


def test_a_kiosk_link_takes_a_form_without_spending_a_use(scenario, note):
    link = kiosk(scenario.a, note.pk)
    assert (link.permanent, link.expires_at) == (True, None)
    client = Client()
    for _ in range(3):
        answer = post_code(client, link.path, "n-1")
        assert answer.status_code == 200 and "Leia esta anotação" in answer.content.decode()
    [row] = stored(scenario.a)
    assert (row.uses, row.revoked_at) == (0, None)  # A device left on never wears out.


def test_a_kiosk_link_stops_after_its_failure_limit_without_calling_the_handler(scenario, note, monkeypatch):
    link = kiosk(scenario.a, note.pk)
    client = Client()
    unknown = client.get(f"/l/{scenario.a.pk}/{'x' * 43}/")
    first = post_code(client, link.path, "wrong")
    assert first.status_code == 401 and "Procure a recepção" not in first.content.decode()
    assert post_code(client, link.path, "wrong").status_code == 401
    last = post_code(client, link.path, "wrong")  # failure_limit 3 in the example manifest
    assert last.status_code == 401 and "Procure a recepção" in last.content.decode()
    from examples.notes import integrations

    original = integrations.kiosk
    seen = recording(monkeypatch, "kiosk", lambda visit: original(visit))
    token = form_token(client.get(link.path))
    blocked = client.post(link.path, {"csrfmiddlewaretoken": token, "code": "n-1"}, HTTP_ORIGIN="http://testserver")
    # The same neutral page as an unknown link, with 429; even the right code waits for the window.
    assert blocked.status_code == 429 and blocked.content == unknown.content
    assert [visit.method for visit in seen] == ["GET"]
    # The window passes: the link takes the form again.
    later = time.time() + services.FAILURE_WINDOW_S + 1
    from types import SimpleNamespace

    monkeypatch.setattr("skeleton.common.ratelimit.time", SimpleNamespace(time=lambda: later))
    assert post_code(client, link.path, "n-1").status_code == 200
    # The limit is the link's: another kiosk of the same note still answers.
    other = kiosk(scenario.a, note.pk)
    assert post_code(client, other.path, "n-1").status_code == 200


def test_the_kiosk_visit_tells_the_failures_left_and_a_revoked_kiosk_refuses(scenario, note, monkeypatch):
    seen = recording(monkeypatch, "kiosk", lambda visit: HttpResponse(status=422 if visit.method == "POST" else 200))
    link = kiosk(scenario.a, note.pk)
    client = Client()
    for _ in range(2):
        client.post(link.path, {"code": "x"})
    posts = [visit for visit in seen if visit.method == "POST"]
    assert [visit.failures_left for visit in posts] == [3, 2]
    assert all(visit.permanent and visit.query == {} and visit.form == {"code": "x"} for visit in posts)
    with system_context(reason="job:example_notes", organization_id=scenario.a.pk):
        assert as_module(APP, PublicLinkService().revoke)(actor=None, link_id=link.sysid) is True
    assert client.post(link.path, {"code": "x"}).status_code == 404
    assert len([visit for visit in seen if visit.method == "POST"]) == 2
