"""The packages page of the platform (#1035): one form for content, allowance and price.

PostgreSQL with the runtime role, through the Django client as the platform administrator. A
base package or an add-on is created and edited on /platform/packages/; editing the apps reaches
every organization with the package, a new price is a new version, a refusal comes back with
400 and the values typed, and the old /platform/bundles/ addresses redirect.
"""

from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.system import availability, product_packages
from skeleton.system.models import AppBundle
from skeleton.tenancy.context import request_context, system_context
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.closed_app_defaults, pytest.mark.needs_example_app]
PASSWORD = "Packages-Page-Password!1035"
NOTES = "example_notes"


@pytest.fixture
def setup(settings):
    settings.BILLING_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    platform, org_a = bootstrap_identity(
        email="packages-page@example.test", organization="packages-page-a", name="A", password=PASSWORD
    )
    member, org_b = bootstrap_identity(
        email="packages-page-b@example.test", organization="packages-page-b", name="B", password=PASSWORD
    )
    with system_context(reason="test:packages-page-demote"):
        member.is_staff = member.is_superuser = False
        member.save(update_fields=["is_staff", "is_superuser"])
    as_platform(platform, lambda: availability.set_app_availability(NOTES, user=platform, mode="selected", revision=0))
    return platform, org_a, member, org_b


def as_platform(user, fn):
    with request_context(actor=user, request_id=uuid4(), source="test:packages-page"):
        return fn()


