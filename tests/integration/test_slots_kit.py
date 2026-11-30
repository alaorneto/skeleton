"""The slot contribution contract kit (#1054) against correct and defective contributions.

``slots_orders`` owns a customer screen with one slot of each kind (and a portal slot);
``slots_crm`` contributes to them, reading the subject (a note of ``examples.notes`` standing in
for a customer) through ``NoteService``. Correct contributions pass every step; each typical
defect fails at its own step. PostgreSQL with the runtime role.
"""

from uuid import UUID, uuid4

import pytest

from skeleton.service_api import NotFound
from skeleton.system.slots import Highlight, Notice, Slot, SlotContribution, contribute, declare_slot
from skeleton.tenancy.context import current_context
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import build_service_scenario
from skeleton.testing.slots import (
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
RECENT_TEMPLATE = "example_notes/widgets/recent.html"
LEAKY_TEMPLATE = "slots_kit/leaky.html"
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
        ("django.template.loaders.locmem.Loader", {LEAKY_TEMPLATE: source}),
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
    for name in CORRECT:
        with subtests.test(name):
            assert contract(name, scenario) == tuple(SLOT_CONTRACT_STEPS)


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
