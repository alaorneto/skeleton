"""The external reader of ``DocumentPolicy`` (#1445): declared in code, absent by default."""

import pytest

from skeleton.system.registry import DocumentPolicy


def test_no_reader_by_default():
    assert DocumentPolicy().external_reader is None


def test_the_reader_is_a_callable_kept_as_declared():
    def reader(record, user):
        return True

    assert DocumentPolicy(external_reader=reader).external_reader is reader


@pytest.mark.parametrize("value", [True, "reader", 1])
def test_a_reader_that_is_not_callable_is_refused(value):
    with pytest.raises(TypeError):
        DocumentPolicy(external_reader=value)
