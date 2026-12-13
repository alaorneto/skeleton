"""Undo after a reversible action (#1260): deleting a record offers "Desfazer", which restores it."""

import re

import pytest
from django.test import Client
from django.urls import reverse

from tests.support import login
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]

TABLE = "example_notes.note"
PASSWORD = "Fixture-only-password-2026!"
FORM = re.compile(r'<form method="post" action="([^"]+)" class="shrink-0">(.*?)</form>', re.S)


def test_delete_offers_an_undo_that_restores_with_csrf(subtests):
    from examples.notes.models import Note

    fixture = build_security_fixture()
    with actor_tenant(fixture.admin, fixture.a):
        note = Note(organization=fixture.a, owner=fixture.admin, code="UNDO-1", title="Undo")
        note.save()
    client = login(fixture.admin, password=PASSWORD)
    kwargs = {"organization_id": fixture.a.pk, "table_key": TABLE, "sysid": note.pk}
    page = client.get(reverse("web:record-delete", kwargs=kwargs)).content.decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
    response = client.post(
        reverse("web:record-delete", kwargs=kwargs),
        {"revision": note.revision, "csrfmiddlewaretoken": token},
        follow=True,
    )
    html = response.content.decode()
    with subtests.test("the list shows the toast source with the undo form"):
        assert "data-flash data-undo" in html and "Registro removido." in html
        action, inner = FORM.search(html).groups()
        assert action == reverse("web:record-restore", kwargs=kwargs)
        assert 'name="csrfmiddlewaretoken"' in inner and 'name="revision"' in inner
    with subtests.test("shown once: a reload has no undo"):
        assert "data-undo" not in client.get(response.request["PATH_INFO"]).content.decode()
    with subtests.test("without the CSRF token the undo is refused"):
        revision = re.search(r'name="revision" value="(\d+)"', inner).group(1)
        anonymous_csrf = Client(enforce_csrf_checks=True)
        anonymous_csrf.cookies = client.cookies
        assert anonymous_csrf.post(action, {"revision": revision}).status_code == 403
    with subtests.test("the undo restores the record"):
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', inner).group(1)
        assert client.post(action, {"revision": revision, "csrfmiddlewaretoken": token}).status_code == 302
        with actor_tenant(fixture.admin, fixture.a):
            assert Note.objects.get(pk=note.pk).deleted_at is None
