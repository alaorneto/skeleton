"""Members and MB above the allowance (#1037): the peak of the daily excess and the MB price, without a database."""

from skeleton.billing.extras import MB, peak_of, storage_amount


def test_the_peak_is_the_largest_daily_excess_of_each_kind_on_any_day():
    rows = [
        (8, 7, 1000 * MB, 1536 * MB),  # Day 1: 1 member over, no MB over.
        (9, 7, 2048 * MB, 1536 * MB),  # Day 2: 2 members and 512 MB over.
        (6, 7, 2100 * MB, 2048 * MB),  # Day 3: an add-on raised the allowance; 52 MB over.
    ]
    assert peak_of(rows) == (2, 512 * MB)
    # The members peak on one day and the storage on another.
    assert peak_of([(10, 7, 0, 1024), (7, 7, 5000, 1024)]) == (3, 3976)


def test_an_allowance_null_exceeds_nothing():
    assert peak_of([(50, None, 10**12, None)]) == (0, 0)
    assert peak_of([(50, None, 10, 5), (3, 2, 10, None)]) == (1, 5)
    assert peak_of([]) == (0, 0)


def test_the_mb_are_rounded_up_and_priced_half_up_in_millionths():
    assert storage_amount(512 * MB, 50_000) == (512, 26)  # 512 × 0,0005 = 0,256 → 0,26.
    assert storage_amount(1, 50_000) == (1, 0)  # One byte over is one MB, 0,0005 rounds to 0.
    assert storage_amount(MB, 1) == (1, 0)  # 1 MB × 1 millionth: no line.
    assert storage_amount(MB + 1, 1_000_000) == (2, 2)  # Two MB at one cent each.
    assert storage_amount(0, 1_000_000) == (0, 0)
