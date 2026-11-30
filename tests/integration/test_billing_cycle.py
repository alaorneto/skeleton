"""The monthly cycle (#1036): changes charged on the next invoice and the billing day set by the platform.

Runs on PostgreSQL with the runtime role, with billing on. The clock is ``now=`` of each call, as
the engine tests do. The packages are the epic's example (#1031): the base package *Essencial*
(99,00/month), the add-on *Relatorios* (30,00/month) and the base package *Profissional*
(199,00/month, with the notes app). The organization signs up on 20/11 and its billing day is 20.
"""

from datetime import UTC, datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system import product_packages
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import _platform_actor, make_package
from skeleton.testing.service_api import build_service_scenario

pytestmark = pytest.mark.needs_example_app
NOTES = "example_notes"
NOV20 = datetime(2026, 11, 20, tzinfo=UTC)
DEC5 = datetime(2026, 12, 5, tzinfo=UTC)
DEC17 = datetime(2026, 12, 17, tzinfo=UTC)
DEC20 = datetime(2026, 12, 20, tzinfo=UTC)
DEC25 = datetime(2026, 12, 25, tzinfo=UTC)
JAN5 = datetime(2027, 1, 5, tzinfo=UTC)
JAN10 = datetime(2027, 1, 10, tzinfo=UTC)
JAN15 = datetime(2027, 1, 15, tzinfo=UTC)
JAN20 = datetime(2027, 1, 20, tzinfo=UTC)
FEB5 = datetime(2027, 2, 5, tzinfo=UTC)
MAR5 = datetime(2027, 3, 5, tzinfo=UTC)


@pytest.fixture
def cycle(skeleton_db, settings):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    # Organizations A and B exist before billing is on: they start without a subscription.
    scenario = build_service_scenario(Note, slug="billing-cycle")
    settings.SKELETON_BILLING_ENABLED = True
    packages = {
        "essencial": make_package("essencial", price=9900, members=5, storage_mb=1024),
        "profissional": make_package("profissional", price=19900, apps=[NOTES]),
        "relatorios": make_package("relatorios", kind="addon", price=3000, members=2, storage_mb=512),
    }
    return scenario, packages


def in_org(organization):
    return system_context(reason="test:billing-cycle", organization_id=organization.pk)


def organization(org):
    from skeleton.tenancy.models import Organization

    return Organization.all_objects.get(pk=org.pk)


def lines(invoice):
    return sorted((line.kind, line.description, line.amount) for line in invoice.lines.all())


def notes_available():
    from skeleton.system.applications import application_state

    engine.forget()
    return application_state(NOTES)["available"]


def started(scenario, packages, *, base="essencial", addon=False):
    """Signed up on 20/11 with ``base`` (and the add-on on 05/12, still free); first invoice paid on 20/12."""
    org = organization(scenario.a)
    with in_org(scenario.a):
        product_packages.change_base(org, packages[base], now=NOV20)
        if addon:
            product_packages.add_addon(org, packages["relatorios"], now=DEC5)
        engine.settle_invoice(engine.renew_due(now=DEC20), now=DEC20)
    return org


def test_the_epic_example_first_invoice_charges_the_month_in_advance(cycle):
    from skeleton.billing import notices
    from skeleton.notifications.models import Notification

    scenario, packages = cycle
    org = organization(scenario.a)
    with in_org(scenario.a):
        product_packages.change_base(org, packages["essencial"], now=NOV20)
        subscription = engine.current_subscription()
        assert (subscription.status, subscription.trial_end, subscription.billing_anchor_day) == ("trialing", DEC20, 20)
        product_packages.add_addon(org, packages["relatorios"], now=DEC5)  # Still free: no cost until 20/12.
        assert not subscription.invoices.exists()
        notices.trial_ending(now=DEC17, days=3)
        [notice] = Notification.objects.filter(type_code="billing.trial_ending")
        assert notice.payload["first_invoice_at"] == DEC20.isoformat()  # The date of the first invoice.
        body = str(notices.TYPES["billing.trial_ending"][3])
        assert "{first_invoice_at}" in body
        invoice = engine.renew_due(now=DEC20)
        assert (invoice.period_start, invoice.period_end, invoice.total) == (DEC20, JAN20, 12900)
        assert lines(invoice) == [("subscription", "Essencial", 9900), ("subscription", "Relatorios", 3000)]
        assert engine.renew_due(now=DEC20) is None  # Once per period.
    with in_org(scenario.b):
        assert engine.current_subscription() is None  # A/B.


