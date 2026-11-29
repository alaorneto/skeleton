"""Envelope and feed verification of native client releases (#606, #896), without the database."""

import base64
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from skeleton.system.native_clients.config import clear_config_cache, load_config
from skeleton.system.native_clients.verification import ReleaseRefused, parse_feed, verify_envelope
from skeleton.system.packaging.primitives import canonical_json

VECTOR = json.loads((Path(__file__).parents[1] / "fixtures" / "native_clients" / "vector.json").read_text("utf-8"))
NOW = datetime(2026, 11, 21, tzinfo=UTC)


def _signed_v2(*, os_name="win", channel="stable", client_id="acme-desktop", feed=None):
    key = Ed25519PrivateKey.generate()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    feed_bytes = (feed or VECTOR["feed"]).encode() if isinstance(feed or VECTOR["feed"], str) else feed
    payload = {
        "client_id": client_id,
        "channel": channel,
        "os": os_name,
        "feed_sha256": hashlib.sha256(feed_bytes).hexdigest(),
        "signed_at": "2026-11-20T00:00:00Z",
        "expires_at": "2126-11-20T00:00:00Z",
    }
    signature = base64.b64encode(key.sign(canonical_json(payload))).decode()
    return {"payload": payload, "signature": signature}, feed_bytes, {"acme": public}


def verify(
    envelope=None,
    *,
    feed=None,
    publisher="acme",
    trust=None,
    channels=("stable",),
    now=NOW,
    expected_os=None,
    allow_legacy_v1=False,
):
    return verify_envelope(
        json.dumps(envelope or VECTOR["envelope"]).encode(),
        feed=(feed or VECTOR["feed"]).encode() if isinstance(feed or VECTOR["feed"], str) else feed,
        client_id="acme-desktop",
        channels=channels,
        publisher=publisher,
        trust_store=trust or {"acme": VECTOR["public_key"]},
        now=now,
        expected_os=expected_os,
        allow_legacy_v1=allow_legacy_v1,
    )


def test_fixed_v1_vector_refused_by_default_and_accepted_with_opt_in():
    with pytest.raises(ReleaseRefused) as raised:
        verify()
    assert raised.value.code == "invalid_envelope"

    envelope = verify(allow_legacy_v1=True)
    assert envelope.channel == "stable" and envelope.feed_sha256 == VECTOR["envelope"]["payload"]["feed_sha256"]
    assert envelope.os == ""
    assert canonical_json(VECTOR["envelope"]["payload"]).decode() == VECTOR["canonical_payload"]


def test_v2_envelope_verifies_os_and_refuses_os_swap(subtests):
    envelope, feed_bytes, trust = _signed_v2(os_name="linux")
    verified = verify(envelope, feed=feed_bytes, trust=trust, expected_os="linux")
    assert verified.os == "linux" and verified.channel == "stable"

    with subtests.test("wrong_os"), pytest.raises(ReleaseRefused) as raised:
        verify(envelope, feed=feed_bytes, trust=trust, expected_os="win")
    assert raised.value.code == "wrong_os"

    bad_os_envelope, bad_feed, bad_trust = _signed_v2(os_name="../win")
    with subtests.test("invalid_os_value"), pytest.raises(ReleaseRefused) as raised:
        verify(bad_os_envelope, feed=bad_feed, trust=bad_trust, expected_os="../win")
    assert raised.value.code == "invalid_envelope"


