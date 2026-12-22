"""Global search over the marked tables (#581) and the search providers of apps (#1245)."""

import json
import logging

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from skeleton.records.search import FAILED_EVENT, Group, Hit, global_search
from skeleton.system.registry import GlobalSearchPolicy
from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, register_search_provider
from skeleton.testing.registries import isolated_search_providers, table_spec_override
from skeleton.testing.service_api import acting_as, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"
CODES = "example_notes.codes"
PEOPLE = "skeleton.people"


@pytest.fixture
def scenario():
    from examples.notes.models import Note
    from skeleton.tenancy.context import system_context

    scenario = build_service_scenario(Note, slug="global-search")
    scenario.notes = {
        "S-1": scenario.create(scenario.a, owner=scenario.member, code="S-1", title="Contrato de locação"),
        "S-2": scenario.create(scenario.a, owner=scenario.member, code="S-2", title="Ação judicial trabalhista"),
        "S-3": scenario.create(
            scenario.a, owner=scenario.admin_a, code="S-3", title="Contrato confidencial", visibility="private"
        ),
        "B-1": scenario.create(scenario.b, owner=scenario.admin_b, code="B-1", title="Contrato da outra organização"),
    }
    deleted = scenario.create(scenario.a, owner=scenario.member, code="S-4", title="Contrato excluído")
    with system_context(reason="fixture:global-search-deleted", organization_id=scenario.a.pk):
        deleted.delete()
    scenario.notes["S-4"] = deleted
    return scenario


def run(user, organization, term="contrato", limit=5):
    with acting_as(user, organization):
        return global_search(user=user, term=term, limit=limit)


def titles(groups):
    return {hit.label for group in groups for hit in group.hits}


def test_reads_only_what_the_actor_reads(scenario, subtests):
    notes = scenario.notes
    with subtests.test("authorized member"):
        groups = run(scenario.member, scenario.a)
        record = reverse(
            "web:record", kwargs={"organization_id": scenario.a.pk, "table_key": KEY, "sysid": notes["S-1"].pk}
        )
        assert groups == (
            Group(
                key=KEY,
                label="Anotações",
                hits=(Hit(sysid=notes["S-1"].pk, label="Contrato de locação", url=record),),
                has_more=False,
                table_key=KEY,
            ),
        )
    with subtests.test("prefix of the last word"):
        assert titles(run(scenario.member, scenario.a, "contr")) == {"Contrato de locação"}
    with subtests.test("private of another person: owner and administrator only"):
        assert titles(run(scenario.admin_a, scenario.a)) == {"Contrato de locação", "Contrato confidencial"}
    with subtests.test("A/B"):
        assert titles(run(scenario.admin_b, scenario.b)) == {"Contrato da outra organização"}
        assert titles(run(scenario.member, scenario.b)) == {"Contrato da outra organização"}
        assert "Contrato da outra organização" not in titles(run(scenario.admin_a, scenario.a, "contr"))
    with subtests.test("soft-deleted records never appear"):
        assert "Contrato excluído" not in titles(run(scenario.admin_a, scenario.a))
    with subtests.test("default deny"):
        assert run(scenario.denied, scenario.a) == ()
    with subtests.test("no match, no group"):
        assert run(scenario.member, scenario.a, "inexistente") == ()
    with subtests.test("unmarked table is left out even with search_fields"):
        with table_spec_override(KEY, global_search=None):
            assert run(scenario.member, scenario.a) == ()
    with subtests.test("limit and has_more"):
        one = run(scenario.admin_a, scenario.a, limit=1)
        assert len(one[0].hits) == 1 and one[0].has_more is True
        two = run(scenario.admin_a, scenario.a, limit=2)
        assert len(two[0].hits) == 2 and two[0].has_more is False


def test_private_record_of_the_member_appears_to_its_owner(scenario):
    scenario.create(scenario.a, owner=scenario.member, code="S-5", title="Contrato pessoal", visibility="private")
    assert "Contrato pessoal" in titles(run(scenario.member, scenario.a))
    assert "Contrato pessoal" in titles(run(scenario.admin_a, scenario.a))


