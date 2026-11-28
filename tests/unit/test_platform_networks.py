"""Unit tests for platform token network allowlist (C3 / #874)."""

from __future__ import annotations

import pytest

from skeleton.integrations.tokens.platform import address_allowed


@pytest.mark.parametrize(
    ("address", "networks", "expected"),
    [
        ("10.0.0.5", ["10.0.0.0/8"], True),
        ("192.168.1.5", ["10.0.0.0/8"], False),
        ("::ffff:10.0.0.5", ["10.0.0.0/8"], True),
        ("::ffff:192.168.1.5", ["10.0.0.0/8"], False),
        ("2001:db8::1", ["2001:db8::/32"], True),
        ("2001:db8::1", ["10.0.0.0/8"], False),
        ("not-an-ip", ["10.0.0.0/8"], False),
        ("10.0.0.5", [], True),
    ],
)
def test_address_allowed_handles_ipv4_ipv6_and_mapped(address, networks, expected):
    assert address_allowed(address, networks) is expected
