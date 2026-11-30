"""The reconciliation of the closing month (#1036): pure, over item windows and amounts charged.

The period is ``[i, f)`` in UTC; ``prorata(full, a, b) = money.scale(full, seconds(a, b), seconds(i, f))``.
"""

from datetime import UTC, datetime
from uuid import uuid4

from skeleton.billing.periods import add_months, cycle_basis_end, is_transition
from skeleton.billing.reconcile import ItemWindow, owed, reconcile
from skeleton.common import money

APR1 = datetime(2026, 4, 1, tzinfo=UTC)
MAY1 = datetime(2026, 5, 1, tzinfo=UTC)  # April: 30 days.
DAY = 86400


def window(full, starts_at=APR1, ends_at=None, trial_end=None):
    return ItemWindow(uuid4(), uuid4(), full, starts_at, ends_at, trial_end)


def at(day):
    return datetime(2026, 4, day, tzinfo=UTC)


def test_an_item_of_the_whole_month_already_charged_owes_nothing():
    item = window(9900)
    assert reconcile([item], {item.item_id: 9900}, start=APR1, end=MAY1) == []


def test_an_addon_from_the_tenth_owes_its_exact_share_in_seconds():
    item = window(3000, starts_at=at(10))
    [(item_id, difference, since, until)] = reconcile([item], {}, start=APR1, end=MAY1)
    # 21 of 30 days of 30.00: 21.00.
    assert (item_id, difference, since, until) == (item.item_id, money.scale(3000, 21 * DAY, 30 * DAY), at(10), MAY1)
    assert difference == 2100


def test_an_upgrade_in_the_middle_credits_the_old_package_and_charges_the_new():
    old = window(9900, ends_at=at(10))
    new = window(19900, starts_at=at(10))
    found = {
        item_id: (difference, since, until)
        for item_id, difference, since, until in reconcile([old, new], {old.item_id: 9900}, start=APR1, end=MAY1)
    }
    assert found[old.item_id] == (money.scale(9900, 9 * DAY, 30 * DAY) - 9900, at(10), MAY1)  # The unused part.
    assert found[new.item_id] == (money.scale(19900, 21 * DAY, 30 * DAY), at(10), MAY1)
    assert found[old.item_id][0] < 0 and sum(value[0] for value in found.values()) >= 0


def test_an_item_free_until_the_end_owes_nothing():
    item = window(9900, trial_end=MAY1)
    assert owed(item, start=APR1, end=MAY1) == 0
    assert reconcile([item], {}, start=APR1, end=MAY1) == []


def test_an_item_ending_at_the_period_end_owes_the_whole_month():
    item = window(3000, ends_at=MAY1)
    assert reconcile([item], {item.item_id: 3000}, start=APR1, end=MAY1) == []


def test_two_changes_in_the_same_month_never_owe_the_organization():
    basic = window(10000, ends_at=at(11))
    pro = window(20000, starts_at=at(11), ends_at=at(21))
    enterprise = window(30000, starts_at=at(21))
    found = reconcile([basic, pro, enterprise], {basic.item_id: 10000}, start=APR1, end=MAY1)
    amounts = {item_id: difference for item_id, difference, _, _ in found}
    assert amounts[pro.item_id] == money.scale(20000, 10 * DAY, 30 * DAY)
    assert amounts[enterprise.item_id] == money.scale(30000, 10 * DAY, 30 * DAY)
    assert amounts[basic.item_id] == money.scale(10000, 10 * DAY, 30 * DAY) - 10000
    assert sum(amounts.values()) >= 0


def test_a_transition_period_is_prorated_against_a_full_month():
    # The billing day moved from 20 to 5: the period 20 Jan - 5 Feb is charged 16/31 of a month.
    start, end = datetime(2027, 1, 20, tzinfo=UTC), datetime(2027, 2, 5, tzinfo=UTC)
    basis = cycle_basis_end(start, end)
    assert basis == datetime(2027, 2, 20, tzinfo=UTC) and is_transition(start, anchor_day=5)
    charged = money.scale(9900, 16 * DAY, 31 * DAY)
    item = window(9900, starts_at=datetime(2026, 11, 20, tzinfo=UTC))
    assert reconcile([item], {item.item_id: charged}, start=start, end=end, basis_end=basis) == []


def test_a_regular_period_is_its_own_basis_even_in_short_months():
    jan31, feb28 = datetime(2026, 1, 31, tzinfo=UTC), datetime(2026, 2, 28, tzinfo=UTC)
    assert cycle_basis_end(jan31, feb28) == feb28
    assert cycle_basis_end(feb28, datetime(2026, 3, 31, tzinfo=UTC)) == datetime(2026, 3, 31, tzinfo=UTC)
    assert not is_transition(feb28, anchor_day=31)
    assert cycle_basis_end(APR1, MAY1) == MAY1 == add_months(APR1, 1)
