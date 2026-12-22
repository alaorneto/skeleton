"""The slot contribution contract kit (#1054) against correct and defective contributions.

``slots_orders`` owns a customer screen with one slot of each kind (and a portal slot);
``slots_crm`` contributes to them, reading the subject (a note of ``examples.notes`` standing in
for a customer) through ``NoteService``. Correct contributions pass every step; each typical
defect fails at its own step. PostgreSQL with the runtime role.
"""

import dataclasses
from uuid import UUID, uuid4

import pytest

from skeleton.service_api import NotFound
from skeleton.system.slots import Highlight, Notice, Slot, SlotContribution, contribute, declare_slot
from skeleton.tenancy.context import current_context
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import build_service_scenario
from skeleton.testing.slots import (
    DEFERRED_PANEL_STEPS,
    SLOT_CONTRACT_STEPS,
    SlotContractError,
    assert_slot_contract,
    isolated_slots,
    render_slot_for,
    resolve_slot_for,
)

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app, pytest.mark.no_api_contract]
ORDERS, CRM = "slots_orders", "slots_crm"
HIGHLIGHTS, NOTICES, PANELS = f"{ORDERS}.customer_highlights", f"{ORDERS}.customer_notices", f"{ORDERS}.customer_panels"
ACTIONS, TABS, PORTAL = f"{ORDERS}.customer_actions", f"{ORDERS}.customer_tabs", f"{ORDERS}.portal_notices"
SUITE, BASE, SIDE = "com.example.slots-suite", "slots_base", "slots_side"
RECENT_TEMPLATE = "example_notes/widgets/recent.html"
LEAKY_TEMPLATE = "slots_kit/leaky.html"
FORM_TEMPLATE = "slots_crm/form.html"
FORM_SOURCE = """<form method="post" action="{% url 'slots_crm:loyalty' organization_id=organization_id customer_id=notes.0.sysid %}" id="ask">
{% csrf_token %}<button type="submit">Pedir</button></form>"""
NOTE_TABLE = "example_notes.note"


def note(actor, customer_id):
    from examples.notes.service_api import NoteService

    return NoteService().get_note(actor=actor, note_id=customer_id)


def loyalty(*, request, actor, customer_id):
    found = note(actor, customer_id)
    return Highlight(label="Anotação", value=found.code, href_name=f"{CRM}:loyalty", href_args=("customer_id",))


def overdue(*, request, actor, customer_id):
    return Notice(tone="warning", title=f"Pendência em {note(actor, customer_id).code}")


def summary(*, request, actor, customer_id):
    return {"notes": [note(actor, customer_id)]}


def open_action(*, request, actor, customer_id):
    note(actor, customer_id)
    return None


def unchecked(*, request, actor, customer_id):
    return Highlight(label="Sem reautorização", value="42")


def constant(*, request, actor, customer_id):
    return Highlight(label="Sem conferir o sujeito", value="7")


def broken(*, request, actor, customer_id):
    raise RuntimeError("an error of the app")


CORRECT = {
    f"{CRM}.loyalty": SlotContribution(HIGHLIGHTS, f"{CRM}.loyalty", CRM, "Fidelidade", context=loyalty),
    f"{CRM}.overdue": SlotContribution(NOTICES, f"{CRM}.overdue", CRM, "Cobrança", context=overdue),
    f"{CRM}.summary": SlotContribution(
        PANELS, f"{CRM}.summary", CRM, "Resumo", context=summary, template=RECENT_TEMPLATE
    ),
    # A deferred panel (#1166): the page draws its region, its route runs the context.
    f"{CRM}.later": SlotContribution(
        PANELS, f"{CRM}.later", CRM, "Depois", context=summary, template=RECENT_TEMPLATE, deferred=True
    ),
    f"{CRM}.open": SlotContribution(
        ACTIONS, f"{CRM}.open", CRM, "Abrir no CRM", context=open_action, url_name=f"{CRM}:loyalty"
    ),
    # A bare tab: only the gate decides, so in B its link must be the one of B.
    f"{CRM}.history": SlotContribution(
        TABS, f"{CRM}.history", CRM, "Histórico", url_name=f"{CRM}:history", table_key=NOTE_TABLE
    ),
}
DEFECTIVE = {
    # No gate and a context that never asks the app's service: the denied person sees it.
    f"{CRM}.unchecked": (SlotContribution(HIGHLIGHTS, f"{CRM}.unchecked", CRM, "x", context=unchecked), 2),
    # Gated, but the context never reads the subject: it shows in B for a subject of A.
    f"{CRM}.leaky_context": (
        SlotContribution(HIGHLIGHTS, f"{CRM}.leaky_context", CRM, "x", context=constant, table_key=NOTE_TABLE),
        5,
    ),
    # The panel's own template puts data in the query string of a link.
    f"{CRM}.leaky_link": (
        SlotContribution(PANELS, f"{CRM}.leaky_link", CRM, "x", context=summary, template=LEAKY_TEMPLATE),
        7,
    ),
    # An error of the app: nobody sees it, and the hint names the logged failure.
    f"{CRM}.broken": (SlotContribution(NOTICES, f"{CRM}.broken", CRM, "x", context=broken), 1),
    # A route that does not take the subject: skeleton.E056 already says so.
    f"{CRM}.summary_tab": (SlotContribution(TABS, f"{CRM}.summary_tab", CRM, "x", url_name=f"{CRM}:summary"), 0),
}


