"""The package form of /platform/packages/ (#1035), without the database.

Content, allowance and price on one form: MB become bytes, the add-on needs apps, users or MB,
the MB price takes up to six decimal places in millionths of the minor unit, and an add-on never
keeps a price above the allowance.
"""

from dataclasses import dataclass

from skeleton.system.product_packages import MB
from skeleton.web.platform.packages_forms import PackageForm, PackagePriceForm


@dataclass(frozen=True)
class Meter:
    code: str
    label: str
    unit_label: str


def form(data, **kwargs):
    kwargs.setdefault("billing", False)
    values = {"expected_revision": "0", "position": "0", "is_active": "on", **data}
    return PackageForm(values, **kwargs)


def test_a_base_package_without_apps_and_allowance_is_valid():
    package = form({"kind": "base", "label": "Essencial", "code": "essencial"})
    assert package.is_valid(), package.errors
    data = package.cleaned_data["package"]
    assert data["kind"] == "base" and data["apps"] == [] and data["included_members"] is None
    assert data["included_storage_bytes"] is None and package.cleaned_data["price"] is None
    # Without billing there is no price field at all.
    assert "unit_amount" not in package.fields and "currency" not in package.fields


def test_mb_become_bytes_and_each_kind_reads_its_own_allowance():
    base = form(
        {
            "kind": "base",
            "label": "Essencial",
            "code": "essencial",
            "included_members": "5",
            "included_storage_mb": "1024",
            # What the hidden add-on fields kept is not the base package's.
            "addon_members": "9",
            "addon_storage_mb": "9",
        }
    )
    assert base.is_valid(), base.errors
    assert base.cleaned_data["package"]["included_members"] == 5
    assert base.cleaned_data["package"]["included_storage_bytes"] == 1024 * MB
    addon = form(
        {"kind": "addon", "label": "Relatórios", "code": "relatorios", "addon_members": "2", "addon_storage_mb": "512"}
    )
    assert addon.is_valid(), addon.errors
    assert addon.cleaned_data["package"]["included_members"] == 2
    assert addon.cleaned_data["package"]["included_storage_bytes"] == 512 * MB


def test_an_empty_add_on_is_refused_on_the_apps():
    addon = form({"kind": "addon", "label": "Vazio", "code": "vazio", "included_members": "5"})
    assert not addon.is_valid()
    assert "apps" in addon.errors


def test_apps_are_a_choice_of_the_list_never_free_text():
    package = form({"kind": "base", "label": "Essencial", "code": "essencial", "apps": ["not-an-app"]})
    assert not package.is_valid() and "apps" in package.errors
    assert package.fields["apps"].__class__.__name__ == "MultipleChoiceField"


def test_the_base_price_with_member_and_mb_above_the_allowance():
    package = form(
        {
            "kind": "base",
            "label": "Essencial",
            "code": "essencial",
            "unit_amount": "99,00",
            "extra_member_amount": "15",
            "extra_storage_mb": "0,0005",
        },
        billing=True,
    )
    assert package.is_valid(), package.errors
    assert package.cleaned_data["price"] == {
        "currency": "BRL",
        "unit_amount": 9900,
        "extra_member_amount": 1500,
        "extra_storage_mb_micros": 50_000,
        "usage": {},
    }
    assert package.fields["currency"].disabled


def test_the_mb_price_takes_six_places_and_the_rest_needs_a_monthly_price():
    seven = form(
        {"kind": "base", "label": "E", "code": "e", "unit_amount": "99", "extra_storage_mb": "0,0000001"}, billing=True
    )
    assert not seven.is_valid() and "extra_storage_mb" in seven.errors
    lonely = form({"kind": "base", "label": "E", "code": "e", "extra_member_amount": "15"}, billing=True)
    assert not lonely.is_valid() and "unit_amount" in lonely.errors
    free = form({"kind": "base", "label": "E", "code": "e", "unit_amount": "0"}, billing=True)
    assert free.is_valid() and free.cleaned_data["price"]["unit_amount"] == 0
    negative = form({"kind": "base", "label": "E", "code": "e", "unit_amount": "-1"}, billing=True)
    assert not negative.is_valid() and "unit_amount" in negative.errors
    empty = form({"kind": "base", "label": "E", "code": "e"}, billing=True)
    assert empty.is_valid() and empty.cleaned_data["price"] is None  # No price: "Sem preço".


def test_an_add_on_keeps_only_the_monthly_price():
    addon = form(
        {
            "kind": "addon",
            "label": "Relatórios",
            "code": "relatorios",
            "addon_members": "2",
            "unit_amount": "30",
            "extra_member_amount": "15",
            "extra_storage_mb": "0,0005",
        },
        billing=True,
    )
    assert addon.is_valid(), addon.errors
    price = addon.cleaned_data["price"]
    assert price["unit_amount"] == 3000
    assert price["extra_member_amount"] is None and price["extra_storage_mb_micros"] is None


def test_usage_meters_and_an_add_on_that_bills_overage():
    meters = [Meter("acme_reports.exports", "Exportações", "exportações")]
    base = form(
        {
            "kind": "base",
            "label": "E",
            "code": "e",
            "unit_amount": "99",
            "usage-acme_reports-exports-mode": "bill",
            "usage-acme_reports-exports-included": "10",
            "usage-acme_reports-exports-unit": "5",
            "usage-acme_reports-exports-unit_amount": "2,50",
        },
        billing=True,
        meters=meters,
    )
    assert base.is_valid(), base.errors
    assert base.cleaned_data["price"]["usage"] == {
        "acme_reports.exports": {"included": 10, "overage": "bill", "unit": 5, "unit_amount": 250}
    }
    addon = form(
        {
            "kind": "addon",
            "label": "R",
            "code": "r",
            "addon_members": "1",
            "unit_amount": "30",
            "usage-acme_reports-exports-mode": "bill",
        },
        billing=True,
        meters=meters,
    )
    assert not addon.is_valid() and "usage-acme_reports-exports-mode" in addon.errors


def test_the_price_in_another_currency_needs_the_currency_and_the_amount():
    class Bundle:
        kind = "base"

    priced = PackagePriceForm(
        {"currency": "usd", "unit_amount": "19.90", "extra_storage_mb": "0.0001"}, bundle=Bundle()
    )
    assert priced.is_valid(), priced.errors
    assert priced.cleaned_data["price"]["currency"] == "USD"
    assert priced.cleaned_data["price"]["unit_amount"] == 1990
    assert priced.cleaned_data["price"]["extra_storage_mb_micros"] == 10_000
    assert not PackagePriceForm({"currency": "XXX", "unit_amount": "1"}, bundle=Bundle()).is_valid()
    assert not PackagePriceForm({"currency": "USD"}, bundle=Bundle()).is_valid()
