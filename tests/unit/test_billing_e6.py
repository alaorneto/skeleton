"""Unit tests for E6 (#887): exact Decimal JSON encoding, bps parsing, integer ceiling, return_url."""

from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError

from skeleton.billing.providers import http as provider_http
from skeleton.billing.providers.asaas import _decimal as asaas_decimal
from skeleton.billing.providers.mercadopago import _decimal as mp_decimal
from skeleton.service_api.billing import _validate_return_url
from skeleton.service_api.errors import InvalidInput
from skeleton.web.platform.billing_views import _parse_percent_bps


def test_no_float_in_billing_paths():
    root = Path(__file__).resolve().parents[2]
    files = list((root / "skeleton" / "billing").rglob("*.py")) + [
        root / "skeleton" / "web" / "platform" / "billing_views.py"
    ]
    hits = [
        f"{path.relative_to(root)}:{lineno}"
        for path in files
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "float(" in line
    ]
    assert hits == []


def test_exact_decimal_json_encoding_for_two_and_three_decimal_currencies():
    # Two-decimal currency (BRL 1234 -> 12.34) and three-decimal currency (KWD 12345 -> 12.345).
    assert asaas_decimal(1234) == Decimal("12.34")
    assert mp_decimal(1234, "BRL") == Decimal("12.34")
    assert mp_decimal(12345, "KWD") == Decimal("12.345")
    payload = provider_http.encode_json({"brl": Decimal("12.34"), "kwd": Decimal("12.345"), "tiny": Decimal("0.001")})
    assert payload == '{"brl":12.34,"kwd":12.345,"tiny":0.001}'


def test_parse_percent_bps_uses_decimal():
    assert _parse_percent_bps("12.34") == 1234
    assert _parse_percent_bps("12,35") == 1235
    assert _parse_percent_bps("19.99") == 1999
    assert _parse_percent_bps("") == 0
    with pytest.raises(ValidationError):
        _parse_percent_bps("NaN")
    with pytest.raises(ValidationError):
        _parse_percent_bps("abc")


def test_validate_return_url_allows_instance_and_own_org_hosts_only(settings, monkeypatch):
    org_a, org_b = uuid4(), uuid4()
    settings.DEBUG = False
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    settings.ALLOWED_HOSTS = ["app.example.test"]
    monkeypatch.setattr("skeleton.tenancy.site.site_of", lambda _org_id: None)
    monkeypatch.setattr(
        "skeleton.tenancy.site_domains.custom_hosts",
        lambda: {"pay.orga.example": org_a, "pay.orgb.example": org_b},
    )

    _validate_return_url("https://app.example.test/o/x/billing/", organization_id=org_a)
    _validate_return_url("https://pay.orga.example/billing/", organization_id=org_a)

    for bad in (
        "https://evil.test/",
        "https://pay.orgb.example/billing/",
        "http://app.example.test/billing/",
        "https://user@app.example.test/billing/",
        "https://app.example.test/\\evil",
        "/relative/path",
    ):
        with pytest.raises(InvalidInput):
            _validate_return_url(bad, organization_id=org_a)

    settings.DEBUG = True
    _validate_return_url("http://app.example.test/billing/", organization_id=org_a)
