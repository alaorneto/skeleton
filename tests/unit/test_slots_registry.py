"""Registration of interface slots and contributions (#1051): names, owners, duplicates, fields.

Without a database: the registry, the kind compatibility and the subject a screen passes.
"""

from uuid import uuid4

import pytest
from django.core.exceptions import ImproperlyConfigured

from skeleton.system import slots
from skeleton.system.slots import (
    Highlight,
    Notice,
    Slot,
    SlotContribution,
    contribute,
    contributions,
    declare_slot,
    declared_slots,
    get_contribution,
    get_slot,
    kind_mismatch,
    slot_contributions,
    subject_values,
    uncontribute,
    unregister_slot,
    visible_contributions,
)

SLOT = "orders.customer_highlights"
_INITIAL_SLOTS = dict(slots._slots)


def context(*, request, actor, **subject):
    return Highlight(label="Cliente desde", value="2019")


def slot(name=SLOT, owner="orders", **values):
    values = {"kind": "highlight", "subject": ("customer_id",), "label": "Destaques do cliente", **values}
    return Slot(name=name, owner_app=owner, **values)


def contribution(name="crm.loyalty", owner="crm", **values):
    values = {"slot": SLOT, "label": "Fidelidade", "context": context, **values}
    return SlotContribution(name=name, owner_app=owner, **values)


@pytest.fixture(autouse=True)
def registry(monkeypatch):
    monkeypatch.setattr(slots, "_slots", {})
    monkeypatch.setattr(slots, "_contributions", {})
    monkeypatch.setattr(slots, "_warned", set())


def test_declare_contribute_get_and_list():
    declared = declare_slot(slot())
    declare_slot(slot("orders.order_actions", kind="action", subject=("order_id",)))
    first = contribute(contribution())
    contribute(contribution("crm.anniversary", order=10))
    contribute(contribution("crm.elsewhere", slot="billing.invoice_notices"))
    assert get_slot(SLOT) is declared and get_slot("orders.missing") is None
    assert get_contribution("crm.loyalty") is first and get_contribution("crm.missing") is None
    assert [item.name for item in declared_slots()] == ["orders.customer_highlights", "orders.order_actions"]
    assert [item.name for item in contributions()] == ["crm.anniversary", "crm.elsewhere", "crm.loyalty"]
    # By order, then name; only the slot's own contributions, unfiltered.
    assert [item.name for item in slot_contributions(SLOT)] == ["crm.anniversary", "crm.loyalty"]
    assert slot_contributions("billing.missing") == ()


def test_the_same_declaration_again_is_accepted_and_tests_can_remove_it():
    declared = declare_slot(slot())
    registered = contribute(contribution())
    assert declare_slot(slot()) is declared  # A second ready() changes nothing.
    assert contribute(contribution()) is registered
    unregister_slot(SLOT)
    uncontribute("crm.loyalty")
    assert declared_slots() == () and contributions() == ()
    unregister_slot(SLOT)  # Removing what is gone is harmless.
    uncontribute("crm.loyalty")


def test_a_contribution_to_a_slot_nobody_declares_is_kept_inert():
    registered = contribute(contribution(slot="shipping.package_panels"))
    assert get_slot("shipping.package_panels") is None
    assert slot_contributions("shipping.package_panels") == (registered,)


def test_invalid_names_owners_and_conflicts_of_slots_are_refused(subtests):
    declare_slot(slot())
    cases = {
        "conflicting redeclaration": slot(limit=3),
        "prefix of another app": slot("crm.customer_highlights"),
        "no slug": slot("orders"),
        "slug with dash": slot("orders.customer-highlights"),
        "slug with uppercase": slot("orders.Customer"),
        "slug too long": slot("orders." + "x" * 41),
        "empty name": slot(""),
        "owner with uppercase": slot("Orders.box", "Orders"),
    }
    for name, item in cases.items():
        with subtests.test(name), pytest.raises(ImproperlyConfigured):
            declare_slot(item)
    assert [item.name for item in declared_slots()] == [SLOT]


def test_invalid_contributions_are_refused(subtests):
    contribute(contribution())
    cases = {
        "conflicting redeclaration": contribution(order=5),
        "prefix of another app": contribution("orders.loyalty"),
        "invalid name": contribution("crm.Loyalty"),
        "empty name": contribution(""),
        "slot is not a slot name": contribution("crm.a", slot="orders"),
        "slot is not text": contribution("crm.b", slot=None),
        "method": contribution("crm.c", method="delete"),
        "order is not an integer": contribution("crm.d", order="1"),
        "order is a boolean": contribution("crm.e", order=True),
        "context not callable": contribution("crm.f", context={"a": 1}),
        "visible not callable": contribution("crm.g", visible=True),
        "template is not html": contribution("crm.h", template="crm/panel.txt"),
        "icon not text": contribution("crm.i", icon=123),
        "icon_svg not text": contribution("crm.j", icon_svg=123),
        "icon and icon_svg together": contribution("crm.k", icon="calendar", icon_svg="icons/x.svg"),
    }
    for name, item in cases.items():
        with subtests.test(name), pytest.raises(ImproperlyConfigured):
            contribute(item)
    assert [item.name for item in contributions()] == ["crm.loyalty"]


