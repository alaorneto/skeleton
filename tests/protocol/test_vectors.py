"""Fixed format vectors read by the protocol library (#1152).

The vectors in ``vectors/`` are bytes a released core published (``make_vectors.py``). The agent
of a major reads the packages and indexes of every later release of that major, so the library
must keep reading these exact bytes, with the envelope and with the core's contract alike.
"""

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from skeleton_protocol.catalog import validate_catalog
from skeleton_protocol.contract import ENVELOPE
from skeleton_protocol.deployment import load_deployment_document
from skeleton_protocol.envelope import validate_envelope
from skeleton_protocol.errors import PackageError

VECTORS = Path(__file__).resolve().parent / "vectors"
PUBLISHER = "fixture-publisher"
NOW = datetime(2030, 1, 1, tzinfo=UTC)
packages_need_posix = pytest.mark.skipif(
    not hasattr(os, "O_NOFOLLOW"), reason="Pacotes assinados exigem os.O_NOFOLLOW (Linux ou macOS)."
)


def trust():
    return {PUBLISHER: load_pem_public_key((VECTORS / "publisher.pub.pem").read_bytes())}


def core_contract():
    from skeleton.system.packaging.contract import CORE

    return CORE


def test_the_vectors_are_the_bytes_that_were_published():
    digests = json.loads((VECTORS / "digests.json").read_text(encoding="utf-8"))
    assert set(digests) == {
        "app.skapp",
        "core.skapp",
        "release.skapp",
        "index-v2.json",
        "index-v3.json",
        "index-v4.json",
        "deployment-1.0.json",
    }
    for name, digest in digests.items():
        assert hashlib.sha256((VECTORS / name).read_bytes()).hexdigest() == digest, name


@pytest.mark.parametrize(("name", "version", "suites"), [("index-v2", 2, 0), ("index-v3", 3, 1), ("index-v4", 4, 1)])
def test_every_index_version_is_verified(name, version, suites):
    catalog = validate_catalog(VECTORS / f"{name}.json", trust(), now=NOW)
    assert (catalog["catalog_version"], catalog["generation"], len(catalog["entries"]), len(catalog["suites"])) == (
        version,
        7,
        2,
        suites,
    )


def test_an_index_with_a_broken_signature_or_an_unknown_publisher_is_refused(tmp_path, subtests):
    envelope = json.loads((VECTORS / "index-v4.json").read_bytes())
    envelope["catalog"]["generation"] = 8
    with subtests.test("signature"), pytest.raises(PackageError, match="Invalid release signature"):
        validate_catalog(envelope, trust(), now=NOW)
    with subtests.test("publisher"), pytest.raises(PackageError, match="Publisher is not trusted"):
        validate_catalog(VECTORS / "index-v4.json", {"someone-else": trust()[PUBLISHER]}, now=NOW)
    with subtests.test("expired"), pytest.raises(PackageError, match="expired"):
        validate_catalog(VECTORS / "index-v4.json", trust(), now=datetime(2100, 1, 1, tzinfo=UTC))


def test_the_deployment_document_of_protocol_1_0_is_read():
    document = load_deployment_document((VECTORS / "deployment-1.0.json").read_bytes())
    assert document["protocol"] == "1.0"
    assert list(document["phases"]) == ["pre_migrate", "migrate", "post_migrate", "runtime_checks"]


@packages_need_posix
@pytest.mark.parametrize("name", ["app.skapp", "core.skapp"])
def test_packages_verify_the_same_with_the_envelope_and_the_core(name):
    from skeleton_protocol.archive import validate_package

    envelope = validate_package(VECTORS / name, trust(), contract=ENVELOPE)
    core = validate_package(VECTORS / name, trust(), contract=core_contract())
    assert envelope.manifest == core.manifest
    assert envelope.digest == core.digest == json.loads((VECTORS / "digests.json").read_text())[name]


@packages_need_posix
def test_the_release_package_is_verified_with_its_core():
    from skeleton_protocol.release import package_kind, read_release_member, validate_release

    release = validate_release(VECTORS / "release.skapp", trust(), contract=ENVELOPE)
    assert package_kind(VECTORS / "release.skapp") == "release"
    assert (release.manifest["version"], release.core_manifest["kind"]) == ("0.19.1", "core")
    core = read_release_member(release, release.manifest["core"]["path"])
    assert hashlib.sha256(core).hexdigest() == release.core_digest


@packages_need_posix
def test_tampered_or_untrusted_packages_are_refused_with_the_same_errors(tmp_path, subtests):
    from skeleton_protocol.archive import validate_package
    from tests.unit.release_helpers import read_archive, write_archive

    broken = tmp_path / "broken.skapp"

    members = read_archive(VECTORS / "app.skapp")
    signature = members["manifest.sig"]
    flipped = signature[:10] + (b"B" if signature[10:11] != b"B" else b"C") + signature[11:]
    write_archive(broken, {**members, "manifest.sig": flipped})
    for contract in (ENVELOPE, core_contract()):
        with subtests.test("signature", contract=contract.name), pytest.raises(PackageError, match="signature"):
            validate_package(broken, trust(), contract=contract)
        with (
            subtests.test("publisher", contract=contract.name),
            pytest.raises(PackageError, match="Publisher is not trusted"),
        ):
            validate_package(VECTORS / "app.skapp", {"someone-else": trust()[PUBLISHER]}, contract=contract)


def test_the_envelope_keeps_fields_it_does_not_know_and_the_core_refuses_them():
    """Tolerance within a major: an unknown field passes the envelope and is left to the release."""
    manifest = json.loads(_member(VECTORS / "app.skapp", "manifest.json"))
    extended = {**manifest, "future_field": {"anything": 1}}
    assert validate_envelope(extended)["future_field"] == {"anything": 1}
    with pytest.raises(PackageError, match="field"):
        core_contract().manifest(extended)


def test_the_envelope_refuses_what_is_out_of_its_schema(subtests):
    manifest = json.loads(_member(VECTORS / "app.skapp", "manifest.json"))
    cases = {
        "missing version": {k: v for k, v in manifest.items() if k != "version"},
        "bad publisher": {**manifest, "publisher": "Not A Stable Id"},
        "unknown kind": {**manifest, "kind": "plugin"},
        "bad lifecycle": {**manifest, "lifecycle": {"data_retention": "drop", "maintenance": True, "backup": True}},
        "foreign file root": {**manifest, "files": [{**manifest["files"][0], "path": "etc/passwd"}]},
        "reserved label": {**manifest, "app_label": "sk_core"},
    }
    for name, value in cases.items():
        with subtests.test(name), pytest.raises(PackageError):
            validate_envelope(value)


def _member(path, name):
    import zipfile

    with zipfile.ZipFile(path) as archive:
        return archive.read(name)
