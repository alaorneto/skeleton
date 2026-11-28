"""Unit tests for stacked voucher discount calculation (#884)."""

from types import SimpleNamespace

import pytest

from skeleton.billing.engine import LineDraft
from skeleton.billing.vouchers import compute_voucher_discounts


def _line(code: str, amount: int, *, kind: str = "charge") -> LineDraft:
    price = SimpleNamespace(product=SimpleNamespace(code=code))
    return LineDraft(kind=kind, description=code, amount=amount, unit_amount=amount, price=price)


@pytest.mark.parametrize(
    ("lines", "specs", "expected"),
    [
        # Reproduction case: P1(100) + P2(100); V1 50% on P1, V2 100% on P1 -> total 100, P2 untouched.
        (
            [_line("p1", 10000), _line("p2", 10000)],
            [("V1", "percent", 5000, ["p1"]), ("V2", "percent", 10000, ["p1"])],
            [5000, 5000],
        ),
        # Second voucher has zero remaining eligible balance -> applied 0 (does not consume cycle).
        (
            [_line("p1", 10000), _line("p2", 10000)],
            [("V1", "free_cycles", 0, ["p1"]), ("V2", "percent", 5000, ["p1"])],
            [10000, 0],
        ),
        # Fixed voucher scoped to P1 never spills into P2.
        (
            [_line("p1", 10000), _line("p2", 10000)],
            [("V1", "fixed", 15000, ["p1"])],
            [10000],
        ),
        # Global 50% followed by 100% on P1 leaves P2 at 50%.
        (
            [_line("p1", 10000), _line("p2", 10000)],
            [("V1", "percent", 5000, []), ("V2", "percent", 10000, ["p1"])],
            [10000, 5000],
        ),
        # Voucher targeting missing product applies 0.
        (
            [_line("p1", 10000)],
            [("V1", "fixed", 5000, ["other"])],
            [0],
        ),
        # Odd cents rounding preserves exact aggregate percent without exceeding line balance.
        (
            [_line("p1", 1), _line("p2", 1), _line("p3", 1)],
            [("V1", "percent", 5000, []), ("V2", "percent", 10000, [])],
            [2, 1],
        ),
    ],
)
def test_compute_voucher_discounts_table(lines, specs, expected):
    assert compute_voucher_discounts(lines, specs) == expected