def test_disabled_application_gives_nothing(scenario):
    with scenario.application_disabled():
        assert run(scenario.member, scenario.a) == ()
    assert run(scenario.member, scenario.a) != ()


def test_invalid_input_is_refused(scenario, subtests):
    for term in ("a", "x" * 201, 5, None):
        with subtests.test(term=term), pytest.raises(ValidationError):
            run(scenario.member, scenario.a, term)
    for limit in (0, 21, "5", True):
        with subtests.test(limit=limit), pytest.raises(ValidationError):
            run(scenario.member, scenario.a, limit=limit)


def test_query_count_does_not_depend_on_the_limit(scenario):
    for code in ("S-6", "S-7", "S-8"):
        scenario.create(scenario.a, owner=scenario.member, code=code, title=f"Contrato {code}")
    with acting_as(scenario.member, scenario.a):
        global_search(user=scenario.member, term="contrato", limit=1)  # Warm the per-process caches.
        with CaptureQueriesContext(connection) as few:
            global_search(user=scenario.member, term="contrato", limit=1)
        with CaptureQueriesContext(connection) as many:
            found = global_search(user=scenario.member, term="contrato", limit=20)
    assert len(found[0].hits) == 4
    assert len(few) == len(many)


def test_e043_refuses_incoherent_marks(subtests):
    from skeleton.system.checks import record_contract_checks

    def e043():
        return [error for error in record_contract_checks(None) if error.id == "skeleton.E044"]

    assert e043() == []
    for name, changes in (
        ("not exposed", {"expose_api": False}),
        ("no search_fields", {"search_fields": ()}),
        ("not a policy", {"global_search": True}),
        ("negative order", {"global_search": GlobalSearchPolicy(order=-1)}),
        ("order too large", {"global_search": GlobalSearchPolicy(order=10000)}),
        ("bool order", {"global_search": GlobalSearchPolicy(order=True)}),
        ("no title field", {"read_fields": ("body", "owner", "visibility", "owning_group")}),
    ):
        with subtests.test(name), table_spec_override(KEY, **changes):
            assert len(e043()) == 1


# --- Search providers (#1245) ---


def keys(groups):
    return [group.key for group in groups]


def note_page(organization, note):
    return reverse("example_notes:note", kwargs={"organization_id": organization.pk, "note_id": note.pk})


def test_provider_of_the_example_app_adds_its_group_in_its_order(scenario, subtests):
    """``example_notes.codes`` (order 50) finds the note by its exact code and opens the app's own page."""
    from skeleton.testing.people import add_member, make_person

    notes = scenario.notes
    alfa = scenario.create(scenario.a, owner=scenario.member, code="alfa", title="Alfa em andamento")
    person = make_person(email="alfa.souza@global-search.example.test", first_name="Alfa", last_name="Souza")
    add_member(organization=scenario.a, user=person)
    with subtests.test("title, detail and the address of the app, never web:record"):
        groups = run(scenario.member, scenario.a, "S-1")
        codes = next(group for group in groups if group.key == CODES)
        assert codes == Group(
            key=CODES,
            label="Anotações por código",
            hits=(Hit(sysid=None, label="Contrato de locação", url=note_page(scenario.a, notes["S-1"]), detail="S-1"),),
            has_more=False,
        )
        records = reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": KEY})
        assert codes.table_key == "" and not codes.hits[0].url.startswith(records)  # Never the generic record page.
    with subtests.test("in the declared order among the groups of tables"):
        # Provider of the app (50), then the marked table (100); "Pessoas" (900) only for whom reads the members.
        assert keys(run(scenario.member, scenario.a, "alfa")) == [CODES, KEY]
        assert keys(run(scenario.admin_a, scenario.a, "alfa")) == [CODES, KEY, PEOPLE]
        with table_spec_override(KEY, global_search=GlobalSearchPolicy(order=10)):
            assert keys(run(scenario.admin_a, scenario.a, "alfa")) == [KEY, CODES, PEOPLE]
    with subtests.test("only one group"):
        with acting_as(scenario.admin_a, scenario.a):
            assert keys(global_search(user=scenario.admin_a, term="alfa", only=CODES)) == [CODES]
            assert keys(global_search(user=scenario.admin_a, term="alfa", only=KEY)) == [KEY]
            assert global_search(user=scenario.admin_a, term="alfa", only="example_notes.none") == ()
    with subtests.test("private of another person"):
        assert CODES not in keys(run(scenario.member, scenario.a, "S-3"))
        assert CODES in keys(run(scenario.admin_a, scenario.a, "S-3"))
    with subtests.test("A/B: the provider reads through authorized_queryset"):
        assert CODES not in keys(run(scenario.member, scenario.a, "B-1"))
        found = run(scenario.member, scenario.b, "B-1")
        assert [hit.url for group in found if group.key == CODES for hit in group.hits] == [
            note_page(scenario.b, notes["B-1"])
        ]
        assert CODES not in keys(run(scenario.admin_b, scenario.b, "alfa"))
        assert alfa.pk and PEOPLE not in keys(run(scenario.admin_b, scenario.b, "alfa"))
    with subtests.test("soft-deleted"):
        assert CODES not in keys(run(scenario.admin_a, scenario.a, "S-4"))