def post(client, url, data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def package_data(**values):
    return {"kind": "base", "position": "0", "is_active": "on", "expected_revision": "0", **values}


def effective(organization):
    from skeleton.system.applications import application_states

    with system_context(reason="test:packages-page", organization_id=organization.pk):
        return {label for label, state in application_states().items() if state["effective"]}


def test_create_a_base_package_with_its_price_and_change_the_price(setup, settings):
    from skeleton.billing.models import Price, Product

    platform, *_ = setup
    settings.SKELETON_BILLING_ENABLED = True
    admin = support.login(platform, password=PASSWORD)
    page = admin.get(reverse("platform:packages"))
    html = page.content.decode()
    assert page.status_code == 200 and 'name="unit_amount"' in html and 'name="extra_storage_mb"' in html
    assert "Pacotes base" in html and "Add-ons" in html
    created = post(
        admin,
        reverse("platform:packages"),
        package_data(
            label="Essencial",
            code="essencial",
            description="O começo.",
            apps=[NOTES],
            included_members="5",
            included_storage_mb="1024",
            unit_amount="99,00",
            extra_member_amount="15,00",
            extra_storage_mb="0,0005",
        ),
    )
    assert created.status_code == 302, created.content.decode()[:2000]
    bundle = AppBundle.objects.get(code="essencial")
    assert created["Location"] == reverse("platform:package", kwargs={"sysid": bundle.pk})
    assert (bundle.kind, bundle.apps, bundle.included_members) == ("base", [NOTES], 5)
    assert bundle.included_storage_bytes == 1024 * product_packages.MB
    product = Product.objects.get(bundle=bundle)
    assert (product.code, product.name, product.kind) == ("essencial", "Essencial", "base_plan")
    price = Price.objects.get(product=product)
    assert (price.currency, price.unit_amount, price.extra_member_amount, price.extra_storage_mb_micros) == (
        "BRL",
        9900,
        1500,
        50_000,
    )
    listing = admin.get(reverse("platform:packages")).content.decode()
    assert "Essencial" in listing and "99,00" in listing
    detail = admin.get(reverse("platform:package", kwargs={"sysid": bundle.pk}))
    form = detail.context["form"]
    assert form.initial["unit_amount"] == "99,00" and form.initial["extra_storage_mb"] == "0,0005"
    assert form.fields["kind"].disabled and form.fields["code"].disabled
    # Saving the same terms writes no new version; a new amount is a new version and the name follows.
    bundle.refresh_from_db()
    same = package_data(
        label="Essencial Plus",
        code="ignored",
        kind="addon",
        apps=[NOTES],
        included_members="5",
        included_storage_mb="1024",
        unit_amount="99,00",
        extra_member_amount="15,00",
        extra_storage_mb="0,0005",
        expected_revision=str(bundle.revision),
    )
    url = reverse("platform:package", kwargs={"sysid": bundle.pk})
    assert post(admin, url, same).status_code == 302
    bundle.refresh_from_db()
    assert (bundle.code, bundle.kind, bundle.label) == ("essencial", "base", "Essencial Plus")
    assert Product.objects.get(bundle=bundle).name == "Essencial Plus"
    assert Price.objects.filter(product=product).count() == 1
    changed = {**same, "unit_amount": "109,00", "expected_revision": str(bundle.revision)}
    assert post(admin, url, changed).status_code == 302
    versions = list(Price.objects.filter(product=product).order_by("created_at"))
    assert [(item.unit_amount, item.is_active) for item in versions] == [(9900, False), (10900, True)]
    detail = admin.get(url)
    assert [item["price"].pk for item in detail.context["versions"]] == [versions[1].pk, versions[0].pk]
    assert "109,00" in detail.content.decode() and "99,00" in detail.content.decode()
    # A stale revision is refused, never applied.
    stale = post(admin, url, {**changed, "unit_amount": "1,00", "expected_revision": "0"})
    assert stale.status_code == 409
    assert Price.objects.get(product=product, is_active=True).unit_amount == 10900


def test_price_in_another_currency_and_deactivating_a_price(setup, settings):
    from skeleton.billing.models import Price

    platform, org_a, *_ = setup
    settings.SKELETON_BILLING_ENABLED = True
    admin = support.login(platform, password=PASSWORD)
    created = post(
        admin,
        reverse("platform:packages"),
        package_data(kind="addon", label="Relatórios", code="relatorios", addon_members="2", unit_amount="30"),
    )
    assert created.status_code == 302
    bundle = AppBundle.objects.get(code="relatorios")
    assert bundle.included_members == 2
    prices = reverse("platform:package-price", kwargs={"sysid": bundle.pk})
    # An add-on has no price above the allowance: the other currency form does not offer it.
    detail = admin.get(reverse("platform:package", kwargs={"sysid": bundle.pk}))
    assert "extra_member_amount" not in detail.context["price_form"].fields
    refused = post(admin, prices, {"currency": "XYZ", "unit_amount": "5"})
    assert refused.status_code == 400 and 'value="XYZ"' in refused.content.decode()
    assert post(admin, prices, {"currency": "usd", "unit_amount": "6.50"}).status_code == 302
    usd = Price.objects.get(product__bundle=bundle, currency="USD")
    assert (usd.unit_amount, usd.is_active) == (650, True)
    # The organizations on each version: the add-on contracted by A holds the BRL version.
    base = as_platform(platform, lambda: _base(platform))
    as_platform(platform, lambda: product_packages.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=base))
    as_platform(
        platform, lambda: product_packages.assign_addon(actor=platform, organization_id=org_a.pk, bundle=bundle)
    )
    detail = admin.get(reverse("platform:package", kwargs={"sysid": bundle.pk}))
    counts = {item["price"].currency: item["organizations"] for item in detail.context["versions"]}
    assert counts == {"BRL": 1, "USD": 0} and detail.context["counted"]
    # Deactivating asks first, then the version stops being sold.
    deactivate = reverse("platform:package-price-deactivate", kwargs={"sysid": bundle.pk, "currency": "USD"})
    confirmation = admin.get(deactivate)
    assert confirmation.status_code == 200 and "Desativar preço" in confirmation.content.decode()
    assert post(admin, deactivate, {"revision": "99"}).status_code == 302  # Stale: nothing changes.
    usd.refresh_from_db()
    assert usd.is_active
    assert post(admin, deactivate, {"revision": str(usd.revision)}).status_code == 302
    usd.refresh_from_db()
    assert not usd.is_active
    assert admin.get(deactivate).status_code == 404  # No active price left in USD.


def _base(platform):
    """A free base package, so that the organization can contract an add-on with billing on."""
    from skeleton.billing.packages import set_package_price

    bundle = product_packages.save_bundle(actor=platform, data={"code": "gratis", "kind": "base", "label": "Grátis"})
    set_package_price(actor=platform, bundle=bundle, currency="BRL", unit_amount=0)
    return bundle


