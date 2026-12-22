"""How the organization's screens write prices and space (#1489)."""

import pytest
from django.utils import translation

from skeleton.web.templatetags.billing import price, price_gb, space

GIB = 1024**3


@pytest.fixture(autouse=True)
def portuguese():
    with translation.override("pt-br"):
        yield


@pytest.mark.parametrize(
    ("amount", "currency", "text"),
    [
        (29900, "BRL", "R$ 299,00"),
        (0, "BRL", "R$ 0,00"),
        (500, "USD", "US$ 5,00"),
        (-3190, "BRL", "−R$ 31,90"),
        (700, "CHF", "7,00 CHF"),
    ],
)
def test_a_price_has_the_symbol_people_read(amount, currency, text):
    assert price(amount, currency) == text


def test_the_storage_price_is_per_gb_and_never_rounds_to_nothing():
    assert price_gb(50_000, "BRL") == "R$ 0,51"
    assert price_gb(0, "BRL") == "R$ 0,00"
    assert price_gb(10, "BRL") != "R$ 0,00"


@pytest.mark.parametrize(
    ("value", "text"),
    [(5 * GIB, "5 GB"), (int(2.1 * GIB), "2,1 GB"), (GIB // 2, "512 MB"), (0, "0 MB"), (None, None), (1, "1 MB")],
)
def test_space_is_read_like_a_disk(value, text):
    assert space(value) == text
