"""The price of a contracted member or GB (#1085): the base package's extra price, in integers."""

from types import SimpleNamespace

import pytest

from skeleton.billing.engine import allowance_unit_amount, item_unit_amount


def price(*, member=None, micros=None, unit=9900):
    return SimpleNamespace(extra_member_amount=member, extra_storage_mb_micros=micros, unit_amount=unit, currency="BRL")


@pytest.mark.parametrize(
    ("micros", "expected"),
    [
        (50_000, 51),  # 1024 MB × 0,0005 = 0,512 → 0,51 (half-up to the cent)
        (500_000, 512),  # exact
        (1_464, 1),  # 1,499 cent → 1
        (1_465, 2),  # 1,500 cent → 2 (half-up)
        (0, 0),
    ],
)
def test_a_gb_is_1024_mb_at_the_mb_price_rounded_half_up(micros, expected):
    assert allowance_unit_amount(price(micros=micros), "storage") == expected


def test_a_member_is_the_extra_member_price_and_nothing_without_one():
    assert allowance_unit_amount(price(member=1500), "members") == 1500
    assert allowance_unit_amount(price(), "members") is None
    assert allowance_unit_amount(price(), "storage") is None
    assert allowance_unit_amount(price(member=1500), "") is None


def test_the_item_unit_is_the_package_price_or_the_contracted_unit():
    base = price(member=1500, micros=50_000)
    assert item_unit_amount(SimpleNamespace(allowance_metric="", price=base)) == 9900
    assert item_unit_amount(SimpleNamespace(allowance_metric="members", price=base)) == 1500
    assert item_unit_amount(SimpleNamespace(allowance_metric="storage", price=base)) == 51
    # Another base price (a base change in an estimate) replaces the item's.
    assert item_unit_amount(SimpleNamespace(allowance_metric="members", price=base), price(member=2000)) == 2000
