"""Unit tests for gateway scalar field coercion (C2 / #873)."""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError
from django.db import models

from skeleton.records.services import coerce_fields


class _DummyRecord(models.Model):
    optional_text = models.CharField(max_length=50, null=True, blank=True)  # noqa: DJ001 - intentional test fixture
    required_text = models.CharField(max_length=50, null=False)
    count = models.IntegerField(null=True, blank=True)
    amount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    flag = models.BooleanField(default=False)

    class Meta:
        app_label = "sk_system"
        managed = False


def test_coerce_fields_accepts_none_for_nullable_charfield():
    values = coerce_fields(_DummyRecord, {"optional_text": None, "count": None}, user=None)
    assert values == {"optional_text": None, "count": None}


def test_coerce_fields_rejects_none_for_non_nullable_charfield():
    with pytest.raises(ValidationError):
        coerce_fields(_DummyRecord, {"required_text": None}, user=None)


@pytest.mark.parametrize("field_name", ["count", "amount"])
@pytest.mark.parametrize("raw", [True, False])
def test_coerce_fields_rejects_booleans_for_numeric_fields(field_name, raw):
    with pytest.raises(ValidationError):
        coerce_fields(_DummyRecord, {field_name: raw}, user=None)


def test_coerce_fields_accepts_valid_integers_and_booleans():
    values = coerce_fields(_DummyRecord, {"count": 7, "flag": True}, user=None)
    assert values == {"count": 7, "flag": True}
