"""S3 endpoint validation and client timeouts of storage locations (#903), without a database."""

import socket
import sys
import types

import pytest

from skeleton.files import locations


@pytest.mark.parametrize(
    ("host", "internal"),
    [
        ("10.0.0.1", True),
        ("192.168.1.10", True),
        ("127.0.0.1", True),
        ("169.254.169.254", True),
        ("::1", True),
        ("fe80::1", True),
        ("::ffff:10.0.0.1", True),
        ("100.64.0.1", True),  # CGNAT
        ("64:ff9b::a00:1", True),  # NAT64
        ("2002:a00:1::1", True),  # 6to4
        ("8.8.8.8", False),
        ("2001:4860:4860::8888", False),
    ],
)
def test_literal_addresses(host, internal):
    assert locations.endpoint_is_internal(host, 443) is internal


def test_a_name_with_one_internal_record_is_internal(monkeypatch):
    records = [(socket.AF_INET, 0, 0, "", ("8.8.8.8", 443)), (socket.AF_INET, 0, 0, "", ("10.1.2.3", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: records)
    assert locations.endpoint_is_internal("s3.example.test", 443)


def test_an_unresolvable_name_is_left_to_the_connection_test(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror("no such name")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert not locations.endpoint_is_internal("missing.example.test", 443)


def test_the_s3_client_is_built_with_short_timeouts(monkeypatch):
    built = {}

    class FakeS3Storage:
        def __init__(self, **options):
            built.update(options)

    class FakeConfig:
        def __init__(self, **options):
            self.options = options

    for name in ("storages", "storages.backends", "botocore"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "storages.backends.s3", types.SimpleNamespace(S3Storage=FakeS3Storage))
    monkeypatch.setitem(sys.modules, "botocore.config", types.SimpleNamespace(Config=FakeConfig))
    location = types.SimpleNamespace(
        backend="s3",
        bucket_name="b",
        region_name="",
        endpoint_url="https://s3.example.test",
        key_prefix="",
        addressing_style="auto",
        access_key_id="",
    )
    locations.build_storage(location)
    options = built["client_config"].options
    assert options["connect_timeout"] == options["read_timeout"] == locations.S3_TIMEOUT == 10
