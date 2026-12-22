"""The organization's consumption page, service and API (#1087), on PostgreSQL with the runtime role.

*Essencial* (99,00/month, 5 members, 1.024 MB, member 15,00, MB 0,0005: a GB 0,51) and the add-on
*Relatorios* (30,00/month, +2 members, +512 MB). The clock is 01/03; the period ends on 01/04.
"""

import re
from datetime import UTC, datetime

import pytest
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.service_api import errors
from skeleton.service_api.billing import BillingService
from skeleton.system import product_packages
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package
from skeleton.testing.service_api import assert_rejects_other_actor, build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
MB = 1_048_576


@pytest.fixture
def billing(skeleton_db, settings, monkeypatch):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    scenario = build_service_scenario(Note, slug="consumption-page")
    settings.SKELETON_BILLING_ENABLED = True
    monkeypatch.setattr(engine, "clock", lambda: MAR1)
    make_package(
        "essencial",
        price=9900,
        members=5,
        storage_mb=1024,
        extra_member=1500,
        extra_mb_micros=50_000,
        signup_visible=True,
    )
    make_package("fixos", price=12000, members=5, storage_mb=1024, signup_visible=True)
    make_package("relatorios", kind="addon", price=3000, members=2, storage_mb=512, signup_visible=True)
    return scenario


def in_org(org):
    return system_context(reason="test:consumption-page", organization_id=org.pk)


def subscribe(scenario, code="essencial", addon=None):
    from skeleton.system.models import AppBundle
    from skeleton.tenancy.models import Organization

    with in_org(scenario.a):
        organization = Organization.all_objects.get(pk=scenario.a.pk)
        product_packages.change_base(organization, AppBundle.objects.get(code=code), now=MAR1)
        for invoice in engine.current_subscription().invoices.filter(status="open"):
            engine.settle_invoice(invoice, now=MAR1)
        if addon:
            product_packages.add_addon(organization, AppBundle.objects.get(code=addon), now=MAR1)


def page_url(org):
    return reverse("billing-consumption", kwargs={"organization_id": org.pk})


def action_url(org, action):
    return reverse("consumption-action", kwargs={"organization_id": org.pk, "action": action})


def text(response):
    return re.sub(r"\s+", " ", response.content.decode())


def test_the_service_reads_the_packages_the_allowance_and_the_use(billing):
    scenario = billing
    subscribe(scenario, addon="relatorios")
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        service.set_contracted_allowance(actor=admin, metric="members", quantity=3, expected_quantity=0)
        service.set_contracted_allowance(actor=admin, metric="storage", quantity=2, expected_quantity=0)
        data = service.consumption(actor=admin)
        assert data.billing and data.currency == "BRL" and data.can_contract
        assert data.packages.base.code == "essencial" and [addon.code for addon in data.packages.addons] == [
            "relatorios"
        ]
        # 99,00 + 30,00 + 3 × 15,00 + 2 × 0,51
        assert data.monthly_total == 9900 + 3000 + 4500 + 102
        members = data.members
        assert (members.included_base, members.included_addons, members.contracted, members.included_total) == (
            5,
            2,
            3,
            10,
        )
        assert (members.contracted_quantity, members.contract_unit_amount, members.unit_amount) == (3, 1500, 1500)
        storage = data.storage
        assert (storage.included_base, storage.included_addons, storage.contracted) == (1024 * MB, 512 * MB, 2048 * MB)
        assert storage.included_total == 3584 * MB and storage.contract_unit_amount == 51
        assert data.period_end == datetime(2026, 4, 1, tzinfo=UTC)
        # Less: scheduled; the expected quantity is now the scheduled one.
        result = service.set_contracted_allowance(actor=admin, metric="members", quantity=1, expected_quantity=3)
        assert (result.members.contracted_quantity, result.members.scheduled_quantity) == (3, 1)
        with pytest.raises(errors.Conflict) as stale:
            service.set_contracted_allowance(actor=admin, metric="members", quantity=5, expected_quantity=3)
        assert stale.value.code == "stale_revision"
        capped = service.set_overage_cap(actor=admin, members=2, storage_mb=100, expected_revision=data.revision)
        assert (capped.members.cap, capped.storage.cap) == (2, 100 * MB)
        with pytest.raises(errors.Conflict):
            service.set_overage_cap(actor=admin, members=3, storage_mb=None, expected_revision=data.revision)
    with scenario.acting(scenario.member) as member:
        for call in (
            lambda: service.consumption(actor=member),
            lambda: service.set_contracted_allowance(actor=member, metric="members", quantity=1, expected_quantity=1),
            lambda: service.set_overage_cap(actor=member, members=1, storage_mb=None, expected_revision=0),
        ):
            with pytest.raises(errors.NotFound):
                call()
    assert_rejects_other_actor(
        scenario.caller(lambda actor: service.consumption(actor=scenario.admin_a), user=scenario.member)
    )
    with scenario.acting(scenario.admin_b, scenario.b) as admin_b:  # A/B: B sees its own, nothing of A.
        other = service.consumption(actor=admin_b)
        assert other.packages.base is None and other.members.contracted_quantity == 0 and other.revision is None


