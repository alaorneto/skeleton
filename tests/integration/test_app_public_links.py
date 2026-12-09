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
    assert [error.id for error in public_link_checks()] == ["skeleton.E068"]
    services.register("example_notes.confirm", lambda visit: None)
    services.register("example_notes.undeclared", lambda visit: None)
    assert [error.id for error in public_link_checks()] == ["skeleton.E068"]
