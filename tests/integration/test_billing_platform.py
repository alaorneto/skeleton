"""Platform billing administration (#405): catalog, vouchers, provider accounts and accounts.

Runs on PostgreSQL with the runtime role, with billing on.
"""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)


@pytest.fixture
def platform(skeleton_db, settings):
    from skeleton.accounts.services import bootstrap_identity

    settings.BILLING_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    scenario = build_service_scenario(Note, slug="billing-platform")
    settings.SKELETON_BILLING_ENABLED = True
    admin, _ = bootstrap_identity(
        email="root@billing-platform.example.test", organization="billing-root", name="Root", password=FIXTURE_PASSWORD
    )
    client = support.login(admin, password=FIXTURE_PASSWORD)  # A fresh login counts as recent authentication.
    return scenario, admin, client


def post(client, name, data, **kwargs):
    return client.post(reverse(name, kwargs=kwargs), {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def test_only_the_platform_reaches_the_billing_pages(platform):
    scenario, admin, client = platform
    assert client.get(reverse("platform:billing")).status_code == 200
    member = support.login(scenario.member, password=FIXTURE_PASSWORD)
    assert member.get(reverse("platform:billing")).status_code == 403
    assert member.get(reverse("platform:organization-billing", kwargs={"sysid": scenario.a.pk})).status_code == 403
    refused = post(member, "platform:billing-product", {"code": "x", "kind": "base_plan", "name": "X"})
    assert refused.status_code == 403


def test_catalog_products_prices_and_vouchers(platform):
    from skeleton.billing.models import Price, Product, Voucher

    _, _, client = platform
    assert (
        post(
            client, "platform:billing-product", {"code": "pro", "kind": "base_plan", "name": "Pro", "is_public": "on"}
        ).status_code
        == 302
    )
    product = Product.objects.get(code="pro")
    created = post(
        client,
        "platform:billing-price",
        {
            "product": product.pk,
            "currency": "BRL",
            "amount": "49.90",
            "interval": "month",
            "interval_count": "1",
            "trial_days": "0",
            "storage_overage": "block",
            "included_storage_gb": "1",
            "limit-members": "5",
        },
    )
    assert created.status_code == 302
    price = Price.objects.get(product=product)
    assert (price.unit_amount, price.included_storage_bytes, price.limits) == (4990, 1024**3, {"members": 5})
    refused = post(
        client,
        "platform:billing-price",
        {"product": product.pk, "currency": "BRL", "amount": "1,999", "interval_count": "1", "trial_days": "0"},
    )
    assert refused.status_code == 400 and 'value="1,999"' in refused.content.decode()
    flags = post(
        client,
        "platform:billing-price-flags",
        {"is_active": "on", "is_default": "on", "revision": price.revision},
        sysid=price.pk,
    )
    assert flags.status_code == 302 and Price.objects.get(pk=price.pk).is_default
    stale = post(client, "platform:billing-price-flags", {"revision": price.revision}, sysid=price.pk)
    assert stale.status_code == 400  # The revision moved.
    assert (
        post(
            client,
            "platform:billing-voucher",
            {"code": "promo25", "kind": "percent", "percent": "25", "duration": "once"},
        ).status_code
        == 302
    )
    assert Voucher.objects.get(code="PROMO25").value == 2500


def test_invalid_catalog_input_comes_back_on_its_field_never_500(platform):
    """#947 (B3, B6): a bad percent or date was a 500; a refusal lost what was typed."""
    from skeleton.billing.models import Product, Voucher

    _, _, client = platform
    voucher = {"code": "promo", "kind": "percent", "percent": "abc", "duration": "once", "valid_until": "2026-02-31"}
    refused = post(client, "platform:billing-voucher", voucher)
    html = refused.content.decode()
    assert refused.status_code == 400 and not Voucher.objects.filter(code="PROMO").exists()
    assert 'value="promo"' in html and 'value="abc"' in html and 'id="voucher_percent_error"' in html
    assert 'id="voucher_valid_until_error"' in html and '<details class="create-panel mt-4" open>' in html
    fixed = post(
        client, "platform:billing-voucher", {"code": "dez", "kind": "fixed", "amount": "10,00", "duration": "once"}
    )
    assert fixed.status_code == 400 and 'id="voucher_currency_error"' in fixed.content.decode()
    cycles = post(client, "platform:billing-voucher", {"code": "free", "kind": "free_cycles", "duration": "once"})
    assert cycles.status_code == 400 and 'id="voucher_duration_error"' in cycles.content.decode()
    assert (
        post(
            client,
            "platform:billing-voucher",
            {"code": "dez", "kind": "fixed", "amount": "10,50", "currency": "brl", "duration": "once"},
        ).status_code
        == 302
    )
    assert (Voucher.objects.get(code="DEZ").value, Voucher.objects.get(code="DEZ").currency) == (1050, "BRL")
    product = {"code": "pro", "kind": "base_plan", "name": "Pro"}
    assert post(client, "platform:billing-product", product).status_code == 302
    repeated = post(client, "platform:billing-product", {**product, "name": "Outro Pro"})
    html = repeated.content.decode()
    assert repeated.status_code == 400 and 'value="Outro Pro"' in html and 'id="product_code_error"' in html
    assert "code: " not in html and Product.objects.filter(code="pro").count() == 1
    app = post(client, "platform:billing-product", {"code": "addon", "kind": "app", "name": "Addon"})
    assert app.status_code == 400 and 'id="product_app_label_error"' in app.content.decode()


def test_provider_secrets_are_never_shown_and_an_empty_secret_keeps_them(platform):
    from skeleton.billing.models import ProviderAccount
    from skeleton.testing.billing import use_fake_provider

    _, _, client = platform
    with use_fake_provider() as (_, fake):
        created = post(
            client,
            "platform:billing-provider-create",
            {
                "provider": "fake",
                "label": "Fake 2",
                "mode": "test",
                "api_key": "sk_secret_new",
                "webhook_secret": "whsec_secret_new",
                "enabled": "on",
            },
        )
        assert created.status_code == 302
        account = ProviderAccount.objects.get(label="Fake 2")
        missing = post(
            client,
            "platform:billing-provider-create",
            {"provider": "fake", "label": "Fake 3", "mode": "test", "api_key": "sk_typed", "currencies": "BRL, XX"},
        )
        html = missing.content.decode()
        assert missing.status_code == 400 and 'value="Fake 3"' in html and "sk_typed" not in html
        assert 'id="provider_new_webhook_secret_error"' in html and 'id="provider_new_currencies_error"' in html
        page = client.get(reverse("platform:billing")).content.decode()
        assert "sk_secret_new" not in page and "whsec_secret_new" not in page
        assert f"/billing/webhooks/fake/{account.pk}/" in page
        kept = post(
            client,
            "platform:billing-provider",
            {"label": "Fake 2b", "mode": "test", "enabled": "on", "revision": account.revision},
            sysid=account.pk,
        )
        assert kept.status_code == 302
        account.refresh_from_db()
        assert (account.label, account.secret("api_key")) == ("Fake 2b", "sk_secret_new")


def _subscribed(scenario):
    from skeleton.billing.models import Price, Product

    with system_context(reason="test:platform-catalog"):
        product = Product(code="plan", kind="base_plan", name="Plano")
        product.save()
        price = Price(product=product, currency="BRL", unit_amount=4990)
        price.save()
    with system_context(reason="test:platform-start", organization_id=scenario.a.pk):
        engine.start_subscription(price, now=MAR1)
        invoice = engine.current_subscription().invoices.get()
    return price, invoice


def test_offline_payment_releases_and_actions_need_a_reason(platform):
    from skeleton.billing.models import Invoice, Payment

    scenario, _, client = platform
    _, invoice = _subscribed(scenario)
    page = client.get(reverse("platform:organization-billing", kwargs={"sysid": scenario.a.pk}))
    assert page.status_code == 200 and invoice.number in page.content.decode()
    no_reason = post(
        client,
        "platform:organization-billing-action",
        {"invoice": invoice.pk, "reason": ""},
        sysid=scenario.a.pk,
        action="paid",
    )
    assert no_reason.status_code == 400
    paid = post(
        client,
        "platform:organization-billing-action",
        {"invoice": invoice.pk, "reason": "Transferência 123"},
        sysid=scenario.a.pk,
        action="paid",
    )
    assert paid.status_code == 302
    with system_context(reason="test:platform-read", organization_id=scenario.a.pk):
        assert Invoice.objects.get(pk=invoice.pk).status == "paid"
        payment = Payment.objects.get()
        assert (payment.method, payment.note) == ("offline", "Transferência 123")
        assert engine.current_subscription().status == "active"


def test_void_extend_and_courtesy(platform):
    from skeleton.billing.models import Invoice

    scenario, _, client = platform
    price, invoice = _subscribed(scenario)
    voided = post(
        client,
        "platform:organization-billing-action",
        {"invoice": invoice.pk, "reason": "Cobrança errada"},
        sysid=scenario.a.pk,
        action="void",
    )
    assert voided.status_code == 302
    until = (datetime.now(UTC) + timedelta(days=10)).date().isoformat()
    bad_date = post(
        client,
        "platform:organization-billing-action",
        {"until": "2026-02-31", "reason": "Negociação"},
        sysid=scenario.a.pk,
        action="extend",
    )
    html = bad_date.content.decode()
    assert bad_date.status_code == 400 and 'id="extend_until_error"' in html and 'value="Negociação"' in html
    assert (
        post(
            client,
            "platform:organization-billing-action",
            {"until": until, "reason": "Negociação"},
            sysid=scenario.a.pk,
            action="extend",
        ).status_code
        == 302
    )
    with system_context(reason="test:platform-read-2", organization_id=scenario.a.pk):
        voided_invoice = Invoice.objects.get(pk=invoice.pk)
        assert (voided_invoice.status, voided_invoice.status_note) == ("void", "Cobrança errada")
        assert engine.account().access_override_reason == "Negociação"
    courtesy = post(
        client,
        "platform:organization-billing-action",
        {"price": price.pk, "reason": "Parceiro"},
        sysid=scenario.b.pk,
        action="courtesy",
    )
    assert courtesy.status_code == 302
    with system_context(reason="test:platform-read-b", organization_id=scenario.b.pk):
        subscription = engine.current_subscription()
        assert subscription.status == "active"
        renewal = engine.renew_due(now=subscription.current_period_end)
        assert renewal.total == 0 and renewal.status == "paid"  # The courtesy voucher covers every renewal.


def test_the_billing_platform_role_runs_the_catalog_but_not_accounts(platform):
    from allauth.account.models import EmailAddress

    from skeleton.accounts.models import PlatformRoleAssignment
    from skeleton.accounts.services import create_identity

    scenario, _, _ = platform
    with system_context(reason="test:billing-role"):
        operator = create_identity(email="billing-op@billing-platform.example.test", password=FIXTURE_PASSWORD)
        EmailAddress.objects.create(user=operator, email=operator.email, verified=True, primary=True)
        PlatformRoleAssignment(user=operator, role="billing").save()
    client = support.login(operator, password=FIXTURE_PASSWORD)
    assert client.get(reverse("platform:billing")).status_code == 200
    created = post(client, "platform:billing-product", {"code": "seats", "kind": "storage_pack", "name": "Assentos"})
    assert created.status_code == 302
    assert client.get(reverse("platform:organization-billing", kwargs={"sysid": scenario.a.pk})).status_code == 403
    assert client.get(reverse("platform:users")).status_code == 403


def test_a_refused_invoice_action_comes_back_to_the_confirmation_with_the_reason(platform):
    """The service refuses: the confirmation shows again with the error and what was typed (#966)."""
    scenario, _, client = platform
    _, invoice = _subscribed(scenario)
    for action, reason in (("paid", "Transferência 123"), ("void", "Anular <depois> & pago")):
        response = post(
            client,
            "platform:organization-billing-action",
            {"invoice": invoice.pk, "reason": reason},
            sysid=scenario.a.pk,
            action=action,
        )
    html = response.content.decode()
    assert response.status_code == 400  # A paid invoice cannot be voided.
    assert "Anular &lt;depois&gt; &amp; pago</textarea>" in html and "<depois>" not in html
    assert 'class="error-summary' in html and 'name="invoice"' in html