def manifest(label):
    from skeleton.system.app_registry import AppManifest

    return AppManifest(app_label=label, label=label, description="Fixture of the slot kit tests")


@pytest.fixture
def leaky_template(settings):
    """A panel template that links with a query string, served by the locmem loader for the test."""
    engine = dict(settings.TEMPLATES[0])
    options = dict(engine.get("OPTIONS", {}))
    source = (
        "{% for note in notes %}<a href=\"{% url 'slots_crm:loyalty' organization_id=organization_id "
        'customer_id=note.sysid %}?code={{ note.code }}">{{ note.title }}</a>{% endfor %}'
    )
    options["loaders"] = [
        ("django.template.loaders.locmem.Loader", {LEAKY_TEMPLATE: source, FORM_TEMPLATE: FORM_SOURCE}),
        "django.template.loaders.filesystem.Loader",
        "django.template.loaders.app_directories.Loader",
    ]
    engine.update(APP_DIRS=False, OPTIONS=options)
    settings.TEMPLATES = [engine, *settings.TEMPLATES[1:]]


@pytest.fixture
def registry(settings):
    from skeleton.system.app_registry import register_app, unregister_app

    settings.ROOT_URLCONF = "slots_fixture_urls"
    with isolated_slots(keep_existing=False):
        for label in (ORDERS, CRM):
            register_app(manifest(label))
        for item in (
            Slot(HIGHLIGHTS, ORDERS, "highlight", ("customer_id",), "Destaques do cliente"),
            Slot(NOTICES, ORDERS, "notice", ("customer_id",), "Avisos do cliente"),
            Slot(PANELS, ORDERS, "panel", ("customer_id",), "Painéis do cliente"),
            Slot(ACTIONS, ORDERS, "action", ("customer_id",), "Ações do cliente"),
            Slot(TABS, ORDERS, "tab", ("customer_id",), "Abas do cliente"),
        ):
            declare_slot(item)
        for item in CORRECT.values():
            contribute(item)
        for item, _step in DEFECTIVE.values():
            contribute(item)
        try:
            yield
        finally:
            for label in (ORDERS, CRM):
                unregister_app(label)


@pytest.fixture
def scenario(registry):
    from examples.notes.models import Note

    found = build_service_scenario(Note, slug="slots-kit")
    for label in (ORDERS, CRM):
        open_app(label)
        for organization in (found.a, found.b):
            activate_app(label, organization.pk)
    return found


@pytest.fixture
def suite_scenario(registry, monkeypatch):
    """The slot owner is a required member of a suite and the contributing app is outside it (#1402).

    ``slots_orders`` and ``slots_base`` are the suite's required members; ``slots_crm`` depends on
    ``slots_orders`` and ``slots_side`` only on ``slots_base``, both outside the suite. Switching
    ``slots_orders`` off switches the whole suite off, which the core refuses while either is on.
    """
    from examples.notes.models import Note
    from skeleton.system import app_registry

    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.unregister_app(CRM)
    for label, dependencies in ((CRM, (ORDERS,)), (BASE, ()), (SIDE, (BASE,))):
        app_registry.register_app(dataclasses.replace(manifest(label), dependencies=dependencies))
    app_registry.register_suite(
        app_registry.SuiteManifest(
            suite_id=SUITE,
            name="Pedidos",
            description="Fixture of the slot kit tests",
            version="0.1.0",
            publisher="example",
            required=(ORDERS, BASE),
        )
    )
    found = build_service_scenario(Note, slug="slots-kit-suite")
    for label in (ORDERS, BASE, CRM, SIDE):
        open_app(label)
        for organization in (found.a, found.b):
            activate_app(label, organization.pk)
    try:
        yield found
    finally:
        for label in (BASE, SIDE):
            app_registry.unregister_app(label)


