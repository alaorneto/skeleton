"""The signup with a base package, add-ons and a voucher, seeing the monthly cost (#1039).

PostgreSQL with the runtime role. With billing on, the person chooses the packages offered at
the signup, sees the summary (``skeleton.billing.quote``) and creates the organization in one
transaction: the packages, their apps, the free month, the redeemed voucher and the accepted
terms, or nothing at all. Without free months the base package and the add-ons go on one first
invoice with the voucher's discount. With billing off there are no prices, voucher or terms.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.billing import engine
from skeleton.system import product_packages
from skeleton.tenancy import signup
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.billing import make_package

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTES = "example_notes"


@pytest.fixture(autouse=True)
def clean_rate_limit():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def packages(settings):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    settings.SKELETON_ORGANIZATION_SIGNUP_ENABLED = True
    settings.SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON = 5
    settings.SKELETON_BILLING_ENABLED = True
    essencial = make_package(
        "essencial",
        members=5,
        storage_mb=1024,
        price=9900,
        extra_member=1500,
        extra_mb_micros=50_000,
        is_default=True,
        signup_visible=True,
    )
    relatorios = make_package(
        "relatorios", kind="addon", apps=[NOTES], members=2, storage_mb=512, price=3000, signup_visible=True
    )
    interno = make_package("interno", kind="addon", members=1, price=1000)  # Not offered at the signup.
    return essencial, relatorios, interno


def voucher(code="BOASVINDAS", **fields):
    from skeleton.billing.models import Voucher

    values = {"kind": "percent", "value": 2000, "duration": "repeating", "duration_cycles": 3}
    values.update(fields)
    with system_context(reason="test:signup-voucher"):
        created = Voucher(code=code, **values)
        created.save()
    return created


def person(email):
    from allauth.account.models import EmailAddress

    from skeleton.accounts.services import create_identity

    with system_context(reason="test:signup-packages-person"):
        user = create_identity(email=email, password="Fixture-only-password-2026!")  # noqa: S106
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


def do_signup(user, slug, code="essencial", **kwargs):
    with request_context(actor=user, request_id=uuid4(), source="test:signup-packages"):
        return signup.signup_organization(user=user, name=slug.title(), slug=slug, bundle_code=code, **kwargs)


def in_org(organization):
    return system_context(reason="test:signup-packages", organization_id=organization.pk)


def organizations(prefix):
    from skeleton.tenancy.models import Organization

    with system_context(reason="test:signup-packages-none"):
        return list(Organization.all_objects.filter(slug__startswith=prefix).values_list("slug", flat=True))


def redemption_count(code):
    from skeleton.billing.models import Voucher

    with system_context(reason="test:signup-voucher-count"):
        return Voucher.objects.get(code=code).redemption_count


def error_codes(error, field):
    return [item.code for item in error.value.error_dict[field]]


def items():
    subscription = engine.current_subscription()
    return sorted(
        (item.price.product.code, item.status) for item in subscription.items.select_related("price__product")
    )


def test_the_signup_contracts_the_base_package_add_ons_and_voucher_in_the_free_month(packages):
    from skeleton.system.applications import application_state
    from skeleton.tenancy.models import OrganizationSignup

    essencial, relatorios, _interno = packages
    voucher()
    ana = person("ana@signup-packages.example.test")
    result = do_signup(ana, "pkg-ana", addon_codes=["relatorios"], voucher_code="boasvindas", accept_terms=True)
    assert result.invoice_id is None  # Free month: nothing is charged now.
    organization = result.organization
    with in_org(organization):
        found = product_packages.organization_packages(organization.pk)
        assert found.base.pk == essencial.pk and [addon.pk for addon in found.addons] == [relatorios.pk]
        subscription = engine.current_subscription()
        assert subscription.status == "trialing" and not subscription.invoices.exists()
        assert items() == [("essencial", "active"), ("relatorios", "active")]
        redemption = subscription.redemptions.get()
        assert redemption.voucher.code == "BOASVINDAS" and redemption.remaining_cycles == 3
        account = engine.account()
        assert account.terms_version_accepted == engine.TERMS_VERSION and account.terms_accepted_at is not None
        engine.forget()
        assert application_state(NOTES)["effective"]  # The add-on's app is on.
    with system_context(reason="test:signup-row"):
        assert OrganizationSignup.objects.get(signup_organization=organization).bundle_code == "essencial"
    assert redemption_count("BOASVINDAS") == 1


def test_without_free_months_one_first_invoice_charges_the_packages_with_the_discount(packages, settings):
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    voucher()
    result = do_signup(
        person("bia@signup-packages.example.test"),
        "pkg-bia",
        addon_codes=["relatorios"],
        voucher_code="BOASVINDAS",
        accept_terms=True,
    )
    with in_org(result.organization):
        subscription = engine.current_subscription()
        invoice = subscription.invoices.get()
        assert result.invoice_id == invoice.pk and invoice.status == "open"
        assert subscription.status == "incomplete"
        assert sorted((line.kind, line.amount) for line in invoice.lines.all()) == [
            ("discount", -2580),
            ("subscription", 3000),
            ("subscription", 9900),
        ]
        # The epic's example: 129,00 with 20% for 3 months is 103,20 in each of the first three.
        assert (invoice.subtotal, invoice.discount_total, invoice.total) == (12900, 2580, 10320)
        assert items() == [("essencial", "pending"), ("relatorios", "pending")]
        assert subscription.redemptions.get().remaining_cycles == 2  # The first invoice used one.
        engine.settle_invoice(invoice)
        assert engine.current_subscription().status == "active"
        assert items() == [("essencial", "active"), ("relatorios", "active")]


def test_refusals_create_nothing(packages, subtests):
    voucher("VENCIDO", valid_until=timezone.now() - timedelta(days=1))
    voucher("ESGOTADO", max_redemptions=1, redemption_count=1)
    cases = [
        ("pkg-addon-hidden", {"addon_codes": ["interno"], "accept_terms": True}, "addons", None),
        ("pkg-addon-twice", {"addon_codes": ["relatorios", "relatorios"], "accept_terms": True}, "addons", None),
        ("pkg-addon-base", {"addon_codes": ["essencial"], "accept_terms": True}, "addons", None),
        ("pkg-terms", {"addon_codes": ["relatorios"]}, "accept_terms", None),
        ("pkg-unknown", {"voucher_code": "NAOEXISTE", "accept_terms": True}, "voucher", "invalid_voucher"),
        ("pkg-expired", {"voucher_code": "VENCIDO", "accept_terms": True}, "voucher", "invalid_voucher"),
        ("pkg-used-up", {"voucher_code": "ESGOTADO", "accept_terms": True}, "voucher", "invalid_voucher"),
    ]
    for slug, kwargs, field, code in cases:
        with subtests.test(slug=slug):
            with pytest.raises(ValidationError) as refused:
                do_signup(person(f"{slug}@signup-packages.example.test"), slug, **kwargs)
            assert field in refused.value.error_dict
            if code is not None:
                assert error_codes(refused, field) == [code]
            assert organizations(slug) == []
    assert redemption_count("ESGOTADO") == 1
    # The rate limit counts every attempt of the person, refused ones included.
    limited = person("limited@signup-packages.example.test")
    for attempt in range(signup.RATE_PER_HOUR):
        with pytest.raises(ValidationError):
            do_signup(limited, f"pkg-limited-{attempt}", voucher_code="NAOEXISTE", accept_terms=True)
    with pytest.raises(ValidationError) as stopped:
        do_signup(limited, "pkg-limited", accept_terms=True)
    assert stopped.value.code == "rate_limited" and organizations("pkg-limited") == []


def test_a_restricted_voucher_is_never_accepted_at_the_signup(packages):
    from skeleton.billing.models import Voucher

    dora = person("dora@signup-packages.example.test")
    first = do_signup(dora, "pkg-dora", accept_terms=True)
    voucher("SODADORA", restricted_organization=first.organization)
    with pytest.raises(ValidationError) as refused:
        do_signup(dora, "pkg-dora-2", voucher_code="SODADORA", accept_terms=True)
    assert error_codes(refused, "voucher") == ["invalid_voucher"]
    assert organizations("pkg-dora-2") == []
    with system_context(reason="test:signup-voucher-count"):
        assert Voucher.objects.get(code="SODADORA").redemption_count == 0


def test_an_add_on_without_a_price_refuses_on_the_add_ons(packages):
    make_package("sem-preco", kind="addon", members=1, signup_visible=True)
    with pytest.raises(ValidationError) as refused:
        do_signup(person("eva@signup-packages.example.test"), "pkg-eva", addon_codes=["sem-preco"], accept_terms=True)
    assert error_codes(refused, "addons") == ["no_price"]
    assert organizations("pkg-eva") == []


def test_with_billing_off_the_packages_come_without_prices_voucher_or_terms(packages, settings):
    from skeleton.system.applications import application_state

    settings.SKELETON_BILLING_ENABLED = False
    fabi = person("fabi@signup-packages.example.test")
    with pytest.raises(ValidationError) as refused:
        do_signup(fabi, "pkg-fabi-voucher", voucher_code="BOASVINDAS")
    assert error_codes(refused, "voucher") == ["invalid_voucher"]
    result = do_signup(fabi, "pkg-fabi", addon_codes=["relatorios"])
    assert result.invoice_id is None
    with in_org(result.organization):
        assert [addon.code for addon in product_packages.organization_packages(result.organization.pk).addons] == [
            "relatorios"
        ]
        assert engine.current_subscription() is None and engine.account() is None
        assert application_state(NOTES)["effective"]
    client = Client()
    client.force_login(fabi)
    page = client.get(reverse("web:organization-signup"))
    html = page.content.decode()
    assert page.status_code == 200
    assert 'name="voucher"' not in html and 'name="accept_terms"' not in html and "BRL" not in html
    assert "Franquia: 7 usuários e 1.536 MB." not in html  # Only the base package is marked first.
    assert "Franquia: 5 usuários e 1.024 MB." in html


def post(client, data):
    return client.post(
        reverse("web:organization-signup"), {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    )


def test_the_page_shows_prices_the_summary_and_errors_without_javascript(packages):
    voucher()
    gil = person("gil@signup-packages.example.test")
    client = Client(enforce_csrf_checks=True)
    client.force_login(gil)
    page = client.get(reverse("web:organization-signup"))
    html = page.content.decode()
    assert page.status_code == 200
    assert "Essencial · 99,00 BRL/mês" in html and "Relatorios · +30,00 BRL/mês" in html
    assert "5 usuários (adicional 15,00 BRL)" in html and "1.024 MB (adicional 0,0005 BRL por MB)" in html
    assert "Interno" not in html  # Not offered at the signup.
    assert page.context["summary"].monthly_total == 9900 and "<script" not in html.split("<main", 1)[-1]
    assert html.count('name="action"') == 2
    marked = {"name": "", "slug": "", "bundle": "essencial", "addons": ["relatorios"], "voucher": "boasvindas"}
    preview = post(client, {**marked, "action": "preview"})
    html = preview.content.decode()
    assert preview.status_code == 200 and organizations("pkg-gil") == []
    summary = preview.context["summary"]
    assert (summary.monthly_total, summary.discounted_total, summary.discount_months) == (12900, 10320, 3)
    assert "129,00 BRL" in html and "103,20 BRL nas 3 primeiras faturas" in html
    assert "Franquia: 7 usuários e 1.536 MB." in html and "Grátis até" in html
    assert not preview.context["form"].errors  # Unfinished fields are not errors on a preview.
    assert redemption_count("BOASVINDAS") == 0  # A preview never redeems.
    wrong = post(client, {**marked, "voucher": "ERRADO", "action": "preview"})
    assert wrong.status_code == 200 and wrong.context["form"].errors["voucher"] == ["Voucher inválido."]
    assert wrong.context["summary"].discount_amount == 0  # The summary goes on without the voucher.
    refused = post(client, {**marked, "name": "Gil", "slug": "pkg-gil", "voucher": "ERRADO", "action": "create"})
    html = refused.content.decode()
    assert refused.status_code == 400 and organizations("pkg-gil") == []
    form = refused.context["form"]
    assert form.errors["accept_terms"] and form.errors["voucher"] == ["Voucher inválido."]
    assert 'value="pkg-gil"' in html and 'value="ERRADO"' in html
    assert 'value="relatorios" id="id_addons_0" checked' in html or 'value="relatorios" checked' in html
    created = post(client, {**marked, "name": "Gil", "slug": "pkg-gil", "accept_terms": "on", "action": "create"})
    assert created.status_code == 302 and organizations("pkg-gil") == ["pkg-gil"]
    assert redemption_count("BOASVINDAS") == 1