def test_the_kind_of_the_slot_decides_what_a_contribution_may_carry(subtests):
    def of(kind):
        return slot(f"orders.{kind}_slot", kind=kind)

    fitting = {
        "highlight": contribution(),
        "notice": contribution(),
        "panel": contribution(template="crm/panel.html"),
        "action": contribution(url_name="crm:enroll", method="post", context=None),
        "tab": contribution(url_name="crm:history", context=None),
    }
    for kind, item in fitting.items():
        with subtests.test(f"fits {kind}"):
            assert kind_mismatch(of(kind), item) is None
    wrong = {
        "template outside a panel": ("highlight", contribution(template="crm/panel.html")),
        "panel without template": ("panel", contribution()),
        "url_name outside action or tab": ("notice", contribution(url_name="crm:enroll")),
        "action without url_name": ("action", contribution()),
        "tab without url_name": ("tab", contribution()),
        "post outside an action": ("tab", contribution(url_name="crm:history", method="post")),
        "highlight without context": ("highlight", contribution(context=None)),
        "notice without context": ("notice", contribution(context=None)),
    }
    for name, (kind, item) in wrong.items():
        with subtests.test(name):
            assert kind_mismatch(of(kind), item)


def test_the_subject_must_be_exactly_the_slot_parameters_as_uuids(subtests):
    declared = declare_slot(slot(subject=("customer_id", "order_id")))
    customer, order = uuid4(), uuid4()
    assert subject_values(declared, {"order_id": order, "customer_id": customer}) == {
        "customer_id": customer,
        "order_id": order,
    }
    cases = {
        "missing name": {"customer_id": customer},
        "extra name": {"customer_id": customer, "order_id": order, "email": uuid4()},
        "text instead of a UUID": {"customer_id": str(customer), "order_id": order},
        "a model or anything else": {"customer_id": object(), "order_id": order},
    }
    for name, subject in cases.items():
        with subtests.test(name), pytest.raises(ValueError):
            subject_values(declared, subject)
    # The screen's mistake shows before any context or query is needed.
    with pytest.raises(ValueError):
        visible_contributions(SLOT, user=object(), subject={"customer_id": customer})


def test_an_undeclared_slot_resolves_to_nothing_without_a_context():
    contribute(contribution())
    assert visible_contributions(SLOT, user=object(), subject={"customer_id": uuid4()}) == ()


def test_highlight_and_notice_accept_only_known_tones_and_subject_names(subtests):
    assert Highlight(label="Pontos", value=120, tone="success").tone == "success"
    assert Notice(tone="warning", title="Cadastro incompleto").text == ""
    cases = {
        "unknown highlight tone": lambda: Highlight(label="x", value=1, tone="red"),
        "unknown notice tone": lambda: Notice(tone="critical", title="x"),
        "href_args not a tuple": lambda: Highlight(label="x", value=1, href_args=["customer_id"]),
        "href_args with a non-text name": lambda: Notice(tone="info", title="x", href_args=(1,)),
    }
    for name, build in cases.items():
        with subtests.test(name), pytest.raises(ValueError):
            build()


def test_the_declaration_surface_is_public_and_the_resolution_is_not():
    from skeleton.system.import_boundary import classify_import

    def classify(name):
        found = classify_import(
            "skeleton.system.slots",
            f"skeleton.system.slots.{name}",
            own_packages=("applications.crm",),
            providers=[],
            dependencies=[],
        )
        return found[0] if found else None

    for name in ("Slot", "SlotContribution", "Highlight", "Notice", "SlotItem", "declare_slot", "contribute"):
        assert classify(name) is None, name
    # W019: only the core decides who sees a contribution.
    assert classify("visible_contributions") == "core_import"
    assert classify("unregister_slot") == "core_import"


def test_icon_fields_and_core_shell_slots():
    from skeleton.system.shell_slots import HEADER_SLOT, SHELL_SLOTS_CORE_MINIMUM, USER_MENU_SLOT

    assert contribute(contribution("crm.with_icon", icon="calendar")).icon == "calendar"
    assert contribute(contribution("crm.with_svg", icon_svg="icons/shortcut.svg")).icon_svg == "icons/shortcut.svg"
    assert _INITIAL_SLOTS["skeleton.header"] == HEADER_SLOT
    assert _INITIAL_SLOTS["skeleton.user_menu"] == USER_MENU_SLOT
    assert HEADER_SLOT.owner_app == "skeleton" and HEADER_SLOT.kind == "action" and HEADER_SLOT.limit == 3
    assert HEADER_SLOT.subject == ("organization_id",) and HEADER_SLOT.audience == "member"
    assert USER_MENU_SLOT.owner_app == "skeleton" and USER_MENU_SLOT.kind == "action" and USER_MENU_SLOT.limit == 5
    assert USER_MENU_SLOT.subject == ("organization_id",) and USER_MENU_SLOT.audience == "member"
    assert SHELL_SLOTS_CORE_MINIMUM == "0.25.0"