def customers(scenario):
    def make(organization):
        return {"customer_id": scenario.create(organization, title="Cliente", code=f"C-{uuid4().hex[:6]}").pk}

    return make


def contract(name, scenario, **changes):
    values = {
        "scenario": scenario,
        "subject_factory": customers(scenario),
        "allowed_actor": scenario.member,
        "denied_actor": scenario.denied,
    }
    return assert_slot_contract(name, **{**values, **changes})


def test_correct_contributions_of_every_kind_pass(scenario, leaky_template, subtests):
    for name, item in CORRECT.items():
        with subtests.test(name):
            expected = (*SLOT_CONTRACT_STEPS, *(DEFERRED_PANEL_STEPS if item.deferred else ()))
            assert contract(name, scenario) == expected


def test_each_typical_defect_fails_at_its_step(scenario, leaky_template, subtests):
    for name, (_item, step) in DEFECTIVE.items():
        with subtests.test(name):
            with pytest.raises(SlotContractError) as caught:
                contract(name, scenario)
            assert caught.value.step == step, str(caught.value)
            assert str(caught.value).startswith(f"Slot contract of {name}, step {step} ({SLOT_CONTRACT_STEPS[step]}):")
    with subtests.test("the hint of a failing context names the logged failure"):
        with pytest.raises(SlotContractError, match=r"slots\.contribution_failed \(RuntimeError\)"):
            contract(f"{CRM}.broken", scenario)
    with subtests.test("the hint of a filtered contribution names the filters"):
        with pytest.raises(SlotContractError, match="gate"):
            contract(f"{CRM}.loyalty", scenario, allowed_actor=scenario.denied)


def test_the_preconditions_fail_with_a_clear_message(scenario, subtests):
    with subtests.test("a contribution nobody registered"):
        with pytest.raises(SlotContractError, match="no contribution is registered") as caught:
            contract(f"{CRM}.absent", scenario)
        assert caught.value.step == 0
    with subtests.test("a contribution to a slot nobody declared"):
        contribute(SlotContribution(f"{ORDERS}.absent", f"{CRM}.inert", CRM, "x", context=unchecked))
        with pytest.raises(SlotContractError, match="is not declared"):
            contract(f"{CRM}.inert", scenario)
    with subtests.test("a subject that does not fit the slot"):
        with pytest.raises(SlotContractError, match="does not fit") as caught:
            contract(f"{CRM}.loyalty", scenario, subject_factory=lambda organization: {"customer_id": "x"})
        assert caught.value.step == 0
    with subtests.test("an allowed person without access in B proves nothing in step 5"):
        with pytest.raises(SlotContractError) as caught:
            contract(f"{CRM}.loyalty", scenario, allowed_actor=scenario.admin_a)
        assert caught.value.step == 5


def test_the_kit_leaves_the_apps_and_the_registry_as_it_found_them(scenario):
    from skeleton.system import slots
    from skeleton.system.applications import application_state
    from skeleton.testing.service_api import acting_as

    before = dict(slots._contributions)
    contract(f"{CRM}.loyalty", scenario)
    assert slots._contributions == before and slots._contributions[f"{CRM}.loyalty"].context is loyalty
    with acting_as(scenario.admin_a, scenario.a):
        assert application_state(ORDERS)["enabled"] and application_state(CRM)["enabled"]