def test_a_base_without_extra_price_cannot_contract(billing):
    scenario = billing
    subscribe(scenario, code="fixos")
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        assert not service.consumption(actor=admin).can_contract
        with pytest.raises(errors.InvalidInput):
            service.set_contracted_allowance(actor=admin, metric="members", quantity=2, expected_quantity=0)


def adjust(scenario, **values):
    """What the form of the page sends: the quantities asked for and the ones the person saw."""
    with in_org(scenario.a):
        revision = engine.current_subscription().revision
    return {
        "members": 0,
        "storage": 0,
        "members_cap": "",
        "storage_cap": "",
        "seen_members": 0,
        "seen_storage": 0,
        "revision": revision,
        **values,
    }


def test_the_page_shows_the_consumption_and_changes_it_after_confirming(billing):
    from django.test import Client

    scenario = billing
    subscribe(scenario, addon="relatorios")
    admin = support.login(scenario.admin_a, password=scenario.password)
    page = text(admin.get(page_url(scenario.a)))
    assert "Essencial" in page and "Relatorios" in page and "De onde vem a franquia" in page
    assert re.search(r"\d+ de 7, cabem mais \d+", page) and "de 1,5 GB, sobram 1,5 GB" in page
    assert "R$ 129,00" in page and "R$ 15,00 cada, por mês." in page and "R$ 0,51 por GB, por mês." in page
    # The settings area lists it in "Plano e consumo".
    hub = text(admin.get(reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk})))
    assert "Plano e consumo" in hub and page_url(scenario.a) in hub
    # The form shows the confirmation first (GET), then the POST changes everything together.
    url = action_url(scenario.a, "adjust")
    wanted = adjust(scenario, members=3, storage=2, members_cap=2)
    confirm = admin.get(url, wanted)
    body = text(confirm)
    assert confirm.status_code == 200 and "Usuários além da franquia: de 0 para 3. Vale agora" in body
    assert "Espaço além da franquia: de 0 GB para 2 GB." in body and "no máximo 2 usuários" in body
    assert "Novo total fixo por mês: R$ 175,02." in body  # 129,00 + 3 × 15,00 + 2 × 0,51.
    with in_org(scenario.a):
        assert engine.contracted(engine.current_subscription(), at=MAR1)["members"] == 0  # Nothing yet.
    csrf = {"csrfmiddlewaretoken": admin.cookies["csrftoken"].value}
    done = admin.post(url, {**wanted, **csrf}, follow=True)
    assert "Usuários e espaço ajustados." in text(done)
    with in_org(scenario.a):
        subscription = engine.current_subscription()
        assert engine.contracted(subscription, at=MAR1)["members"] == 3
        assert (subscription.members_overage_cap, subscription.storage_overage_cap_bytes) == (2, None)
    # Stale quantities show the form again with the values of now (409), and save nothing of the rest.
    stale = admin.post(url, {**adjust(scenario, members=5, storage=2, members_cap=9), **csrf})
    assert stale.status_code == 409 and "mudou em outra aba" in text(stale)
    with in_org(scenario.a):
        subscription = engine.current_subscription()
        assert engine.contracted(subscription, at=MAR1)["members"] == 3 and subscription.members_overage_cap == 2
    # The same values change nothing; an invalid one comes back on its field.
    same = adjust(scenario, members=3, storage=2, seen_members=3, seen_storage=2, members_cap=2)
    assert "Nada mudou" in text(admin.get(url, same, follow=True))
    assert admin.get(url, {**same, "members": "muitos"}).status_code == 400
    # Less: scheduled for the end of the period.
    less = admin.post(url, {**same, "members": 1, **csrf}, follow=True)
    assert "A redução vale em" in text(less) and "depois, 1." in text(less)
    # The addresses of the forms before 0.42 lead to the page; an unknown one does not exist.
    assert admin.get(action_url(scenario.a, "allowance"))["Location"] == page_url(scenario.a)
    assert admin.get(action_url(scenario.a, "other")).status_code == 404
    # Without CSRF, refused; who has no capability never reaches it.
    strict = Client(enforce_csrf_checks=True)
    scenario.admin_a.refresh_from_db()  # The logins above moved its revision.
    strict.force_login(scenario.admin_a)
    assert strict.post(url, same).status_code == 403
    member = support.login(scenario.member, password=scenario.password)
    assert member.get(url, same).status_code in (403, 404)


