"""The audit of the organization by the name of the record (#1488): search, filters, names and restore."""

import re
from datetime import timedelta
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from skeleton.tenancy.context import request_context, system_context, tenant_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    return build_service_scenario(Note, slug="audit-page")


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def write(user, organization, code, title, *, change=None, visibility="organization", delete=False):
    from examples.notes.models import Note

    with request_context(actor=user, request_id=uuid4(), source="test:audit-page"):
        with tenant_context(organization_id=organization.pk, actor=user, source="test:audit-page"):
            note = Note(organization=organization, owner=user, visibility=visibility, code=code, title=title)
            note.save()
            if change:
                for name, value in change.items():
                    setattr(note, name, value)
                note.save(update_fields=set(change))
            if delete:
                note.delete()
    return note


def page(organization, **params):
    url = reverse("web:audit", kwargs={"organization_id": organization.pk})
    return url if not params else url + "?" + "&".join(f"{key}={value}" for key, value in params.items())


def search(client, organization, term, kind="records"):
    url = reverse("web:audit-search", kwargs={"organization_id": organization.pk, "kind": kind})
    response = client.post(url, {"q": term})
    assert response.status_code == 200, response.content
    return [item["value"] for item in response.json()["results"]], response


def body_of(html):
    return html.split("<main", 1)[1]


def test_the_page_names_records_and_people_and_shows_before_and_after(scenario):
    note = write(scenario.member, scenario.a, "A-1", "Sala antiga", change={"title": "Sala nova"})
    html = body_of(login(scenario.admin_a).get(page(scenario.a, record_sysid=note.pk)).content.decode())
    record = reverse("web:record", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk})
    assert f'<a class="cell-primary" href="{record}">Sala nova</a>' in html and "Anotações" in html
    row = re.search(r"<td>Título</td><td[^>]*>([^<]*)</td><td[^>]*>([^<]*)</td>", html)
    assert row.groups() == ("Sala antiga", "Sala nova")
    # The filter keeps the record by its name, and the address only its identifier.
    assert re.search(rf'<option value="{note.pk}"[^>]*selected[^>]*>Sala nova</option>', html)
    assert "owning_group" not in html and "[REDACTED]" not in html


def test_personal_and_sensitive_columns_only_say_that_they_changed(scenario):
    with table_spec_override(KEY, sensitive_fields=("title",)):
        note = write(scenario.member, scenario.a, "A-2", "segredo-um", change={"body": "segredo-corpo"})
        html = login(scenario.admin_a).get(page(scenario.a, record_sysid=note.pk)).content.decode()
    changes = html.split('class="audit-changes"', 1)[1]
    assert "Mudou. O conteúdo não é mostrado." in changes and "segredo-corpo" not in html


def test_search_finds_only_what_the_person_may_audit(scenario, subtests):
    from skeleton.access.models import TablePermission

    shared = write(scenario.member, scenario.a, "A-3", "Contrato da sala")
    private = write(scenario.admin_a, scenario.a, "A-4", "Contrato reservado", visibility="private")
    foreign = write(scenario.admin_b, scenario.b, "B-1", "Contrato de fora")
    with subtests.test("by name, in the organization"):
        found, response = search(login(scenario.admin_a), scenario.a, "contrato")
        assert str(shared.pk) in found and str(foreign.pk) not in found
        assert response["Cache-Control"] and "no-store" in response["Cache-Control"]
    with subtests.test("a member finds only the records they read"):
        found, _ = search(login(scenario.member), scenario.a, "contrato")
        assert str(shared.pk) in found and str(private.pk) not in found
    with subtests.test("the term only goes by POST"):
        url = reverse("web:audit-search", kwargs={"organization_id": scenario.a.pk, "kind": "records"})
        assert login(scenario.admin_a).get(url, {"q": "contrato"}).status_code == 405
        other = reverse("web:audit-search", kwargs={"organization_id": scenario.a.pk, "kind": "roles"})
        assert login(scenario.admin_a).post(other, {"q": "contrato"}).status_code == 404
    with subtests.test("another organization answers like a missing one"):
        url = reverse("web:audit-search", kwargs={"organization_id": scenario.a.pk, "kind": "records"})
        assert login(scenario.admin_b).post(url, {"q": "contrato"}).status_code == 404
    with subtests.test("without the audit permission nothing is found"):
        with system_context(reason="test:audit-page", organization_id=scenario.a.pk):
            TablePermission.objects.filter(table__model_label=KEY, action="audit").delete()
        assert search(login(scenario.member), scenario.a, "contrato")[0] == []
        assert search(login(scenario.member), scenario.a, "member", kind="people")[0] == []