class Spy:
    """A provider that counts its calls; what it finds would show whoever reaches it."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, *, actor, term, limit):
        self.calls.append((actor.pk, term, limit))
        if self.error is not None:
            raise self.error
        return ProviderResults(hits=(ProviderHit(label="Achado do espião", url="/o/x/spy/", detail="d"),))


@pytest.fixture
def spy():
    with isolated_search_providers():
        spy = Spy()
        register_search_provider(
            SearchProvider(
                name="example_notes.spy",
                owner_app="example_notes",
                label="Espião",
                search=spy,
                order=1,
                table_key=KEY,
                action="read",
            )
        )
        yield spy


def test_provider_runs_only_for_whom_may_see_it(scenario, spy, subtests):
    from skeleton.system.search_providers import visible_providers
    from skeleton.testing.external import acting_external, enable_portal, grant_external_access

    with subtests.test("authorized member: called once, with the clean term and the limit"):
        groups = run(scenario.member, scenario.a, "  contrato   de  ", limit=3)
        assert keys(groups)[0] == "example_notes.spy" and "Achado do espião" in titles(groups)
        assert spy.calls == [(scenario.member.pk, "contrato de", 3)]
    with subtests.test("gate not satisfied (default deny)"):
        spy.calls.clear()
        assert run(scenario.denied, scenario.a) == () and spy.calls == []
    with subtests.test("owner app inactive"):
        spy.calls.clear()
        with scenario.application_disabled():
            assert run(scenario.member, scenario.a) == ()
            assert run(scenario.admin_a, scenario.a) == ()
        assert spy.calls == []
        assert "Achado do espião" in titles(run(scenario.member, scenario.a))
    with subtests.test("external person"):
        spy.calls.clear()
        enable_portal(scenario.a)
        grant_external_access(scenario.a, scenario.member)  # The same person, now in the portal context.
        with acting_external(scenario.member, scenario.a):
            assert visible_providers(scenario.member) == ()
            with pytest.raises(PermissionDenied):
                global_search(user=scenario.member, term="contrato")
        assert spy.calls == []
    with subtests.test("another actor than the context's"):
        spy.calls.clear()
        with acting_as(scenario.member, scenario.a):
            assert "Achado do espião" not in titles(global_search(user=scenario.admin_a, term="contrato"))
        assert spy.calls == []
    with subtests.test("no organization in the context"):
        from uuid import uuid4

        from skeleton.tenancy.context import request_context

        with request_context(actor=scenario.member, request_id=uuid4(), source="test:global-search"):
            assert visible_providers(scenario.member) == ()


def test_a_provider_that_fails_leaves_only_its_group_out_and_never_logs_the_term(scenario, caplog, subtests):
    from skeleton.common.logging import SecurityJSONFormatter
    from skeleton.service_api import Forbidden, NotFound

    term = "contrato"

    def bad_query(**kwargs):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist")
        return ProviderResults(hits=())

    def wrong_shape(**kwargs):
        return [{"label": "Contrato", "url": "/o/x/"}]

    def raising(error):
        def search(*, actor, term, limit):
            raise error

        return search

    cases = {
        "exception with the term in its message": (raising(RuntimeError(f"no result for {term}")), True),
        "database error": (bad_query, True),
        "not the contract": (wrong_shape, True),
        "service refusal": (raising(Forbidden()), False),
        "not found": (raising(NotFound()), False),
        "permission denied": (raising(PermissionDenied()), False),
    }
    for name, (search, logged) in cases.items():
        with subtests.test(name), isolated_search_providers():
            register_search_provider(
                SearchProvider(name="example_notes.broken", owner_app="example_notes", label="Quebrado", search=search)
            )
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="skeleton.security"):
                groups = run(scenario.member, scenario.a, term)
                with acting_as(scenario.member, scenario.a):
                    # The transaction of the request survives the app's failed query (savepoint).
                    assert scenario.model.objects.count() >= 0
            assert keys(groups) == [KEY] and titles(groups) == {"Contrato de locação"}
            records = [record for record in caplog.records if getattr(record, "event", "") == FAILED_EVENT]
            assert bool(records) is logged
            for record in records:
                payload = json.loads(SecurityJSONFormatter().format(record))
                assert payload["reason_code"] == "example_notes.broken" and payload["level"] == "ERROR"
                assert term not in json.dumps(payload) and term not in record.getMessage()


def test_addresses_outside_the_origin_are_discarded(scenario, subtests):
    def search(*, actor, term, limit):
        return ProviderResults(
            hits=(
                ProviderHit(label="Fora 1", url="https://evil.test/o/x/"),
                ProviderHit(label="Fora 2", url="//evil.test/o/x/"),
                ProviderHit(label="Fora 3", url="javascript:alert(1)"),
                ProviderHit(label="Fora 4", url=f"/o/x/?q={term}"),
                ProviderHit(label="Dentro", url="/o/x/inside/", detail="ok"),
            ),
            has_more=True,
            more_url="https://evil.test/all/",
        )

    with isolated_search_providers():
        register_search_provider(
            SearchProvider(name="example_notes.links", owner_app="example_notes", label="Links", search=search)
        )
        groups = run(scenario.member, scenario.a, "inexistente")
    assert groups == (
        Group(
            key="example_notes.links",
            label="Links",
            hits=(Hit(sysid=None, label="Dentro", url="/o/x/inside/", detail="ok"),),
            has_more=True,
        ),
    )


def test_people_provider_is_for_whom_reads_the_member_list(scenario, subtests):
    """The core's own provider, "Pessoas": the same authorization of the member list (members.view)."""
    from skeleton.testing.people import add_member, make_person

    maria = make_person(email="maria.lima@global-search.example.test", first_name="Maria", last_name="Lima")
    membership = add_member(organization=scenario.a, user=maria)
    only_b = make_person(email="mario.lima@global-search.example.test", first_name="Mario", last_name="Lima")
    add_member(organization=scenario.b, user=only_b)

    def people(user, organization, term):
        return [group for group in run(user, organization, term) if group.key == PEOPLE]

    with subtests.test("by name: title, e-mail and role as the detail and the membership in the access area"):
        (group,) = people(scenario.admin_a, scenario.a, "maria lim")
        assert group.label == "Pessoas" and group.table_key == "" and group.has_more is False
        (hit,) = group.hits
        assert (hit.sysid, hit.label, hit.detail) == (None, "Maria Lima", f"{maria.email} · Membro")
        assert hit.url == reverse(
            "web:access-edit",
            kwargs={"organization_id": scenario.a.pk, "resource": "memberships", "sysid": membership.pk},
        )
    with subtests.test("by e-mail"):
        assert [hit.label for hit in people(scenario.admin_a, scenario.a, "maria.lima@")[0].hits] == ["Maria Lima"]
    with subtests.test("every word must match"):
        assert people(scenario.admin_a, scenario.a, "maria souza") == []
    with subtests.test("who does not read the member list gets no group"):
        assert people(scenario.member, scenario.a, "maria") == []
        assert people(scenario.denied, scenario.a, "maria") == []
    with subtests.test("A/B"):
        assert [hit.label for hit in people(scenario.admin_a, scenario.a, "lima")[0].hits] == ["Maria Lima"]
        assert [hit.label for hit in people(scenario.admin_b, scenario.b, "lima")[0].hits] == ["Mario Lima"]
    with subtests.test("limit, has_more and the list where the search goes on"):
        (group,) = people(scenario.admin_a, scenario.a, "global-search.example.test")
        assert len(group.hits) == 4 and group.has_more is False and group.more_url == ""
        with acting_as(scenario.admin_a, scenario.a):
            (group,) = global_search(user=scenario.admin_a, term="global-search.example.test", limit=2, only=PEOPLE)
        assert len(group.hits) == 2 and group.has_more is True
        assert group.more_url == reverse(
            "web:access-list", kwargs={"organization_id": scenario.a.pk, "resource": "memberships"}
        )
    with subtests.test("the function itself denies by default"):
        from skeleton.access.people_search import search_people

        with acting_as(scenario.member, scenario.a), pytest.raises(PermissionDenied):
            search_people(actor=scenario.member, term="maria", limit=5)