def test_editing_the_apps_reaches_every_organization_with_the_package(setup):
    platform, org_a, _member, org_b = setup
    admin = support.login(platform, password=PASSWORD)
    assert (
        post(admin, reverse("platform:packages"), package_data(label="Essencial", code="essencial")).status_code == 302
    )
    bundle = AppBundle.objects.get(code="essencial")
    as_platform(
        platform, lambda: product_packages.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=bundle)
    )
    assert NOTES not in effective(org_a)
    url = reverse("platform:package", kwargs={"sysid": bundle.pk})
    data = package_data(label="Essencial", apps=[NOTES], expected_revision=str(bundle.revision))
    assert post(admin, url, data).status_code == 302
    assert NOTES in effective(org_a) and NOTES not in effective(org_b)
    listing = admin.get(reverse("platform:packages"))
    row = next(item for item in listing.context["sections"][0][2] if item["package"].pk == bundle.pk)
    assert row["organizations"] == 1 and len(row["apps"]) == 1
    bundle.refresh_from_db()
    assert post(admin, url, {**data, "apps": [], "expected_revision": str(bundle.revision)}).status_code == 302
    assert NOTES not in effective(org_a)


def test_billing_off_saves_only_the_content(setup):
    from skeleton.billing.models import Product

    platform, *_ = setup
    admin = support.login(platform, password=PASSWORD)
    page = admin.get(reverse("platform:packages")).content.decode()
    assert 'name="unit_amount"' not in page and "Preço atual" not in page and 'name="included_members"' in page
    data = package_data(label="Essencial", code="essencial", unit_amount="99", included_storage_mb="10")
    assert post(admin, reverse("platform:packages"), data).status_code == 302
    bundle = AppBundle.objects.get(code="essencial")
    assert bundle.included_storage_bytes == 10 * product_packages.MB
    assert not Product.objects.filter(bundle=bundle).exists()
    detail = admin.get(reverse("platform:package", kwargs={"sysid": bundle.pk}))
    assert "versions" not in detail.context and "Versões do preço" not in detail.content.decode()
    assert admin.post(reverse("platform:package-price", kwargs={"sysid": bundle.pk})).status_code == 403  # No CSRF.
    assert post(admin, reverse("platform:package-price", kwargs={"sysid": bundle.pk}), {}).status_code == 404


def test_refusals_come_back_on_the_form_with_400(setup, settings):
    platform, *_ = setup
    settings.SKELETON_BILLING_ENABLED = True
    admin = support.login(platform, password=PASSWORD)
    url = reverse("platform:packages")
    typed = package_data(label="Essencial", code="essencial", unit_amount="99", extra_storage_mb="0,0000001")
    refused = post(admin, url, typed)
    html = refused.content.decode()
    assert refused.status_code == 400 and "extra_storage_mb" in refused.context["form"].errors
    assert 'value="Essencial"' in html and 'value="0,0000001"' in html and 'value="99"' in html
    assert not AppBundle.objects.filter(code="essencial").exists()
    # A refusal of the service (the code taken) comes back on its field, and nothing is saved.
    assert post(admin, url, package_data(label="Essencial", code="essencial")).status_code == 302
    taken = post(admin, url, package_data(label="Outro", code="essencial", unit_amount="10"))
    assert taken.status_code == 400 and "code" in taken.context["form"].errors
    assert not AppBundle.objects.filter(label="Outro").exists()
    addon = post(admin, url, package_data(kind="addon", label="Vazio", code="vazio", is_default="on"))
    assert addon.status_code == 400 and "apps" in addon.context["form"].errors


def test_only_the_platform_reaches_the_page_and_old_addresses_redirect(setup):
    platform, _org_a, member, _org_b = setup
    other = support.login(member, password=PASSWORD)
    assert other.get(reverse("platform:packages")).status_code in (403, 404)
    assert post(other, reverse("platform:packages"), package_data(label="X", code="x")).status_code in (403, 404)
    assert not AppBundle.objects.filter(code="x").exists()
    admin = support.login(platform, password=PASSWORD)
    assert admin.post(reverse("platform:packages"), package_data(label="X", code="x")).status_code == 403  # No CSRF.
    assert post(admin, reverse("platform:packages"), package_data(label="X", code="x")).status_code == 302
    bundle = AppBundle.objects.get(code="x")
    moved = admin.get(f"/platform/bundles/{bundle.pk}/")
    assert moved.status_code == 301 and moved["Location"] == reverse("platform:package", kwargs={"sysid": bundle.pk})
    assert reverse("platform:bundles") == "/platform/bundles/"
    assert admin.get("/platform/bundles/").status_code == 301
    sidebar = admin.get(reverse("platform:packages")).content.decode()
    assert 'href="/platform/packages/" aria-current="page"' in sidebar