def test_people_are_searched_by_name_and_never_by_email(scenario):
    from skeleton.accounts.services import update_profile

    with request_context(actor=scenario.member, request_id=None, source="test:audit-page"):
        update_profile(scenario.member, data={"first_name": "Beatriz", "last_name": "Exemplo"})
    client = login(scenario.admin_a)
    found, response = search(client, scenario.a, "beatriz", kind="people")
    assert found == [str(scenario.member.pk)] and scenario.member.email not in response.content.decode()
    assert search(client, scenario.a, scenario.member.email, kind="people")[0] == []
    outsider, _ = search(client, scenario.a, "admin_b", kind="people")
    assert str(scenario.admin_b.pk) not in outsider


def test_a_removed_record_offers_the_restore_page_only_to_who_may_restore(scenario):
    note = write(scenario.member, scenario.a, "A-5", "Sala removida", delete=True)
    restore = reverse(
        "web:record-restore", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": note.pk}
    )
    client = login(scenario.admin_a)
    assert str(note.pk) in search(client, scenario.a, "removida")[0]
    html = client.get(page(scenario.a, record_sysid=note.pk)).content.decode()
    assert f'href="{restore}"' in html and "removido" in html
    # The page is the existing one: it asks, posts the revision and refuses a stale one.
    form = client.get(restore).content.decode()
    revision = int(re.search(r'name="revision" value="(\d+)"', form).group(1))
    assert client.post(restore, {"revision": revision - 1}).status_code == 409
    assert client.post(restore, {"revision": revision}).status_code == 302
    assert f'href="{restore}"' not in client.get(page(scenario.a, record_sysid=note.pk)).content.decode()


def test_the_period_is_30_days_until_something_is_filtered(scenario):

    note = write(scenario.member, scenario.a, "A-6", "Sala do período")
    client = login(scenario.admin_a)
    html = client.get(page(scenario.a)).content.decode()
    first = (timezone.localdate() - timedelta(days=29)).isoformat()
    assert re.search(r'<option value="30"[^>]* selected', html)
    assert f'<input type="hidden" name="from" value="{first}">' in html  # The export takes the same period.
    html = client.get(page(scenario.a, record_sysid=note.pk)).content.decode()
    assert re.search(r'<option value="all"[^>]* selected', html) and 'name="from" value="2' not in html
    assert client.get(page(scenario.a, period="7", operation="create")).status_code == 200
    assert client.get(page(scenario.a, period="8")).status_code == 400
    assert client.get(page(scenario.a, operation="truncate")).status_code == 400


def test_a_page_of_the_audit_has_a_constant_query_cost(scenario):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    client = login(scenario.admin_a)
    write(scenario.member, scenario.a, "Q-0", "Primeira", change={"title": "Primeira 2"})
    client.get(page(scenario.a))
    with CaptureQueriesContext(
        connection,
    ) as few:
        client.get(page(scenario.a))
    for number in range(8):
        write(scenario.member, scenario.a, f"Q-{number + 1}", f"Sala {number}", change={"title": f"Outra {number}"})
    with CaptureQueriesContext(connection) as many:
        client.get(page(scenario.a))
    assert len(many) <= len(few) + 1