def test_providers_cost_a_fixed_number_of_queries(scenario):
    """App states and permissions are read once, whatever the number of providers (gates)."""

    def search(*, actor, term, limit):
        return ProviderResults(hits=())

    def measure(count):
        with isolated_search_providers():
            for index in range(count):
                register_search_provider(
                    SearchProvider(
                        name=f"example_notes.extra_{index}",
                        owner_app="example_notes",
                        label=f"Extra {index}",
                        search=search,
                        table_key=KEY,
                    )
                )
            with acting_as(scenario.member, scenario.a):
                global_search(user=scenario.member, term="contrato")  # Warm the per-process caches.
            with acting_as(scenario.member, scenario.a):
                with CaptureQueriesContext(connection) as queries:
                    global_search(user=scenario.member, term="contrato")
        # Savepoints of the providers are not reads.
        return [query["sql"] for query in queries if "SAVEPOINT" not in query["sql"].upper()]

    assert len(measure(1)) == len(measure(6))


def test_context_signals_annotate_prioritize_and_isolate(scenario, caplog, subtests):
    """Context signals (#1382): batch call, max weight, up to 2 badges, gates, failures and tenant isolation."""
    from skeleton.common.logging import SecurityJSONFormatter
    from skeleton.records.search import SIGNAL_FAILED_EVENT
    from skeleton.system.search_providers import HitBadge, SearchSignal, Signal, register_search_signal

    n1 = scenario.notes["S-1"]
    n2 = scenario.create(scenario.a, owner=scenario.member, code="S-10", title="Contrato de manutenção")
    n3 = scenario.create(scenario.a, owner=scenario.member, code="S-11", title="Contrato de consultoria")
    calls = []

    def provider_with_refs(*, actor, term, limit):
        return ProviderResults(
            hits=(
                ProviderHit(label="Primeiro", url="/o/x/1/", ref=n1.pk, concept="example_notes.patient"),
                ProviderHit(label="Segundo", url="/o/x/2/", ref=n2.pk, concept="example_notes.patient"),
                ProviderHit(label="Terceiro", url="/o/x/3/", ref=n3.pk, concept="example_notes.patient"),
            )
        )

    def strong_signal(*, actor, refs):
        calls.append(("strong", actor.pk, tuple(refs)))
        return {
            n3.pk: Signal(badge=HitBadge("Aguardando", "warning"), weight=80),
            n2.pk: Signal(badge=HitBadge("Confirmada", "brand"), weight=30),
        }

    def weak_signal(*, actor, refs):
        calls.append(("weak", actor.pk, tuple(refs)))
        return {
            n3.pk: Signal(badge=HitBadge("14:30", "brand"), weight=40),
            n2.pk: Signal(badge=HitBadge("Retorno", "neutral"), weight=30),
        }

    with subtests.test("single batch call, max weight ordering, two badges"), isolated_search_providers():
        register_search_provider(
            SearchProvider(
                name="example_notes.patients",
                owner_app="example_notes",
                label="Pacientes",
                search=provider_with_refs,
                order=10,
                concept="example_notes.patient",
            )
        )
        register_search_signal(
            SearchSignal(
                name="example_notes.strong",
                owner_app="example_notes",
                concept="example_notes.patient",
                providers=("example_notes.patients",),
                annotate=strong_signal,
                order=10,
            )
        )
        register_search_signal(
            SearchSignal(
                name="example_notes.weak",
                owner_app="example_notes",
                concept="example_notes.patient",
                providers=("example_notes.patients",),
                annotate=weak_signal,
                order=20,
            )
        )
        groups = run(scenario.member, scenario.a, "contrato")
        patients = next(g for g in groups if g.key == "example_notes.patients")
        assert [hit.label for hit in patients.hits] == ["Terceiro", "Segundo", "Primeiro"]
        assert patients.hits[0].badges == (HitBadge("Aguardando", "warning"), HitBadge("14:30", "brand"))
        assert patients.hits[1].badges == (HitBadge("Confirmada", "brand"), HitBadge("Retorno", "neutral"))
        assert patients.hits[2].badges == ()
        assert calls == [
            ("strong", scenario.member.pk, (n1.pk, n2.pk, n3.pk)),
            ("weak", scenario.member.pk, (n1.pk, n2.pk, n3.pk)),
        ]

    with subtests.test("table with global_search receives ref and table_key as concept"), isolated_search_providers():
        register_search_signal(
            SearchSignal(
                name="example_notes.note_priority",
                owner_app="example_notes",
                concept=KEY,
                providers=(KEY,),
                annotate=lambda *, actor, refs: {
                    n3.pk: Signal(badge=HitBadge("Urgente", "danger"), weight=90),
                },
            )
        )
        groups = run(scenario.member, scenario.a, "contrato")
        table_group = next(g for g in groups if g.key == KEY)
        assert table_group.hits[0].sysid == n3.pk
        assert table_group.hits[0].badges == (HitBadge("Urgente", "danger"),)

    with (
        subtests.test("failing and refusing signals drop only themselves, without leaking text"),
        isolated_search_providers(),
    ):

        def broken(*, actor, refs):
            raise RuntimeError("segredo da pilula confidencial")

        def denied(*, actor, refs):
            raise PermissionDenied("sem acesso")

        register_search_signal(
            SearchSignal(
                name="example_notes.broken",
                owner_app="example_notes",
                concept=KEY,
                annotate=broken,
                order=1,
            )
        )
        register_search_signal(
            SearchSignal(
                name="example_notes.denied",
                owner_app="example_notes",
                concept=KEY,
                annotate=denied,
                order=2,
            )
        )
        register_search_signal(
            SearchSignal(
                name="example_notes.ok",
                owner_app="example_notes",
                concept=KEY,
                annotate=lambda *, actor, refs: {n2.pk: Signal(badge=HitBadge("Ativa", "success"), weight=70)},
                order=3,
            )
        )
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="skeleton.security"):
            groups = run(scenario.member, scenario.a, "contrato")
        table_group = next(g for g in groups if g.key == KEY)
        assert table_group.hits[0].sysid == n2.pk
        assert table_group.hits[0].badges == (HitBadge("Ativa", "success"),)
        records = [record for record in caplog.records if getattr(record, "event", "") == SIGNAL_FAILED_EVENT]
        assert len(records) == 1
        payload = json.loads(SecurityJSONFormatter().format(records[0]))
        assert payload["reason_code"] == "example_notes.broken"
        dumped = json.dumps(payload).casefold()
        assert "contrato" not in dumped and "segredo" not in dumped and "confidencial" not in dumped

    with subtests.test("gate unsatisfied and disabled app skip signal"), isolated_search_providers():
        ran = []
        register_search_signal(
            SearchSignal(
                name="example_notes.gated",
                owner_app="example_notes",
                concept=KEY,
                annotate=lambda *, actor, refs: ran.append("called") or {},
                capability="members.view",
            )
        )
        run(scenario.member, scenario.a, "contrato")
        assert ran == []
        run(scenario.admin_a, scenario.a, "contrato")
        assert ran == ["called"]
        ran.clear()
        with scenario.application_disabled():
            run(scenario.admin_a, scenario.a, "contrato")
        assert ran == []

    with subtests.test("organization B never receives organization A signals"), isolated_search_providers():
        from skeleton.tenancy.context import current_context

        seen_orgs = []

        def org_scoped_signal(*, actor, refs):
            org = current_context().organization_id
            seen_orgs.append((org, tuple(refs)))
            if org == scenario.a.pk:
                return {ref: Signal(badge=HitBadge("Org A", "brand"), weight=50) for ref in refs}
            return {}

        register_search_signal(
            SearchSignal(
                name="example_notes.org_scoped",
                owner_app="example_notes",
                concept=KEY,
                annotate=org_scoped_signal,
            )
        )
        b_groups = run(scenario.admin_b, scenario.b, "contrato")
        assert b_groups[0].hits[0].badges == ()
        assert seen_orgs == [(scenario.b.pk, (scenario.notes["B-1"].pk,))]

    with subtests.test("external person is refused before any signal runs"), isolated_search_providers():
        from skeleton.system.search_providers import visible_signals
        from skeleton.tenancy.context import external_context, system_context
        from skeleton.tenancy.models import ExternalAccess, ExternalAccessPolicy
        from skeleton.testing.people import make_person

        external_person = make_person(email="external@global-search.example.test", first_name="Externa")
        with system_context(reason="test:external-access", organization_id=scenario.a.pk):
            ExternalAccessPolicy.objects.update_or_create(organization=scenario.a, defaults={"enabled": True})
            ExternalAccess.objects.create(
                organization=scenario.a, user=external_person, app_label="example_notes", is_active=True
            )

        ran = []
        register_search_signal(
            SearchSignal(
                name="example_notes.ext_check",
                owner_app="example_notes",
                concept=KEY,
                annotate=lambda *, actor, refs: ran.append("called") or {},
            )
        )
        with external_context(
            organization_id=scenario.a.pk,
            actor=external_person,
            request_id=n1.pk,
            source="test:external-search",
        ):
            assert visible_signals(external_person) == ()
            with pytest.raises(PermissionDenied):
                global_search(user=external_person, term="contrato")
        assert ran == []


def test_people_search_name_and_email_scope(scenario):
    from skeleton.service_api.organizations import OrganizationService
    from skeleton.testing.people import add_member, make_person

    person = make_person(email="joao@empresa.example.test", first_name="João", last_name="da Silva")
    add_member(organization=scenario.a, user=person)
    service = OrganizationService()
    with acting_as(scenario.admin_a, scenario.a):
        for term in ("joao silv", "silva joão", "jaão silva", "@empresa"):
            (group,) = global_search(user=scenario.admin_a, term=term, only=PEOPLE)
            assert [hit.label for hit in group.hits] == ["João da Silva"]
            assert [p.sysid for p in service.members(actor=scenario.admin_a, query=term).items] == [person.pk]
    with acting_as(scenario.member, scenario.a):
        assert not service.members(actor=scenario.member, query="@empresa").items
        (hit,) = service.members(actor=scenario.member, query="jaão silva").items
        assert hit.email is None
    with acting_as(scenario.admin_b, scenario.b):
        assert not service.members(actor=scenario.admin_b, query="@empresa").items
