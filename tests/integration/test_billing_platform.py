"""Platform billing administration (#405, #1034): prices, vouchers, provider accounts and accounts.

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
    settings.SKELETON_BILLING_FREE_MONTHS = 0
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
    refused = post(
        member,
        "platform:billing-voucher",
        {"code": "x", "kind": "percent", "percent": "5", "months_mode": "months", "months": "1"},
    )
    assert refused.status_code == 403


def test_catalog_links_the_package_prices_and_creates_vouchers(platform):
    from uuid import uuid4

    from skeleton.billing.models import Voucher
    from skeleton.billing.packages import set_package_price
    from skeleton.tenancy.context import request_context
    from skeleton.testing.billing import make_package

    _, admin, client = platform
    pro = make_package("pro", members=5, storage_mb=1024)
    with request_context(actor=admin, request_id=uuid4(), source="test:billing-price"):
        price = set_package_price(actor=admin, bundle=pro, currency="BRL", unit_amount=4990, extra_member_amount=1500)
    assert (price.unit_amount, price.extra_member_amount, price.interval) == (4990, 1500, "month")
    page = client.get(reverse("platform:billing")).content.decode()
    # The prices live with each package (#1035): the billing page links there.
    assert reverse("platform:packages") in page and "49,90" not in page
    packages = client.get(reverse("platform:packages")).content.decode()
    assert "Pro" in packages and "49,90" in packages
    # The product and price forms left /platform/billing/ (#1034); the packages page sets prices (#1035).
    for path in ("products/", "prices/", f"prices/{price.pk}/"):
        assert client.post(f"/platform/billing/{path}").status_code == 404
    assert (
        post(
            client,
            "platform:billing-voucher",
            {"code": "promo25", "kind": "percent", "percent": "25", "months_mode": "months", "months": "1"},
        ).status_code
        == 302
    )
    assert Voucher.objects.get(code="PROMO25").value == 2500


def test_invalid_catalog_input_comes_back_on_its_field_never_500(platform):
    """#947 (B3, B6): a bad percent or date was a 500; a refusal lost what was typed."""
    from skeleton.billing.models import Voucher

    _, _, client = platform
    voucher = {
        "code": "promo",
        "kind": "percent",
        "percent": "abc",
        "months_mode": "months",
        "months": "1",
        "valid_until": "2026-02-31",
    }
    refused = post(client, "platform:billing-voucher", voucher)
    html = refused.content.decode()
    assert refused.status_code == 400 and not Voucher.objects.filter(code="PROMO").exists()
    assert 'value="promo"' in html and 'value="abc"' in html and 'id="voucher_percent_error"' in html
    assert 'id="voucher_valid_until_error"' in html and '<details class="create-panel mt-4" open>' in html
    fixed = post(
        client,
        "platform:billing-voucher",
        {"code": "dez", "kind": "fixed", "amount": "10,00", "months_mode": "months", "months": "1"},
    )
    assert fixed.status_code == 400 and 'id="voucher_currency_error"' in fixed.content.decode()
    cycles = post(client, "platform:billing-voucher", {"code": "free", "kind": "free_cycles", "months_mode": "forever"})
    assert cycles.status_code == 400 and 'id="voucher_months_mode_error"' in cycles.content.decode()
    assert (
        post(
            client,
            "platform:billing-voucher",
            {
                "code": "dez",
                "kind": "fixed",
                "amount": "10,50",
                "currency": "brl",
                "months_mode": "months",
                "months": "1",
            },
        ).status_code
        == 302
    )
    assert (Voucher.objects.get(code="DEZ").value, Voucher.objects.get(code="DEZ").currency) == (1050, "BRL")


def test_the_voucher_form_speaks_of_months_and_restricts_to_one_organization(platform):
    """#1038: some months map to repeating, indefinitely to forever; the organization is a choice of active ones."""
    from uuid import uuid4

    from skeleton.billing.models import Voucher
    from skeleton.testing.billing import make_package, package_price

    scenario, _, client = platform
    package_price(make_package("essencial", price=9900))
    base = {"kind": "percent", "percent": "20", "max_redemptions": "50", "valid_until": "2026-03-31"}
    page = client.get(reverse("platform:billing")).content.decode()
    assert f"{scenario.a.name} · {scenario.a.slug}" in page and "Essencial · essencial" in page
    months = post(
        client,
        "platform:billing-voucher",
        {
            **base,
            "code": "lancamento20",
            "months_mode": "months",
            "months": "3",
            "restricted_organization": str(scenario.a.pk),
            "applies_to": "essencial",
        },
    )
    assert months.status_code == 302
    created = Voucher.objects.get(code="LANCAMENTO20")
    assert (created.kind, created.value, created.duration, created.duration_cycles) == ("percent", 2000, "repeating", 3)
    assert (created.restricted_organization_id, created.max_redemptions, created.applies_to) == (
        scenario.a.pk,
        50,
        ["essencial"],
    )
    assert created.valid_until == datetime(2026, 4, 1, tzinfo=UTC)  # Usable through the whole last day.
    forever = post(client, "platform:billing-voucher", {**base, "code": "sempre20", "months_mode": "forever"})
    assert forever.status_code == 302
    created = Voucher.objects.get(code="SEMPRE20")
    assert (created.duration, created.duration_cycles, created.restricted_organization_id) == ("forever", None, None)
    missing = post(client, "platform:billing-voucher", {**base, "code": "semmeses", "months_mode": "months"})
    assert missing.status_code == 400 and 'id="voucher_months_error"' in missing.content.decode()
    for value in (str(uuid4()), "abc"):
        refused = post(
            client,
            "platform:billing-voucher",
            {**base, "code": "outra", "months_mode": "forever", "restricted_organization": value},
        )
        html = refused.content.decode()
        assert refused.status_code == 400 and 'id="voucher_restricted_organization_error"' in html
    assert not Voucher.objects.filter(code__in=("SEMMESES", "OUTRA")).exists()
    listing = client.get(reverse("platform:billing")).content.decode()
    for text in ("20%", "3 meses", "Indeterminado", scenario.a.name, "Qualquer", "0 de 50", "Até "):
        assert text in listing, text


