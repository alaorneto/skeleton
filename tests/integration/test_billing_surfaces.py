"""Billing surfaces (#404): BillingService, the /o/<org>/billing/ pages and the REST routes.

Runs on PostgreSQL with the runtime role, with billing on and the in-memory FakeProvider.
"""

from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.service_api import errors
from skeleton.service_api.billing import BillingService
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import use_fake_provider
from skeleton.testing.service_api import (
    assert_rejects_other_actor,
    assert_service_contract,
    build_service_scenario,
)
from tests import support

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)


@pytest.fixture
def billing(skeleton_db, settings):
    from skeleton.testing.billing import make_package, package_price

    settings.BILLING_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    scenario = build_service_scenario(Note, slug="billing-surfaces")
    settings.SKELETON_BILLING_ENABLED = True
    prices = {
        "plan": package_price(make_package("plan", price=4990, signup_visible=True)),
        "notes": package_price(
            make_package("notes", kind="addon", apps=["example_notes"], price=1000, signup_visible=True)
        ),
    }
    with use_fake_provider() as (provider, account):
        yield scenario, prices, provider


def login(scenario, user):
    return support.login(user, password=scenario.password)


def test_the_service_keeps_the_contract():
    assert_service_contract(BillingService)


def test_reads_for_apps_and_default_deny_for_the_account(billing):
    scenario, prices, _ = billing
    service = BillingService()
    with scenario.acting(scenario.member) as member:
        assert service.access_state(actor=member).level == "active"
        assert service.entitlement(actor=member, app_label="example_notes") is False
        assert service.storage_allowance(actor=member).overage == "block"
        for call in (
            lambda: service.subscription(actor=member),
            lambda: service.list_invoices(actor=member),
            lambda: service.change_base_package(actor=member, code="plan"),
            lambda: service.add_addon(actor=member, code="notes"),
            lambda: service.next_invoice(actor=member),
            lambda: service.overdue_invoice(actor=member),
        ):
            with pytest.raises(errors.NotFound):
                call()
    assert_rejects_other_actor(
        scenario.caller(lambda actor: service.subscription(actor=scenario.admin_a), user=scenario.member)
    )


def test_the_administrator_contracts_pays_and_the_app_opens(billing):
    scenario, prices, provider = billing
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        packages = service.change_base_package(actor=admin, code="plan", terms_version="1")
        assert packages.base.code == "plan" and engine.account().terms_version_accepted == "1"
        assert service.subscription(actor=admin).status == "incomplete"
        with pytest.raises(errors.InvalidInput):
            service.add_addon(actor=admin, code="notes")  # Incomplete subscription (#883).
        [initial] = service.list_invoices(actor=admin).items
        engine.settle_invoice(engine.current_subscription().invoices.get(pk=initial.sysid))
        service.add_addon(actor=admin, code="notes")
        summary = service.subscription(actor=admin)
        # At once and without an invoice: the next renewal charges it (#1036).
        assert [(item.kind, item.status) for item in summary.items] == [("base_plan", "active"), ("addon", "active")]
        assert [invoice.status for invoice in service.list_invoices(actor=admin).items] == ["paid"]
        assert service.entitlement(actor=admin, app_label="example_notes") is True
        subscription = engine.current_subscription()
        renewal = engine.renew_due(now=subscription.current_period_end)
        open_invoice = next(
            invoice for invoice in service.list_invoices(actor=admin).items if invoice.sysid == renewal.pk
        )
        assert open_invoice.status == "open"
        link = service.checkout(actor=admin, invoice_id=open_invoice.sysid, return_url="https://app.example.test/b")
        assert link.url.startswith("https://fake.example.test/pay/")
        with pytest.raises(errors.InvalidInput):
            service.checkout(actor=admin, invoice_id=open_invoice.sysid, return_url="https://evil.test/b")
        with pytest.raises(errors.InvalidInput):
            service.add_addon(actor=admin, code="notes")  # Already contracted.
        with pytest.raises(errors.NotFound):
            service.add_addon(actor=admin, code="plan")  # Not an add-on.
    with scenario.acting(scenario.admin_b, scenario.b) as admin_b:
        assert service.subscription(actor=admin_b) is None  # A/B.
        with pytest.raises(errors.NotFound):
            service.checkout(actor=admin_b, invoice_id=open_invoice.sysid, return_url="https://app.example.test/b")