def test_refusals_have_stable_codes(subtests):
    v2, feed_bytes, trust = _signed_v2(os_name="win")
    payload = dict(v2["payload"])
    cases = {
        "invalid_signature": {"payload": {**payload, "channel": "beta"}, "signature": v2["signature"]},
        "invalid_envelope": {"payload": payload},
    }
    for code, envelope in cases.items():
        with subtests.test(code):
            with pytest.raises(ReleaseRefused) as raised:
                verify(envelope, feed=feed_bytes, trust=trust, channels=("stable", "beta"), expected_os="win")
            assert raised.value.code == code
    with subtests.test("untrusted_publisher"), pytest.raises(ReleaseRefused) as raised:
        verify(v2, feed=feed_bytes, trust={"other": trust["acme"]}, expected_os="win")
    assert raised.value.code == "untrusted_publisher"
    with subtests.test("expired"), pytest.raises(ReleaseRefused) as raised:
        verify(v2, feed=feed_bytes, trust=trust, now=datetime(2127, 1, 1, tzinfo=UTC), expected_os="win")
    assert raised.value.code == "expired"
    with subtests.test("feed_hash_mismatch"), pytest.raises(ReleaseRefused) as raised:
        verify(v2, feed=feed_bytes + b" ", trust=trust, expected_os="win")
    assert raised.value.code == "feed_hash_mismatch"
    with subtests.test("unknown_channel"), pytest.raises(ReleaseRefused) as raised:
        verify(v2, feed=feed_bytes, trust=trust, channels=("beta",), expected_os="win")
    assert raised.value.code == "unknown_channel"


def test_config_cache_reuses_parsed_config_and_invalidates_on_change(tmp_path, monkeypatch):
    from skeleton.system.packaging import signing

    key = Ed25519PrivateKey.generate()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    trust_file = tmp_path / "trust.json"
    config_file = tmp_path / "native.json"
    trust_file.write_text(json.dumps({"acme": public}), encoding="utf-8")
    config_file.write_text(
        json.dumps(
            {
                "trust_store": "trust.json",
                "clients": {
                    "acme-desktop": {"repository": "acme/desktop", "channels": ["stable"], "publisher": "acme"}
                },
            }
        ),
        encoding="utf-8",
    )
    clear_config_cache()
    calls = 0
    real_load_trust = signing.load_trust_store

    def counting_load(path):
        nonlocal calls
        calls += 1
        return real_load_trust(path)

    monkeypatch.setattr(signing, "load_trust_store", counting_load)
    first = load_config(config_file)
    second = load_config(config_file)
    assert first is second
    assert calls == 1

    # Updating the trust store invalidates the cache on the next read.
    trust_file.write_text(json.dumps({"acme": public, "extra": public}), encoding="utf-8")
    third = load_config(config_file)
    assert third is not first and "extra" in third.trust_store
    assert calls == 2

    # Updating the config file itself also invalidates the cache.
    config_file.write_text(
        json.dumps(
            {
                "trust_store": "trust.json",
                "clients": {
                    "acme-desktop": {"repository": "acme/desktop", "channels": ["stable", "beta"], "publisher": "acme"}
                },
            }
        ),
        encoding="utf-8",
    )
    fourth = load_config(config_file)
    assert fourth.client("acme-desktop").channels == ("stable", "beta")
    assert calls == 3
    clear_config_cache()


def test_feed_lists_files_and_the_newest_semver(subtests):
    feed = parse_feed(VECTOR["feed"].encode())
    assert feed.version == "1.2.3" and [item.name for item in feed.files] == ["AcmeDesktop-1.2.3-full.nupkg"]
    asset = json.loads(VECTOR["feed"])["Assets"][0]
    two = {"Assets": [asset, {**asset, "Version": "1.10.0-beta.1", "FileName": "AcmeDesktop-1.10.0-beta.1-full.nupkg"}]}
    assert parse_feed(json.dumps(two).encode()).version == "1.10.0-beta.1"  # 1.10 > 1.2, compared as versions.
    bad = {
        "path": {**asset, "FileName": "../etc/passwd"},
        "feed name": {**asset, "FileName": "releases.win.json"},
        "hash": {**asset, "SHA256": "zz"},
        "size": {**asset, "Size": -1},
        "version": {**asset, "Version": "latest"},
    }
    for name, entry in bad.items():
        with subtests.test(name), pytest.raises(ReleaseRefused):
            parse_feed(json.dumps({"Assets": [entry]}).encode())