def test_an_addon_contracted_after_the_free_month_is_prorated_on_the_next_invoice(cycle):
    scenario, packages = cycle
    org = started(scenario, packages)
    with in_org(scenario.a):
        product_packages.add_addon(org, packages["relatorios"], now=JAN5)
        assert not engine.current_subscription().invoices.filter(status="open").exists()
        invoice = engine.renew_due(now=JAN20)
        # 30,00 in advance for 20/01-20/02, and 15 of 31 days of 30,00 for 05/01-20/01.
        assert lines(invoice) == [
            ("proration", "Relatorios — proporcional de 05/01/2027 a 20/01/2027", 1452),
            ("subscription", "Essencial", 9900),
            ("subscription", "Relatorios", 3000),
        ]
        assert invoice.total == 14352


def test_an_upgrade_is_at_once_and_the_next_invoice_credits_the_old_package(cycle):
    scenario, packages = cycle
    org = started(scenario, packages)
    with in_org(scenario.a):
        assert not notes_available()
        product_packages.change_base(org, packages["profissional"], now=JAN10)
        assert notes_available()  # At once.
        assert not engine.current_subscription().invoices.filter(status="open").exists()
        invoice = engine.renew_due(now=JAN20)
        # 10 of 31 days: 199,00 -> 64,19 due, 99,00 -> 31,94 back.
        assert lines(invoice) == [
            ("adjustment", "Essencial — crédito de 10/01/2027 a 20/01/2027", -3194),
            ("proration", "Profissional — proporcional de 10/01/2027 a 20/01/2027", 6419),
            ("subscription", "Profissional", 19900),
        ]
        assert invoice.subtotal == invoice.total == 23125


def test_a_downgrade_waits_for_the_period_end_and_the_apps_leave_with_the_item(cycle):
    from skeleton.system.models import OrganizationBundle

    scenario, packages = cycle
    org = started(scenario, packages, base="profissional")
    with in_org(scenario.a):
        product_packages.change_base(org, packages["essencial"], now=JAN10)
        row = OrganizationBundle.objects.get(bundled_organization_id=scenario.a.pk)
        subscription = engine.current_subscription()
        assert (row.bundle_id, row.scheduled_bundle_id, row.scheduled_for) == (
            packages["profissional"].pk,
            packages["essencial"].pk,
            JAN20,
        )
        assert subscription.scheduled_price.product.bundle_id == packages["essencial"].pk
        assert notes_available()  # Until 20/01.
        # The cycle renews first: the new package is charged, nothing of the old one.
        invoice = engine.renew_due(now=JAN20)
        assert lines(invoice) == [("subscription", "Essencial", 9900)]
    assert product_packages.apply_due(now=JAN15) == 0
    assert product_packages.apply_due(now=JAN20) == 1  # Then the packages job: the same instant.
    with in_org(scenario.a):
        assert product_packages.bundle_of(scenario.a.pk).pk == packages["essencial"].pk
        assert not notes_available()
        items = engine.current_subscription().items.select_related("price__product").order_by("starts_at")
        assert [(item.price.product.code, item.status, item.ends_at) for item in items] == [
            ("profissional", "ended", JAN20),
            ("essencial", "active", None),
        ]