def test_the_voucher_service_refuses_an_organization_that_is_not_active(platform):
    from uuid import uuid4

    from allauth.account.models import EmailAddress
    from django.core.exceptions import ValidationError

    from skeleton.accounts.models import PlatformRoleAssignment
    from skeleton.accounts.services import create_identity
    from skeleton.billing import platform as operations
    from skeleton.tenancy.context import request_context

    with system_context(reason="test:billing-voucher-role"):
        operator = create_identity(email="voucher-op@billing-platform.example.test", password=FIXTURE_PASSWORD)
        EmailAddress.objects.create(user=operator, email=operator.email, verified=True, primary=True)
        PlatformRoleAssignment(user=operator, role="billing").save()
    for value in (uuid4(), "abc"):
        with request_context(actor=operator, request_id=uuid4(), source="test:voucher-service"):
            with pytest.raises(ValidationError) as refused:
                operations.create_voucher(
                    operator,
                    code="OUTRA",
                    kind="percent",
                    value=2000,
                    duration="forever",
                    restricted_organization=value,
                )
        assert list(refused.value.error_dict) == ["restricted_organization"]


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
    from skeleton.testing.billing import make_package, package_price

    bundle = make_package("plano", price=4990)
    with system_context(reason="test:platform-start", organization_id=scenario.a.pk):
        engine.start_subscription(package_price(bundle), now=MAR1)
        invoice = engine.current_subscription().invoices.get()
    return bundle, invoice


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
    bundle, invoice = _subscribed(scenario)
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
        {"bundle": bundle.pk, "reason": "Parceiro"},
        sysid=scenario.b.pk,
        action="courtesy",
    )
    assert courtesy.status_code == 302
    with system_context(reason="test:platform-read-b", organization_id=scenario.b.pk):
        from skeleton.system.product_packages import bundle_of

        assert bundle_of(scenario.b.pk).pk == bundle.pk  # The courtesy gives the package, not only its price.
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
    created = post(
        client,
        "platform:billing-voucher",
        {"code": "op10", "kind": "percent", "percent": "10", "months_mode": "months", "months": "1"},
    )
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


def test_the_platform_changes_the_billing_day_with_a_reason(platform):
    scenario, _, client = platform
    _subscribed(scenario)
    url = reverse("platform:organization-billing", kwargs={"sysid": scenario.a.pk})
    with system_context(reason="test:platform-day", organization_id=scenario.a.pk):
        subscription = engine.current_subscription()
    html = client.get(url).content.decode()
    assert "Próxima fatura em" in html and "todo dia 1" in html and 'id="billing_day_day"' in html
    action = {"sysid": scenario.a.pk, "action": "day"}
    data = {"day": "31", "revision": subscription.revision}
    no_reason = post(client, "platform:organization-billing-action", {**data, "reason": ""}, **action)
    assert no_reason.status_code == 400 and 'id="billing_day_reason_error"' in no_reason.content.decode()
    stale = {"day": "31", "revision": subscription.revision + 1, "reason": "Pedido do cliente"}
    assert post(client, "platform:organization-billing-action", stale, **action).status_code == 400
    saved = post(client, "platform:organization-billing-action", {**data, "reason": "Pedido do cliente"}, **action)
    assert saved.status_code == 302
    with system_context(reason="test:platform-day-read", organization_id=scenario.a.pk):
        changed = engine.current_subscription()
        assert (changed.billing_anchor_day, changed.billing_anchor_reason) == (31, "Pedido do cliente")
        assert changed.current_period_end == subscription.current_period_end
    assert "ou no último dia do mês" in client.get(url).content.decode()
    member = support.login(scenario.admin_a, password=FIXTURE_PASSWORD)
    refused = post(member, "platform:organization-billing-action", {**data, "reason": "Outro"}, **action)
    assert refused.status_code == 403
    with system_context(reason="test:platform-day-b", organization_id=scenario.b.pk):
        assert engine.current_subscription() is None
    assert (
        'id="billing_day_day"'
        not in client.get(reverse("platform:organization-billing", kwargs={"sysid": scenario.b.pk})).content.decode()
    )  # Without a subscription, no form.