def test_the_add_on_and_package_pages_return_to_the_consumption_page(billing):
    scenario = billing
    subscribe(scenario)
    admin = support.login(scenario.admin_a, password=scenario.password)
    csrf = admin.cookies["csrftoken"].value
    here = page_url(scenario.a)
    added = admin.post(
        reverse("billing-action", kwargs={"organization_id": scenario.a.pk, "action": "add-addon"}),
        {"code": "relatorios", "accept_terms": "on", "next": here, "csrfmiddlewaretoken": csrf},
    )
    assert added.status_code == 302 and added["Location"] == here
    # Any other address goes back to the overview: never an address from the request.
    removed = admin.post(
        reverse("billing-action", kwargs={"organization_id": scenario.a.pk, "action": "remove-addon"}),
        {"code": "relatorios", "next": "https://example.invalid/", "csrfmiddlewaretoken": csrf},
    )
    assert removed["Location"] == reverse("billing-overview", kwargs={"organization_id": scenario.a.pk})


def test_who_may_see_it_and_isolation(billing):
    scenario = billing
    subscribe(scenario)
    member = support.login(scenario.member, password=scenario.password)
    assert member.get(page_url(scenario.a)).status_code in (403, 404)  # As on the other billing pages.
    admin_b = support.login(scenario.admin_b, password=scenario.password)
    assert admin_b.get(page_url(scenario.a)).status_code in (403, 404)  # Not a member of A.
    page_b = text(admin_b.get(page_url(scenario.b)))
    assert "Essencial" not in page_b  # B has no package: nothing of A.


def test_without_billing_the_page_only_reads(billing, settings):
    scenario = billing
    with in_org(scenario.a):
        from skeleton.system.models import AppBundle
        from skeleton.tenancy.models import Organization

        settings.SKELETON_BILLING_ENABLED = False
        product_packages.change_base(
            Organization.all_objects.get(pk=scenario.a.pk), AppBundle.objects.get(code="essencial"), now=MAR1
        )
    admin = support.login(scenario.admin_a, password=scenario.password)
    page = text(admin.get(page_url(scenario.a)))
    assert "fale com quem administra a plataforma" in page
    assert "A cobrança está desligada nesta instalação" in page
    assert "Por mês" not in page and "Revisar e confirmar" not in page and "R$" not in page
    with scenario.acting(scenario.admin_a) as admin_actor:
        data = BillingService().consumption(actor=admin_actor)
        assert not data.billing and data.monthly_total is None and data.members.included_total == 5
        with pytest.raises(errors.InvalidInput):
            BillingService().set_contracted_allowance(
                actor=admin_actor, metric="members", quantity=1, expected_quantity=0
            )


def test_the_api_and_its_schema(billing):
    from skeleton.testing.openapi import contract_schema

    scenario = billing
    subscribe(scenario)
    admin = support.login(scenario.admin_a, password=scenario.password)
    csrf = admin.cookies["csrftoken"].value
    url = reverse("api-billing-consumption", kwargs={"organization_id": scenario.a.pk})
    data = admin.get(url).json()
    assert data["members"]["included_total"] == 5 and data["can_contract"] is True

    def post(name, body):
        target = reverse("api-billing-action", kwargs={"organization_id": scenario.a.pk, "action": name})
        return admin.post(target, body, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)

    done = post("set-allowance", {"metric": "storage", "quantity": 2, "expected_quantity": 0})
    assert done.status_code == 200 and done.json()["consumption"]["storage"]["contracted_quantity"] == 2
    assert post("set-allowance", {"metric": "storage", "quantity": 3, "expected_quantity": 0}).status_code == 409
    assert post("set-allowance", {"metric": "storage"}).status_code == 400
    capped = post("set-overage-cap", {"members": 4, "storage_mb": None, "expected_revision": data["revision"]})
    assert capped.status_code == 200 and capped.json()["consumption"]["members"]["cap"] == 4
    member = support.login(scenario.member, password=scenario.password)
    assert member.get(url).status_code in (403, 404)
    schema = contract_schema()
    assert "/api/v1/o/{organization_id}/billing/consumption/" in schema["paths"]