def test_an_addon_removed_leaves_at_the_period_end_and_is_not_charged_again(cycle):
    scenario, packages = cycle
    org = started(scenario, packages, addon=True)
    with in_org(scenario.a):
        product_packages.remove_addon(org, packages["relatorios"], now=JAN10)
        [item] = [
            item
            for item in engine.live_items(engine.current_subscription(), now=JAN10)
            if item.price.product.code == "relatorios"
        ]
        assert item.ends_at == JAN20
        assert product_packages.organization_packages(scenario.a.pk, at=JAN15).addons == (packages["relatorios"],)
    # The packages job first this time: the add-on and its item leave together.
    assert product_packages.apply_due(now=JAN20) == 1
    with in_org(scenario.a):
        item.refresh_from_db()
        assert (item.status, item.ends_at) == ("ended", JAN20)
        assert product_packages.organization_packages(scenario.a.pk).addons == ()
        invoice = engine.renew_due(now=JAN20)
        assert lines(invoice) == [("subscription", "Essencial", 9900)]


def test_during_the_free_month_every_change_is_at_once_and_free(cycle):
    scenario, packages = cycle
    org = organization(scenario.a)
    with in_org(scenario.a):
        product_packages.change_base(org, packages["profissional"], now=NOV20)
        product_packages.add_addon(org, packages["relatorios"], now=DEC5)
        product_packages.remove_addon(org, packages["relatorios"], now=DEC5)  # At once while free.
        product_packages.change_base(org, packages["essencial"], now=DEC5)  # A downgrade at once while free.
        assert product_packages.organization_packages(scenario.a.pk).addons == ()
        assert product_packages.bundle_of(scenario.a.pk).pk == packages["essencial"].pk
        invoice = engine.renew_due(now=DEC20)
        assert lines(invoice) == [("subscription", "Essencial", 9900)]  # Nothing for the free month.


def test_the_platform_changes_the_billing_day_and_the_transition_is_proportional(cycle):
    from skeleton.billing.platform import set_billing_day

    scenario, packages = cycle
    started(scenario, packages)
    actor = _platform_actor()
    with in_org(scenario.a):
        revision = engine.current_subscription().revision
    with pytest.raises(PermissionDenied):
        set_billing_day(scenario.admin_a, scenario.a.pk, day=5, reason="Pedido do cliente", expected_revision=revision)
    with pytest.raises(ValidationError) as no_reason:
        set_billing_day(actor, scenario.a.pk, day=5, reason="", expected_revision=revision)
    assert "reason" in no_reason.value.error_dict
    with pytest.raises(ValidationError) as bad_day:
        set_billing_day(actor, scenario.a.pk, day=32, reason="Pedido do cliente", expected_revision=revision)
    assert "day" in bad_day.value.error_dict
    with pytest.raises(ConcurrentUpdate):
        set_billing_day(actor, scenario.a.pk, day=5, reason="Pedido do cliente", expected_revision=revision - 1)
    changed = set_billing_day(actor, scenario.a.pk, day=5, reason="Pedido do cliente", expected_revision=revision)
    assert (changed.billing_anchor_day, changed.billing_anchor_reason) == (5, "Pedido do cliente")
    assert changed.current_period_end == JAN20  # The current period does not move.
    with pytest.raises(ValidationError) as none:
        set_billing_day(actor, scenario.b.pk, day=5, reason="Pedido do cliente", expected_revision=0)
    assert [item.code for item in none.value.error_dict["day"]] == ["no_subscription"]
    with in_org(scenario.a):
        transition = engine.renew_due(now=JAN20)
        # 20/01-05/02 is 16 of the 31 days of a full month from 20/01.
        assert (transition.period_start, transition.period_end) == (JAN20, FEB5)
        assert lines(transition) == [("subscription", "Essencial (de 20/01/2027 a 05/02/2027)", 5110)]
        engine.settle_invoice(transition, now=JAN20)
        regular = engine.renew_due(now=FEB5)
        assert (regular.period_start, regular.period_end) == (FEB5, MAR5)
        assert lines(regular) == [("subscription", "Essencial", 9900)]  # The transition was fully charged.