def test_a_contribution_from_outside_the_suite_of_the_slot_owner_passes(suite_scenario, subtests):
    from skeleton.system.applications import application_state
    from skeleton.testing.service_api import acting_as

    for name in (f"{CRM}.loyalty", f"{CRM}.history"):
        with subtests.test(name):
            assert contract(name, suite_scenario) == tuple(SLOT_CONTRACT_STEPS)
    with subtests.test("every app is on again, the one that depends on another member too"):
        with acting_as(suite_scenario.admin_a, suite_scenario.a):
            assert all(application_state(label)["enabled"] for label in (ORDERS, BASE, CRM, SIDE))
    with subtests.test("a defect still fails at its step"):
        with pytest.raises(SlotContractError) as caught:
            contract(f"{CRM}.unchecked", suite_scenario)
        assert caught.value.step == 2


def test_resolve_and_render_for_a_person(scenario):
    subject = customers(scenario)(scenario.a)
    items = resolve_slot_for(HIGHLIGHTS, actor=scenario.member, organization=scenario.a, **subject)
    names = [item.contribution.name for item in items]
    assert f"{CRM}.loyalty" in names and f"{CRM}.unchecked" in names
    html = render_slot_for(HIGHLIGHTS, actor=scenario.member, organization=scenario.a, **subject)
    assert f"/o/{scenario.a.pk}/apps/{CRM}/customers/{subject['customer_id']}/loyalty/" in html
    denied = resolve_slot_for(HIGHLIGHTS, actor=scenario.denied, organization=scenario.a, **subject)
    assert f"{CRM}.loyalty" not in [item.contribution.name for item in denied]


@pytest.fixture
def portal(registry):
    from skeleton.testing.external import external_scenario, grant_external_access

    found = external_scenario("slots-kit-portal")
    grant_external_access(found.b, found.external)
    for label in (ORDERS, CRM):
        open_app(label)
        for organization in (found.a, found.b):
            activate_app(label, organization.pk)
    declare_slot(Slot(PORTAL, ORDERS, "notice", ("customer_id",), "Avisos do portal", audience="external"))
    return found


def test_an_external_slot_runs_in_the_portal(portal):
    """A stand-in for an app that links customers to external people, organization by organization."""
    linked: dict[UUID, UUID] = {}

    def card(*, request, actor, customer_id):
        assert current_context().external
        if actor.pk != portal.external.pk or linked.get(customer_id) != current_context().organization_id:
            raise NotFound()
        return Notice("success", "Cartão ativo", href_name=f"{CRM}_portal:customer", href_args=("customer_id",))

    def subject(organization):
        customer = uuid4()
        linked[customer] = organization.pk
        return {"customer_id": customer}

    contribute(SlotContribution(PORTAL, f"{CRM}.card", CRM, "Cartão", context=card))
    steps = assert_slot_contract(
        f"{CRM}.card",
        scenario=portal,
        subject_factory=subject,
        allowed_actor=portal.external,
        denied_actor=portal.dual,
    )
    assert steps == tuple(SLOT_CONTRACT_STEPS)


def nothing(*, request, actor, customer_id):
    note(actor, customer_id)
    return None


def panel_route(organization, customer_id, name=f"{CRM}.later", slot=PANELS):
    from django.urls import reverse

    url = reverse("web:slot-panel", kwargs={"organization_id": organization.pk, "slot": slot, "name": name})
    return f"{url}?customer_id={customer_id}"