def test_check_quota_for_apps(billing):
    scenario, prices, _ = billing
    service = BillingService()
    with scenario.acting(scenario.member) as member:
        service.check_quota(actor=member, metric="members")  # No subscription: no limit.
        with pytest.raises(errors.InvalidInput):
            service.check_quota(actor=member, metric="example_notes.unknown")


def test_the_pages_and_routes(billing):
    scenario, prices, provider = billing
    admin = login(scenario, scenario.admin_a)
    page = reverse("billing-overview", kwargs={"organization_id": scenario.a.pk})
    response = admin.get(page)
    assert response.status_code == 200 and "Seu pacote" in response.content.decode()
    hub = admin.get(reverse("web:organization-admin", kwargs={"organization_id": scenario.a.pk})).content.decode()
    assert page in hub  # The settings area links the billing area for the administrator (#621).
    csrf = admin.cookies["csrftoken"].value
    contract = reverse("billing-package", kwargs={"organization_id": scenario.a.pk})
    refused = admin.post(contract, {"code": "plan", "csrfmiddlewaretoken": csrf})
    assert refused.status_code == 400 and "Aceite os termos" in refused.content.decode()
    admin.post(contract, {"code": "plan", "accept_terms": "on", "csrfmiddlewaretoken": csrf})
    with system_context(reason="test:surfaces-read", organization_id=scenario.a.pk):
        invoice = engine.current_subscription().invoices.get()
    pay = reverse("billing-pay", kwargs={"organization_id": scenario.a.pk, "invoice_id": invoice.pk})
    redirected = admin.post(pay, {"csrfmiddlewaretoken": csrf})
    assert redirected.status_code == 302 and redirected["Location"].startswith("https://fake.example.test/pay/")
    member = login(scenario, scenario.member)
    assert member.get(page).status_code == 403  # No billing capability.
    api = reverse("api-billing", kwargs={"organization_id": scenario.a.pk})
    data = admin.get(api).json()
    assert data["subscription"]["status"] == "incomplete" and data["invoices"][0]["number"] == invoice.number
    assert member.get(api).status_code in (403, 404)
    action = reverse("api-billing-action", kwargs={"organization_id": scenario.a.pk, "action": "voucher"})
    voucher = admin.post(action, {"code": "NOPE"}, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)
    assert voucher.status_code == 400


def test_the_billing_pages_stay_open_while_suspended(billing):
    from skeleton.billing.models import BillingAccount

    scenario, prices, _ = billing
    with system_context(reason="test:surfaces-suspend", organization_id=scenario.a.pk):
        engine.ensure_account()
        BillingAccount.objects.update(access_state="suspended")
    admin = login(scenario, scenario.admin_a)
    assert admin.get(reverse("billing-overview", kwargs={"organization_id": scenario.a.pk})).status_code == 200
    assert admin.get(reverse("web:dashboard", kwargs={"organization_id": scenario.a.pk})).status_code == 403
    member = login(scenario, scenario.member)
    assert member.get(reverse("billing-overview", kwargs={"organization_id": scenario.a.pk})).status_code == 403


def test_the_apps_page_offers_to_contract_an_unpaid_app(billing):
    scenario, prices, _ = billing
    admin = login(scenario, scenario.admin_a)
    url = reverse("application-list", kwargs={"organization_id": scenario.a.pk})
    contract = reverse("billing-action", kwargs={"organization_id": scenario.a.pk, "action": "add-addon"})
    page = admin.get(url).content.decode()
    assert "Contratar" in page and f"{contract}?code=notes" in page
    assert "R$ 10,00" in page and "Não contratado" in page


