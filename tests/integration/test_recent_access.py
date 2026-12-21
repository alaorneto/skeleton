"""Recent search accesses (#1384): recording, palette, search page, clear/undo, isolation, retention and privacy."""

import io
import json
import re
import zipfile
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.records.search import global_search, list_recent
from skeleton.service_api.errors import Forbidden, InvalidInput
from skeleton.service_api.memo import request_memo
from skeleton.service_api.search import SearchService
from skeleton.system.models import RecentAccess
from skeleton.system.recent_access import (
    STORED_LIMIT,
    VISIBLE_LIMIT,
    purge_here,
)
from skeleton.system.search_providers import (
    HitBadge,
    ProviderHit,
    ProviderResults,
    SearchProvider,
    SearchSignal,
    Signal,
    register_search_provider,
    register_search_signal,
)
from skeleton.tenancy.context import external_context, system_context
from skeleton.tenancy.models import ExternalAccess, ExternalAccessPolicy, Membership
from skeleton.testing.people import make_person
from skeleton.testing.registries import isolated_search_providers
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    scenario = build_service_scenario(Note, slug="recent-access")
    scenario.n1 = scenario.create(scenario.a, owner=scenario.member, code="R-1", title="Contrato Primeiro")
    scenario.n2 = scenario.create(scenario.a, owner=scenario.member, code="R-2", title="Contrato Segundo")
    scenario.private_admin = scenario.create(
        scenario.a, owner=scenario.admin_a, code="R-3", title="Contrato Privado Admin", visibility="private"
    )
    scenario.other_org = scenario.create(
        scenario.b, owner=scenario.admin_b, code="RB-1", title="Contrato Organização B"
    )
    return scenario


def login(user, *, enforce_csrf_checks=False):
    client = Client()
    assert client.post(reverse("account_login"), {"login": user.email, "password": FIXTURE_PASSWORD}).status_code == 302
    client.handler.enforce_csrf_checks = enforce_csrf_checks
    return client


def record_url(org, note):
    return reverse("web:record", kwargs={"organization_id": org.pk, "table_key": KEY, "sysid": note.pk})


def palette_recent_url(org):
    return reverse("web:search-palette-recent", kwargs={"organization_id": org.pk})


def search_recent_url(org):
    return reverse("web:search-recent", kwargs={"organization_id": org.pk})


def remove_url(org):
    return reverse("web:search-recent-remove", kwargs={"organization_id": org.pk})


def clear_url(org):
    return reverse("web:search-recent-clear", kwargs={"organization_id": org.pk})


def undo_url(org):
    return reverse("web:search-recent-undo", kwargs={"organization_id": org.pk})


def search_page_url(org):
    return reverse("web:search", kwargs={"organization_id": org.pk})


def test_open_records_appear_newest_first_in_palette_and_search_page(scenario, subtests):
    member = login(scenario.member)
    assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200
    assert member.get(record_url(scenario.a, scenario.n2)).status_code == 200

    with subtests.test("palette without term lists both newest first with concept label"):
        response = member.post(palette_recent_url(scenario.a))
        content = response.content.decode()
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
        assert "Recentes" in content and "Limpar recentes" in content and "Anotações" in content
        assert content.index("Contrato Segundo") < content.index("Contrato Primeiro")
        assert "Aberto por você hoje" not in content  # Core signal does not stamp the recent list itself.

    with subtests.test("search page carries deferred region and works without JS via render_fragment"):
        page_html = member.get(search_page_url(scenario.a)).content.decode()
        assert search_recent_url(scenario.a) in page_html
        no_js = member.get(search_recent_url(scenario.a))
        content = no_js.content.decode()
        assert no_js.status_code == 200 and "<html" in content
        assert content.index("Contrato Segundo") < content.index("Contrato Primeiro")
        assert "Remover dos recentes" in content and "Limpar recentes" in content
        frag = member.get(search_recent_url(scenario.a), HTTP_X_SKELETON_FRAGMENT="1")
        assert frag.status_code == 200 and frag["X-Skeleton-Fragment"] == "1" and "<html" not in frag.content.decode()

    with subtests.test("core signal skeleton.recent annotates results opened today"):
        with acting_as(scenario.member, scenario.a):
            groups = global_search(user=scenario.member, term="contrato")
        table_group = next(g for g in groups if g.key == KEY)
        badges = {hit.sysid: hit.badges for hit in table_group.hits}
        assert badges[scenario.n1.pk] == (HitBadge("Aberto por você hoje", "neutral"),)
        assert badges[scenario.n2.pk] == (HitBadge("Aberto por você hoje", "neutral"),)