def test_a_deferred_panel_loads_after_the_page_through_a_guarded_route(scenario, subtests):
    """#1166: the page never runs the context of a deferred panel; its route checks everything again."""
    from django.test import Client
    from django.urls import reverse

    from skeleton.system.slots import uncontribute
    from skeleton.testing.service_api import FIXTURE_PASSWORD
    from tests.support import login, with_regions

    for name in [key for key in CORRECT if key != f"{CRM}.later"] + list(DEFECTIVE):
        uncontribute(name)  # Only the deferred panel on the customer screen.
    customer = scenario.create(scenario.a, title="Cliente adiado", code="C-later").pk
    page = reverse(f"{ORDERS}:customer", kwargs={"organization_id": scenario.a.pk, "customer_id": customer})
    member = login(scenario.member, password=FIXTURE_PASSWORD, csrf=False)
    fragment = {"X-Skeleton-Fragment": "1"}
    with subtests.test("the page draws the frame and the region, never the panel's data"):
        body = member.get(page).content.decode()
        assert "Depois" in body and "data-deferred-frame" in body and "Cliente adiado" not in body
        assert f'data-deferred-url="{panel_route(scenario.a, customer).replace("&", "&amp;")}"' in body
    with subtests.test("the region brings the data"):
        assert "Cliente adiado" in with_regions(member, page)
        response = member.get(panel_route(scenario.a, customer), headers=fragment)
        assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    route = panel_route(scenario.a, customer)
    refused = {
        "unknown contribution": panel_route(scenario.a, customer, name=f"{CRM}.absent"),
        "a contribution that is not deferred": panel_route(scenario.a, customer, name=f"{CRM}.summary"),
        "another slot": panel_route(scenario.a, customer, slot=HIGHLIGHTS),
        "a parameter outside the subject": route + "&next=%2F",
        "the subject twice": route + f"&customer_id={customer}",
        "no subject": route.split("?")[0],
        "a subject that is not a sysid": route.split("?")[0] + "?customer_id=x",
    }
    contribute(CORRECT[f"{CRM}.summary"])
    for name, url in refused.items():
        with subtests.test(name):
            assert member.get(url, headers=fragment).status_code == 404
    with subtests.test("default deny answers like an unknown name"):
        denied = login(scenario.denied, password=FIXTURE_PASSWORD, csrf=False)
        assert denied.get(route, headers=fragment).status_code == 404
    with subtests.test("anonymous goes to the login"):
        response = Client().get(route, headers=fragment)
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]
    with subtests.test("a subject of A in organization B shows nothing of A"):
        response = member.get(panel_route(scenario.b, customer), headers=fragment)
        assert response.status_code in (200, 404) and "Cliente adiado" not in response.content.decode()
    with subtests.test("the contributing app disabled"):
        from skeleton.testing.slots import _app_disabled

        with _app_disabled(scenario, CRM):
            assert member.get(route, headers=fragment).status_code == 404
    with subtests.test("nothing to show now: an empty answer, and the frame goes away in the page"):
        from dataclasses import replace

        from skeleton.system import slots

        slots._contributions[f"{CRM}.later"] = replace(CORRECT[f"{CRM}.later"], context=nothing)
        response = member.get(route, headers=fragment)
        assert response.status_code == 200 and not response.content.decode().strip()


def test_a_form_of_a_panel_posts_with_the_token_of_the_page(scenario, leaky_template, subtests):
    """#1498: the core hands the CSRF token to the panel, in the page and in the deferred route."""
    import re
    from dataclasses import replace

    from django.urls import reverse

    from skeleton.system import slots
    from skeleton.testing.service_api import FIXTURE_PASSWORD
    from tests.support import login

    customer = scenario.create(scenario.a, title="Cliente do painel", code="C-form").pk
    route = {"organization_id": scenario.a.pk, "customer_id": customer}
    for name in ("summary", "later"):
        slots._contributions[f"{CRM}.{name}"] = replace(CORRECT[f"{CRM}.{name}"], template=FORM_TEMPLATE)
    member = login(scenario.member, password=FIXTURE_PASSWORD, csrf=True)
    target = reverse(f"{CRM}:loyalty", kwargs=route)
    addresses = {
        "in the page": (reverse(f"{ORDERS}:customer", kwargs=route), {}),
        "deferred": (panel_route(scenario.a, customer), {"X-Skeleton-Fragment": "1"}),
    }
    for name, (address, headers) in addresses.items():
        with subtests.test(name):
            body = member.get(address, headers=headers).content.decode()
            form = body[body.index('id="ask"') :]
            token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form[: form.index("</form>")])
            assert token, "the panel's form has no token"
            assert member.post(target, {"csrfmiddlewaretoken": token[1]}).status_code == 200
    assert member.post(target).status_code == 403


def test_a_panel_without_a_form_creates_no_token(scenario):
    """#1498: the token is lazy, so a page without a form keeps its cookie and ``Vary``."""
    from django.test import RequestFactory

    from skeleton.testing.service_api import acting_as
    from skeleton.web.slots import render_slot_html

    customer = scenario.create(scenario.a, title="Cliente sem formulário", code="C-plain").pk
    request = RequestFactory().get("/")
    request.user = scenario.member
    with acting_as(scenario.member, scenario.a):
        assert "Cliente sem formulário" in render_slot_html(request, PANELS, customer_id=customer)
    assert "CSRF_COOKIE" not in request.META
