"""``isolated_slots()`` of the slot contract kit (#1054): every registry comes back, even when the test fails."""

import pytest

from skeleton.system import slots
from skeleton.system.slots import Slot, SlotContribution, contribute, declare_slot, get_contribution, get_slot
from skeleton.testing import registries
from skeleton.testing.slots import SLOT_CONTRACT_STEPS, SlotContractError, isolated_slots

SLOT = Slot("sk_flows.kit_highlights", "sk_flows", "highlight", ("customer_id",), "Destaques")
CONTRIBUTION = SlotContribution(SLOT.name, "sk_jobs.kit_card", "sk_jobs", "Cartão", context=lambda **kwargs: None)


def test_the_registries_come_back_even_when_the_block_fails():
    originals = (slots._slots, slots._contributions, slots._warned)
    before = (dict(slots._slots), dict(slots._contributions), set(slots._warned))
    with pytest.raises(RuntimeError), isolated_slots():
        declare_slot(SLOT)
        contribute(CONTRIBUTION)
        slots._warned.add(CONTRIBUTION.name)
        raise RuntimeError("the test failed")
    assert (slots._slots, slots._contributions, slots._warned) == originals
    assert all(
        current is original
        for current, original in zip(originals, (slots._slots, slots._contributions, slots._warned), strict=True)
    )
    assert (dict(slots._slots), dict(slots._contributions), set(slots._warned)) == before
    assert get_slot(SLOT.name) is None and get_contribution(CONTRIBUTION.name) is None


def test_the_block_starts_as_a_copy_or_empty():
    with isolated_slots(keep_existing=False):
        declare_slot(SLOT)
        contribute(CONTRIBUTION)
        with isolated_slots():
            assert get_slot(SLOT.name) is SLOT and get_contribution(CONTRIBUTION.name) is CONTRIBUTION
            slots.uncontribute(CONTRIBUTION.name)
            slots.unregister_slot(SLOT.name)
            assert get_slot(SLOT.name) is None
        assert get_slot(SLOT.name) is SLOT and get_contribution(CONTRIBUTION.name) is CONTRIBUTION
        with isolated_slots(keep_existing=False):
            assert slots.declared_slots() == () and slots.contributions() == ()
    assert get_slot(SLOT.name) is None


def test_registries_reexports_it_and_the_error_names_its_step():
    assert registries.isolated_slots is isolated_slots and "isolated_slots" in registries.__all__
    assert list(SLOT_CONTRACT_STEPS) == list(range(8))
    error = SlotContractError("crm.loyalty", 2, "denied_actor sees it.")
    assert isinstance(error, AssertionError) and error.step == 2 and error.contribution == "crm.loyalty"
    assert str(error) == f"Slot contract of crm.loyalty, step 2 ({SLOT_CONTRACT_STEPS[2]}): denied_actor sees it."