def test_remove_clear_undo_and_reopen_never_delete_rows_by_http(scenario, subtests):
    member = login(scenario.member)
    assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200
    assert member.get(record_url(scenario.a, scenario.n2)).status_code == 200

    with subtests.test("remove one item marks cleared_at, returns undo notice, and undo restores it"):
        response = member.post(
            remove_url(scenario.a),
            {"concept": KEY, "ref": str(scenario.n2.pk)},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        content = response.content.decode()
        assert response.status_code == 200
        assert "Contrato Segundo" not in content and "Contrato Primeiro" in content
        assert "Removido dos recentes." in content and "Desfazer" in content
        with system_context(reason="test:assert-no-http-delete", organization_id=scenario.a.pk):
            assert RecentAccess.objects.filter(user=scenario.member).count() == 2
            assert RecentAccess.objects.get(user=scenario.member, ref=scenario.n2.pk).cleared_at is not None

        undo_resp = member.post(
            undo_url(scenario.a),
            {"scope": "item", "concept": KEY, "ref": str(scenario.n2.pk)},
            HTTP_X_REQUESTED_WITH="fetch",
        )
        assert "Contrato Segundo" in undo_resp.content.decode()

    with subtests.test("clear all marks cleared_at with batch; undo restores only that batch"):
        # Remove n1 individually first, then clear all (which clears only n2).
        member.post(remove_url(scenario.a), {"concept": KEY, "ref": str(scenario.n1.pk)}, HTTP_X_REQUESTED_WITH="fetch")
        cleared = member.post(clear_url(scenario.a), HTTP_X_REQUESTED_WITH="fetch")
        content = cleared.content.decode()
        assert "Contrato Segundo" not in content and "Recentes limpos." in content
        batch = re.search(r'name="batch" value="([^"]+)"', content).group(1)
        with system_context(reason="test:assert-clear-keeps-rows", organization_id=scenario.a.pk):
            assert RecentAccess.objects.filter(user=scenario.member).count() == 2

        restored = member.post(undo_url(scenario.a), {"scope": "all", "batch": batch}, HTTP_X_REQUESTED_WITH="fetch")
        restored_html = restored.content.decode()
        assert "Contrato Segundo" in restored_html and "Contrato Primeiro" not in restored_html

    with subtests.test("reopening a cleared record brings it back"):
        assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200
        content = member.post(palette_recent_url(scenario.a)).content.decode()
        assert content.index("Contrato Primeiro") < content.index("Contrato Segundo")

    with subtests.test("non-JS form remove and undo flow on search-recent page"):
        r = member.post(
            remove_url(scenario.a),
            {"concept": KEY, "ref": str(scenario.n1.pk), "next": search_recent_url(scenario.a)},
            follow=True,
        )
        html = r.content.decode()
        assert r.status_code == 200 and "Contrato Primeiro" not in html and "Desfazer" in html


def test_recent_signal_distinguishes_two_concepts_with_the_same_ref(scenario):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from skeleton.system.recent_access import annotate_recent_today, remove_recent

    ref = uuid4()

    def search(*, actor, term, limit):
        return ProviderResults(hits=(ProviderHit(label="Pessoa", url="/local/", ref=ref),))

    with isolated_search_providers():
        for concept in ("example_notes.patient", "example_notes.contact"):
            register_search_provider(
                SearchProvider(
                    name=concept,
                    owner_app="example_notes",
                    label=concept,
                    concept=concept,
                    search=search,
                    resolve=lambda *, actor, refs: {},
                )
            )
        with acting_as(scenario.member, scenario.a):
            SearchService().record_recent_access(actor=scenario.member, concept="example_notes.patient", ref=ref)
        with acting_as(scenario.member, scenario.a):
            groups = global_search(user=scenario.member, term="Pessoa")
            badges = {group.key: group.hits[0].badges for group in groups}
            assert badges["example_notes.patient"] and not badges["example_notes.contact"]
            patient = ("example_notes.patient", ref)
            refs = (patient, ("example_notes.contact", ref))
            midnight = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
            rows = RecentAccess.objects.filter(user=scenario.member, concept=patient[0], ref=ref)
            rows.update(accessed_at=midnight - timedelta(microseconds=1))
            assert annotate_recent_today(actor=scenario.member, refs=refs) == {}
            rows.update(accessed_at=midnight)
            with CaptureQueriesContext(connection) as queries:
                signals = annotate_recent_today(actor=scenario.member, refs=refs)
            assert len(queries) == 1 and set(signals) == {patient} and signals[patient].weight == 10
            assert remove_recent(scenario.member, concept=patient[0], ref=ref)
            assert annotate_recent_today(actor=scenario.member, refs=refs) == {}


def test_app_provider_resolve_badges_and_failure_isolation(scenario, subtests):
    member = login(scenario.member)
    p1, p2 = uuid4(), uuid4()

    def resolve_patients(*, actor, refs):
        data = {
            p1: ProviderHit(label="Maria Silva", url="/o/x/patients/1/", detail="Prontuário 10"),
            p2: ProviderHit(label="João Souza", url="/o/x/patients/2/", detail="Prontuário 20"),
        }
        return {ref: data[ref] for ref in refs if ref in data}

    with isolated_search_providers():
        register_search_provider(
            SearchProvider(
                name="example_notes.patients",
                owner_app="example_notes",
                label="Pacientes",
                search=lambda *, actor, term, limit: ProviderResults(hits=()),
                concept="example_notes.patient",
                resolve=resolve_patients,
            )
        )
        register_search_signal(
            SearchSignal(
                name="example_notes.waiting",
                owner_app="example_notes",
                concept="example_notes.patient",
                providers=("example_notes.patients",),
                annotate=lambda *, actor, refs: {
                    p1: Signal(badge=HitBadge("Aguardando", "warning"), weight=80),
                },
            )
        )
        with acting_as(scenario.member, scenario.a):
            SearchService().record_recent_access(actor=scenario.member, concept="example_notes.patient", ref=p1)
            SearchService().record_recent_access(actor=scenario.member, concept="example_notes.patient", ref=p2)
        with acting_as(scenario.member, scenario.a):
            items = list_recent(scenario.member)
        assert [(i.label, i.concept_label, i.detail, i.badges) for i in items] == [
            ("João Souza", "Pacientes", "Prontuário 20", ()),
            ("Maria Silva", "Pacientes", "Prontuário 10", (HitBadge("Aguardando", "warning"),)),
        ]
        palette_html = member.post(palette_recent_url(scenario.a)).content.decode()
        assert (
            "Pacientes · Prontuário 10" in palette_html
            and "badge-warning" in palette_html
            and "Aguardando" in palette_html
        )

        with subtests.test("app disabled drops its recent items silently"):
            with scenario.application_disabled(), acting_as(scenario.member, scenario.a):
                assert list_recent(scenario.member) == ()

        with subtests.test("failing resolve drops only that concept"):
            assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200
            register_search_provider(
                SearchProvider(
                    name="example_notes.broken_res",
                    owner_app="example_notes",
                    label="Quebrado",
                    search=lambda *, actor, term, limit: ProviderResults(hits=()),
                    concept="example_notes.broken_item",
                    resolve=lambda *, actor, refs: (_ for _ in ()).throw(RuntimeError("boom")),
                )
            )
            with acting_as(scenario.member, scenario.a):
                SearchService().record_recent_access(
                    actor=scenario.member, concept="example_notes.broken_item", ref=uuid4()
                )
            with acting_as(scenario.member, scenario.a):
                surviving = list_recent(scenario.member)
            assert any(i.ref == scenario.n1.pk for i in surviving)


def test_losing_read_permission_or_soft_delete_hides_recent_item(scenario):
    member = login(scenario.member)
    assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200
    with acting_as(scenario.member, scenario.a):
        assert [i.ref for i in list_recent(scenario.member)] == [scenario.n1.pk]
    with system_context(reason="test:soft-delete-recent", organization_id=scenario.a.pk):
        scenario.n1.delete()
    with acting_as(scenario.member, scenario.a):
        assert list_recent(scenario.member) == ()


def test_isolation_security_csrf_head_rest_and_external(scenario, subtests):
    member = login(scenario.member)
    admin = login(scenario.admin_a)
    assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200

    with subtests.test("another member and organization admin never see member's recents"):
        assert "Contrato Primeiro" not in admin.post(palette_recent_url(scenario.a)).content.decode()
        assert "Contrato Primeiro" not in login(scenario.denied).post(palette_recent_url(scenario.a)).content.decode()

    with subtests.test("organization B never sees organization A recents"):
        assert "Contrato Primeiro" not in member.post(palette_recent_url(scenario.b)).content.decode()

    with subtests.test("HEAD, REST API and 404 do not record recents"):
        assert member.head(record_url(scenario.a, scenario.n2)).status_code == 200
        api_url = reverse(
            "api:record",
            kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": scenario.n2.pk},
        )
        assert member.get(api_url).status_code == 200
        assert member.get(record_url(scenario.a, scenario.private_admin)).status_code == 404
        with acting_as(scenario.member, scenario.a):
            assert [i.ref for i in list_recent(scenario.member)] == [scenario.n1.pk]

    with subtests.test("CSRF required on palette recent, remove, clear and undo"):
        csrf_client = login(scenario.member, enforce_csrf_checks=True)
        assert csrf_client.post(palette_recent_url(scenario.a)).status_code == 403
        assert csrf_client.post(remove_url(scenario.a), {"concept": KEY, "ref": str(scenario.n1.pk)}).status_code == 403
        assert csrf_client.post(clear_url(scenario.a)).status_code == 403
        assert (
            csrf_client.post(
                undo_url(scenario.a), {"scope": "item", "concept": KEY, "ref": str(scenario.n1.pk)}
            ).status_code
            == 403
        )

    with subtests.test("external person is refused"):
        ext = make_person(email="ext@recent-access.example.test", first_name="Externa")
        with system_context(reason="test:ext-recent", organization_id=scenario.a.pk):
            ExternalAccessPolicy.objects.update_or_create(organization=scenario.a, defaults={"enabled": True})
            ExternalAccess.objects.create(organization=scenario.a, user=ext, app_label="example_notes", is_active=True)
        with external_context(organization_id=scenario.a.pk, actor=ext, request_id=uuid4(), source="test:ext"):
            with pytest.raises(Forbidden):
                SearchService().record_recent_access(actor=ext, concept=KEY, ref=scenario.n1.pk)
            with pytest.raises(PermissionDenied):
                list_recent(ext)

    with subtests.test("invalid inputs on service API"):
        with acting_as(scenario.member, scenario.a):
            with pytest.raises(InvalidInput):
                SearchService().record_recent_access(actor=scenario.member, concept="BadConcept", ref=scenario.n1.pk)


def test_recording_in_on_commit_preserves_caller_request_memo(scenario):
    calls = []

    def loader():
        calls.append(1)
        return "cached-value"

    with acting_as(scenario.member, scenario.a):
        assert request_memo("example_notes.test", "k", loader) == "cached-value"
        SearchService().record_recent_access(actor=scenario.member, concept=KEY, ref=scenario.n1.pk)
        assert request_memo("example_notes.test", "k", loader) == "cached-value"
    assert len(calls) == 1  # Memo was NOT cleared by record_recent_access.


def test_retention_job_cap_of_50_and_visible_limit_of_10(scenario):
    now = timezone.now()
    former = make_person(email="former@recent-access.example.test", first_name="Ex")
    with system_context(reason="test:retention-setup", organization_id=scenario.a.pk):
        Membership.objects.create(organization=scenario.a, user=former, is_active=False)
        # 1. Former member row
        RecentAccess.objects.create(organization=scenario.a, user=former, concept=KEY, ref=uuid4(), accessed_at=now)
        # 2. Expired row (> 90 days)
        RecentAccess.objects.create(
            organization=scenario.a,
            user=scenario.member,
            concept=KEY,
            ref=uuid4(),
            accessed_at=now - timedelta(days=120),
        )
        # 3. 55 live rows for member (5 beyond STORED_LIMIT=50)
        notes = []
        for idx in range(55):
            note = scenario.create(scenario.a, owner=scenario.member, code=f"CAP-{idx}", title=f"Nota {idx}")
            notes.append(note)
        for idx, note in enumerate(notes):
            RecentAccess.objects.create(
                organization=scenario.a,
                user=scenario.member,
                concept=KEY,
                ref=note.pk,
                accessed_at=now - timedelta(minutes=55 - idx),
            )

    with acting_as(scenario.member, scenario.a):
        visible = list_recent(scenario.member)
        assert len(visible) == VISIBLE_LIMIT
        assert visible[0].ref == notes[-1].pk

    with system_context(reason="test:retention-run", organization_id=scenario.a.pk):
        deleted = purge_here()
        assert deleted == 7  # 1 former + 1 expired + 5 overflow beyond 50
        assert RecentAccess.objects.filter(user=former).count() == 0
        assert RecentAccess.objects.filter(user=scenario.member).count() == STORED_LIMIT
        remaining = set(RecentAccess.objects.filter(user=scenario.member).values_list("ref", flat=True))
        assert notes[-1].pk in remaining and notes[0].pk not in remaining


def test_retention_rechecks_a_reopen_and_breaks_ties_by_sysid(scenario, monkeypatch):
    from skeleton.system import recent_access

    now = timezone.now()
    with acting_as(scenario.member, scenario.a), pytest.raises(PermissionDenied):
        purge_here()
    with system_context(reason="test:retention-race", organization_id=scenario.a.pk):
        rows = RecentAccess.objects.bulk_create(
            [
                RecentAccess(organization=scenario.a, user=scenario.member, concept=KEY, ref=uuid4(), accessed_at=now)
                for _ in range(STORED_LIMIT + 3)
            ]
        )
        ids = sorted(row.pk for row in rows)
        delete = recent_access._delete_unchanged
        monkeypatch.setattr(recent_access, "RETENTION_BATCH", 2)

        def reopen(query, candidates):
            monkeypatch.setattr(recent_access, "_delete_unchanged", delete)
            assert ids[2] in candidates
            query.filter(pk=ids[2]).update(accessed_at=now + timedelta(seconds=1))
            return delete(query, candidates)

        monkeypatch.setattr(recent_access, "_delete_unchanged", reopen)
        assert purge_here() == 3
        assert set(RecentAccess.objects.values_list("pk", flat=True)) == {ids[2], *ids[4:]}


def test_privacy_export_includes_recent_accesses_and_erasure_removes_them(scenario):
    from skeleton.accounts.erasure import forget_in_organization
    from skeleton.accounts.privacy import export_my_data

    member = login(scenario.member)
    assert member.get(record_url(scenario.a, scenario.n1)).status_code == 200

    raw_zip = export_my_data(scenario.member)
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as archive:
        payload = json.loads(archive.read("dados.json"))
    org_a = next(org for org in payload["organizations"] if org["sysid"] == str(scenario.a.pk))
    assert len(org_a["recent_accesses"]) == 1
    entry = org_a["recent_accesses"][0]
    assert entry["concept"] == KEY and entry["sysid"] == str(scenario.n1.pk) and entry["accessed_at"]

    with system_context(reason="test:erasure-recent", organization_id=scenario.a.pk):
        forget_in_organization(user_id=str(scenario.member.pk))
        assert RecentAccess.objects.filter(user=scenario.member).count() == 0