def test_who_manages_apps_but_not_billing_sees_no_price_and_no_way_to_contract(billing):
    """The price and the plan are only for ``billing.view`` (#1486)."""
    from skeleton.access.models import MemberRole, Role
    from skeleton.tenancy.models import Membership

    scenario, _, _ = billing
    with system_context(reason="test:surfaces-app-manager", organization_id=scenario.a.pk):
        role = Role.objects.get(code="app_manager", is_builtin=True)
        membership = Membership.objects.get(user=scenario.member)
        MemberRole.objects.create(organization=scenario.a, membership=membership, role=role)
    manager = login(scenario, scenario.member)
    kwargs = {"organization_id": scenario.a.pk}
    for page in (
        reverse("application-list", kwargs=kwargs),
        reverse("application-admin", kwargs={**kwargs, "app_label": "example_notes"}),
    ):
        response = manager.get(page)
        html = response.content.decode()
        assert response.status_code == 200 and "Não contratado" in html
        assert "R$" not in html and "Contratar" not in html and "/billing/" not in html


def test_billing_account_form_keeps_what_was_typed_and_checks_the_tax_id(billing):
    """Errors come back on the field with status 400 and the values typed, never a redirect (#947)."""
    from skeleton.billing.models import BillingAccount

    scenario, _, _ = billing
    admin = login(scenario, scenario.admin_a)
    csrf = admin.cookies["csrftoken"].value
    url = reverse("billing-action", kwargs={"organization_id": scenario.a.pk, "action": "account"})
    values = {"legal_name": "Empresa Exemplo Ltda", "billing_email": "fin@empresa.example.test", "country": "BR"}
    wrong = admin.post(url, {**values, "tax_id": "12.345.678/0001-00", "csrfmiddlewaretoken": csrf})
    assert wrong.status_code == 400
    form = wrong.context["account_form"]
    assert "dígitos verificadores do CNPJ" in form.errors["tax_id"][0]
    html = wrong.content.decode()
    assert "Empresa Exemplo Ltda" in html and "fin@empresa.example.test" in html and "12.345.678/0001-00" in html
    assert 'autocomplete="organization"' in html and 'autocomplete="email"' in html
    for tax_id, message in (("111.111.111-11", "todos os dígitos iguais"), ("123", "foram 3 caracteres")):
        refused = admin.post(url, {**values, "tax_id": tax_id, "csrfmiddlewaretoken": csrf})
        assert refused.status_code == 400 and message in refused.context["account_form"].errors["tax_id"][0]
    with system_context(reason="test:account-untouched", organization_id=scenario.a.pk):
        assert not BillingAccount.objects.filter(legal_name="Empresa Exemplo Ltda").exists()
    # A valid CNPJ (numeric and alphanumeric) and CPF are saved; abroad the number is free.
    for country, tax_id in (
        ("BR", "11.222.333/0001-81"),
        ("BR", "12.ABC.345/01DE-35"),
        ("BR", "529.982.247-25"),
        ("PT", "PT123"),
    ):
        saved = admin.post(url, {**values, "country": country, "tax_id": tax_id, "csrfmiddlewaretoken": csrf})
        assert saved.status_code == 302, (tax_id, saved.context and saved.context["account_form"].errors)
    with system_context(reason="test:account-saved", organization_id=scenario.a.pk):
        account = BillingAccount.objects.get()
        assert (account.legal_name, account.country, account.tax_id) == ("Empresa Exemplo Ltda", "PT", "PT123")


def test_removing_an_addon_is_confirmed(billing):
    scenario, prices, _ = billing
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        service.change_base_package(actor=admin, code="plan", terms_version="1")
        [initial] = service.list_invoices(actor=admin).items
        engine.settle_invoice(engine.current_subscription().invoices.get(pk=initial.sysid))
        service.add_addon(actor=admin, code="notes")
    client = login(scenario, scenario.admin_a)
    overview = client.get(reverse("billing-overview", kwargs={"organization_id": scenario.a.pk})).content.decode()
    url = reverse("billing-action", kwargs={"organization_id": scenario.a.pk, "action": "remove-addon"})
    assert f'href="{url}?code=notes"' in overview
    page = client.get(url, {"code": "notes"})
    assert page.status_code == 200 and "Remover add-on" in page.content.decode()
    assert client.get(url, {"code": "plan"}).status_code == 404
    other = login(scenario, scenario.admin_b)
    assert (
        other.get(
            reverse("billing-action", kwargs={"organization_id": scenario.b.pk, "action": "remove-addon"}),
            {"code": "notes"},
        ).status_code
        == 404
    )
