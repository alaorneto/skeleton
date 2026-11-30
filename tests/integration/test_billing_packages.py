"""The price of a package and the package policy of billing (#1034).

Runs on PostgreSQL with the runtime role. Each package (``make_package``) has a billing product
and price versions per currency; assigning packages with billing on starts and ends the
subscription items in the same transaction, and the apps follow the packages in force.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.billing.periods import add_months
from skeleton.system import product_packages
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.billing import _platform_actor, make_package, package_price
from skeleton.testing.service_api import build_service_scenario

pytestmark = pytest.mark.needs_example_app
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)
NOTES = "example_notes"


@pytest.fixture
def scenario(skeleton_db, settings):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    scenario = build_service_scenario(Note, slug="billing-packages")
    settings.SKELETON_BILLING_ENABLED = True
    return scenario


def as_platform(fn):
    actor = _platform_actor()
    with request_context(actor=actor, request_id=uuid4(), source="test:billing-packages"):
        return fn(actor)


def in_org(organization):
    return system_context(reason="test:billing-packages", organization_id=organization.pk)


def organization(org):
    from skeleton.tenancy.models import Organization

    return Organization.all_objects.get(pk=org.pk)


def codes(error, field):
    return [item.code for item in error.value.error_dict[field]]


def items():
    subscription = engine.current_subscription()
    if subscription is None:
        return []
    return [
        (item.price.product.code, item.status, item.ends_at)
        for item in subscription.items.select_related("price__product").order_by("created_at", "sysid")
    ]


def notes_available():
    from skeleton.system.applications import application_state

    engine.forget()
    return application_state(NOTES)["available"]


# --------------------------------------------------------------------------- prices


def test_a_new_price_is_a_new_version_and_equal_terms_write_nothing(scenario):
    from skeleton.billing.models import Price, Product
    from skeleton.billing.packages import package_prices, set_package_price

    essencial = make_package("essencial", members=5, storage_mb=1024)
    first = as_platform(
        lambda actor: set_package_price(
            actor=actor,
            bundle=essencial,
            currency="brl",
            unit_amount=9900,
            extra_member_amount=1500,
            extra_storage_mb_micros=500,
        )
    )
    assert (first.currency, first.unit_amount, first.interval, first.interval_count) == ("BRL", 9900, "month", 1)
    assert (first.extra_member_amount, first.extra_storage_mb_micros) == (1500, 500)
    with system_context(reason="test:billing-product"):
        product = Product.objects.get(bundle=essencial)
        assert (product.code, product.kind, product.name) == ("essencial", "base_plan", "Essencial")
    same = as_platform(
        lambda actor: set_package_price(
            actor=actor,
            bundle=essencial,
            currency="BRL",
            unit_amount=9900,
            extra_member_amount=1500,
            extra_storage_mb_micros=500,
        )
    )
    assert same.pk == first.pk and same.revision == first.revision  # Idempotent: nothing written.
    second = as_platform(
        lambda actor: set_package_price(actor=actor, bundle=essencial, currency="BRL", unit_amount=10900)
    )
    usd = as_platform(lambda actor: set_package_price(actor=actor, bundle=essencial, currency="USD", unit_amount=2000))
    with system_context(reason="test:billing-prices"):
        first.refresh_from_db()
        assert not first.is_active and second.is_active and usd.is_active
        assert package_price(essencial).pk == second.pk and package_price(essencial, "USD").pk == usd.pk
        assert [price.pk for price in package_prices(essencial)] == [second.pk, first.pk, usd.pk]
        # At most one active price per package and currency, in the database too.
        with pytest.raises((IntegrityError, ValidationError)), transaction.atomic():
            Price(product=product, currency="BRL", unit_amount=1).save()


def test_an_addon_has_no_additional_price_and_old_kinds_are_never_created(scenario):
    from skeleton.billing.models import Product
    from skeleton.billing.packages import set_package_price

    relatorios = make_package("relatorios", kind="addon", apps=[NOTES])
    with pytest.raises(ValidationError) as refused:
        as_platform(
            lambda actor: set_package_price(
                actor=actor, bundle=relatorios, currency="BRL", unit_amount=3000, extra_member_amount=100
            )
        )
    assert codes(refused, "extra_member_amount") == ["addon_extra"]
    with pytest.raises(ValidationError) as billed:
        as_platform(
            lambda actor: set_package_price(
                actor=actor,
                bundle=relatorios,
                currency="BRL",
                unit_amount=3000,
                usage={"x.y": {"included": 1, "overage": "bill", "unit": 1, "unit_amount": 1}},
            )
        )
    assert "usage" in billed.value.error_dict
    with system_context(reason="test:billing-old-kinds"):
        for kind in ("app", "storage_pack", "usage_pack"):
            with pytest.raises(ValidationError) as old, transaction.atomic():
                Product(
                    code=f"old-{kind.replace('_', '-')}",
                    kind=kind,
                    name="Antigo",
                    app_label="x" if kind == "app" else "",
                ).save()
            assert codes(old, "kind") == ["kind"]


def test_only_the_platform_sets_prices(scenario):
    from skeleton.billing.packages import set_package_price

    essencial = make_package("essencial")
    with (
        pytest.raises(PermissionDenied),
        request_context(actor=scenario.admin_a, request_id=uuid4(), source="test:billing-not-platform"),
    ):
        set_package_price(actor=scenario.admin_a, bundle=essencial, currency="BRL", unit_amount=1)


# --------------------------------------------------------------------------- the policy


def test_packages_become_items_and_the_apps_follow_them(scenario):
    essencial = make_package("essencial", price=9900)
    relatorios = make_package("relatorios", kind="addon", apps=[NOTES], price=3000)
    org = organization(scenario.a)
    with in_org(scenario.a):
        assert not notes_available()  # A paid app (in a package) without the package.
        product_packages.change_base(org, essencial, now=MAR1)
        assert items() == [("essencial", "pending", None)]
        engine.settle_invoice(engine.current_subscription().invoices.get(), now=MAR1)
        product_packages.add_addon(org, relatorios, now=MAR1 + timedelta(days=1))
        # At once, without an invoice: the next renewal charges it (#1036).
        assert items()[-1] == ("relatorios", "active", None)
        assert engine.current_subscription().invoices.count() == 1
        assert notes_available()  # The package decides the right, not the payment.
        product_packages.remove_addon(org, relatorios, now=MAR1 + timedelta(days=2))
        assert items()[-1] == ("relatorios", "active", APR1)  # Until the end of the paid period.
        assert notes_available()
    assert product_packages.apply_due(now=APR1) == 1
    with in_org(scenario.a):
        assert items()[-1] == ("relatorios", "ended", APR1)
        assert not notes_available()
    with in_org(scenario.b):
        assert engine.current_subscription() is None  # A/B: B has no items.
        assert not notes_available()


def test_a_package_without_a_price_in_the_currency_is_refused_and_nothing_is_written(scenario):
    from skeleton.billing.models import Subscription
    from skeleton.system.models import OrganizationBundle

    dolar = make_package("dolar", price=1000, currency="USD")
    with in_org(scenario.a):
        with pytest.raises(ValidationError) as refused:
            product_packages.change_base(organization(scenario.a), dolar, now=MAR1)
        assert codes(refused, "bundle") == ["no_price"]
        assert not Subscription.objects.exists()
        assert not OrganizationBundle.objects.filter(bundled_organization_id=scenario.a.pk).exists()


def test_billing_off_assigning_packages_creates_no_account(scenario, settings):
    from skeleton.billing.models import BillingAccount

    settings.SKELETON_BILLING_ENABLED = False
    essencial = make_package("essencial", price=9900)
    relatorios = make_package("relatorios", kind="addon", apps=[NOTES], price=3000)
    org = organization(scenario.a)
    with in_org(scenario.a):
        product_packages.change_base(org, essencial, now=MAR1)
        product_packages.add_addon(org, relatorios, now=MAR1)
        assert not BillingAccount.objects.exists()
        assert notes_available()  # Billing off: every app is open.


def test_a_new_organization_gets_the_default_package_and_one_free_month(scenario, settings):
    from skeleton.accounts.services import create_identity
    from skeleton.system.models import OrganizationBundle
    from skeleton.tenancy.services import create_organization

    settings.SKELETON_BILLING_FREE_MONTHS = 1
    padrao = make_package("padrao", price=4900, is_default=True)
    with system_context(reason="test:billing-owner"):
        owner = create_identity(email="owner@billing-default.example.test", password="Fixture-only-password-2026!")  # noqa: S106
    created = create_organization(owner=owner, slug="billing-default", name="Padrão")
    with in_org(created):
        assert OrganizationBundle.objects.get(bundled_organization_id=created.pk).bundle_id == padrao.pk
        subscription = engine.current_subscription()
        start = subscription.current_period_start
        assert subscription.status == "trialing" and subscription.trial_end == add_months(start, 1)
        assert subscription.billing_anchor_day == start.day
        assert not subscription.invoices.exists()


def test_without_free_months_the_first_invoice_is_due_at_once(scenario, settings):
    from skeleton.accounts.services import create_identity
    from skeleton.tenancy.services import create_organization

    make_package("padrao", price=4900, is_default=True)
    with system_context(reason="test:billing-owner-paid"):
        owner = create_identity(email="owner@billing-paid.example.test", password="Fixture-only-password-2026!")  # noqa: S106
    created = create_organization(owner=owner, slug="billing-paid", name="Paga")
    with in_org(created):
        subscription = engine.current_subscription()
        [invoice] = subscription.invoices.all()
        assert subscription.status == "incomplete" and subscription.trial_end is None
        assert (invoice.status, invoice.total) == ("open", 4900)


def test_an_item_of_the_old_catalog_ends_at_the_renewal_unbilled(scenario, caplog):
    from skeleton.billing.models import Price, Product

    essencial = make_package("essencial", price=9900)
    with system_context(reason="test:billing-legacy"):
        legacy = Product(code="legado", kind="addon", name="Legado")
        legacy.save()
        legacy_price = Price(product=legacy, currency="BRL", unit_amount=500)
        legacy_price.save()
    with in_org(scenario.a):
        product_packages.change_base(organization(scenario.a), essencial, now=MAR1)
        engine.settle_invoice(engine.current_subscription().invoices.get(), now=MAR1)
        from skeleton.billing.models import SubscriptionItem

        subscription = engine.current_subscription()
        item = SubscriptionItem(
            organization_id=scenario.a.pk,
            subscription=subscription,
            price=legacy_price,
            status="active",
            starts_at=MAR1,
        )
        item.save()  # Contracted and paid with the catalog before #1034.
        paid = engine.LineDraft(
            kind="proration",
            description="Legado",
            amount=500,
            unit_amount=500,
            period_start=MAR1,
            period_end=APR1,
            item=item,
        )
        engine.settle_invoice(engine.issue_invoice(subscription.account, subscription, [paid], now=MAR1), now=MAR1)
        with caplog.at_level(logging.INFO, logger="skeleton.billing"):
            invoice = engine.renew_due(now=APR1)
        item.refresh_from_db()
        assert (item.status, item.ends_at) == ("ended", APR1)
        assert [line.description for line in invoice.lines.all()] == ["Essencial"]
    [record] = [record for record in caplog.records if record.getMessage() == "billing.legacy_item_ended"]
    assert (record.organization_id, record.item_id) == (str(scenario.a.pk), str(item.pk))


def test_the_offers_are_the_current_prices_of_the_offered_packages(scenario):
    from skeleton.service_api.billing import BillingService

    make_package("essencial", price=9900, storage_mb=1024, signup_visible=True)
    make_package("relatorios", kind="addon", apps=[NOTES], price=3000, signup_visible=True)
    make_package("interno", price=100)  # Not offered.
    with scenario.acting(scenario.admin_a):
        offers = BillingService().offers(actor=scenario.admin_a)
    assert [(offer.product_code, offer.kind, offer.unit_amount, offer.trial_days) for offer in offers] == [
        ("relatorios", "addon", 3000, 0),
        ("essencial", "base_plan", 9900, 0),
    ]
    assert offers[1].included_storage_bytes == 1024 * product_packages.MB


def _person(email):
    from allauth.account.models import EmailAddress

    from skeleton.accounts.services import create_identity

    with system_context(reason="test:billing-signup-person"):
        user = create_identity(email=email, password="Fixture-only-password-2026!")  # noqa: S106
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def _signup(user, slug, code, **kwargs):
    from skeleton.tenancy import signup

    with request_context(actor=user, request_id=uuid4(), source="test:billing-signup"):
        return signup.signup_organization(user=user, name=slug.title(), slug=slug, bundle_code=code, **kwargs)


def test_the_signup_contracts_a_paid_package_without_an_invoice_in_the_free_month(scenario, settings):
    from skeleton.system.models import OrganizationBundle

    settings.SKELETON_ORGANIZATION_SIGNUP_ENABLED = True
    settings.SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON = 3
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    make_package("padrao", price=1000, is_default=True)
    essencial = make_package("essencial", price=9900, signup_visible=True)
    make_package("dolar", price=1000, currency="USD", signup_visible=True)
    ana = _person("ana@billing-signup.example.test")
    with pytest.raises(ValidationError) as terms:
        _signup(ana, "billing-signup-terms", "essencial")
    assert "accept_terms" in terms.value.error_dict
    result = _signup(ana, "billing-signup-ana", "essencial", accept_terms=True)
    assert result.invoice_id is None  # Free for the first month: nothing to pay now.
    with in_org(result.organization):
        # The chosen package, never the default one too.
        assert OrganizationBundle.objects.get(bundled_organization_id=result.organization.pk).bundle_id == essencial.pk
        subscription = engine.current_subscription()
        assert subscription.status == "trialing" and items() == [("essencial", "active", None)]
    with pytest.raises(ValidationError) as refused:
        _signup(ana, "billing-signup-usd", "dolar", accept_terms=True)
    assert codes(refused, "bundle") == ["no_price"]
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    paid = _signup(_person("bia@billing-signup.example.test"), "billing-signup-bia", "essencial", accept_terms=True)
    with in_org(paid.organization):
        assert paid.invoice_id == engine.current_subscription().invoices.get(status="open").pk


def test_the_platform_assigns_packages_with_billing_on(scenario, settings):
    settings.SKELETON_BILLING_FREE_MONTHS = 1  # Free: the add-on comes in without paying the base first.
    pro = make_package("pro", apps=[NOTES], price=19900)
    relatorios = make_package("relatorios", kind="addon", members=2, price=3000)
    sem_preco = make_package("sem-preco")

    def assign(bundle, kind="base"):
        def run(actor):
            if kind == "base":
                return product_packages.assign_bundle(actor=actor, organization_id=scenario.a.pk, bundle=bundle)
            return product_packages.assign_addon(actor=actor, organization_id=scenario.a.pk, bundle=bundle)

        return as_platform(run)

    assign(pro)
    assign(relatorios, kind="addon")
    with in_org(scenario.a):
        assert [code for code, *_ in items()] == ["pro", "relatorios"]
        assert notes_available()
    with pytest.raises(ValidationError) as refused:
        assign(sem_preco)
    assert codes(refused, "bundle") == ["no_price"]
    with in_org(scenario.a):
        assert product_packages.bundle_of(scenario.a.pk).pk == pro.pk  # Nothing changed.
