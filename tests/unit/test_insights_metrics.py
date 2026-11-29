"""Unit tests for insights metric prefix/code validation (#908)."""

from __future__ import annotations

import pytest

from skeleton.insights import collect


@pytest.mark.parametrize("prefix", sorted(collect.RESERVED_METRIC_PREFIXES))
def test_register_instance_metric_rejects_reserved_prefixes(prefix):
    with pytest.raises(ValueError, match="Reserved metric prefix"):
        collect.register_instance_metric(prefix, lambda org_id: {"count": 1})


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "billing.x",
        "Acme",
        "1acme",
        "a" * 65,
        "acme-app",
    ],
)
def test_register_instance_metric_rejects_invalid_prefixes(prefix):
    with pytest.raises(ValueError, match="Invalid metric prefix"):
        collect.register_instance_metric(prefix, lambda org_id: {"count": 1})


def test_metric_code_validation_bounds_length_and_charset():
    assert collect._metric_code("acme", "widgets") == "acme.widgets"
    assert collect._metric_code("acme", "acme.widgets_2") == "acme.widgets_2"
    assert len(collect._metric_code("acme", "x" * 115)) == 120

    for bad in ("", "x" * 116, "BAD", "has space", "bad-dash", "bad/slash"):
        with pytest.raises(ValueError):
            collect._metric_code("acme", bad)

    assert not collect._is_valid_app_metric_code("billing.mrr")
    assert not collect._is_valid_app_metric_code("organizations.active")
    assert not collect._is_valid_app_metric_code("a" * 121)
    assert collect._is_valid_app_metric_code("acme.widgets")
