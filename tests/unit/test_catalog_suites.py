"""Suites declared by the publisher in the signed index (#1088)."""

import json
from base64 import b64encode
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from skeleton.system import packages
from skeleton.system.packages import PackageError, build_catalog, canonical_json, validate_catalog
from skeleton.system.packaging.catalog import _catalog
from tests.unit.release_helpers import PUBLISHER, private_key, public_pem


def future(days=30):
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def entry(component_id, version="1.4.0", *, kind="app", channel="stable"):
    return {
        "component_id": component_id,
        "kind": kind,
        "version": version,
        "channel": channel,
        "compatibility": {"skeleton": ">=0.3.0,<1.0.0", "python": ">=3.12,<3.15", "django": ">=5.2,<7"},
        "artifact": f"v{version}/{component_id}-{version}.skapp",
        "digest": "a" * 64,
        "signature": "A" * 86 + "==",
        "publisher": PUBLISHER,
        "notes": "",
        "migrations": {"leaves": [], "from_versions": ">=0.0.0"},
        "dependencies": {},
        "conflicts": {},
    }


def suite(members=None, **changes):
    value = {
        "suite_id": "acme-core",
        "version": "1.4.0",
        "channel": "stable",
        "name": "Acme Core",
        "description": "Apps base da Acme.",
        "notes": "",
        "members": members or {"acme_a": "1.4.0", "acme_b": "1.4.0"},
    }
    return {**value, **changes}


def body(entries, suites=None, version=3):
    value = {
        "catalog_version": version,
        "publisher": PUBLISHER,
        "generation": 1,
        "expires_at": "2099-01-01T00:00:00+00:00",
        "entries": entries,
    }
    if suites is not None:
        value["suites"] = suites
    return value


APPS = [entry("acme_a"), entry("acme_b"), entry("acme_c", "1.3.0")]


@pytest.fixture
def keys(tmp_path):
    private, public = private_key(tmp_path / "publisher.pem")
    public_pem(public, tmp_path / "publisher.pub.pem")
    store = tmp_path / "trust.json"
    store.write_text(json.dumps({PUBLISHER: "publisher.pub.pem"}))
    return {"private": private, "store": store, "trust": packages.load_trust_store(store)}


def test_a_v3_catalog_declares_suites_of_its_own_app_releases():
    assert _catalog(body(APPS, [suite()]))["suites"][0]["members"] == {"acme_a": "1.4.0", "acme_b": "1.4.0"}
    assert _catalog(body(APPS, []))["suites"] == []


def test_invalid_suites_are_refused(subtests):
    cases = {
        "member not in the catalog": body(APPS, [suite({"acme_x": "1.4.0"})]),
        "member at another version": body(APPS, [suite({"acme_c": "1.4.0"})]),
        "member of another channel": body(APPS, [suite(channel="beta")]),
        "member that is the core": body(
            [*APPS, entry("django-skeleton", "1.4.0", kind="core")], [suite({"django-skeleton": "1.4.0"})]
        ),
        "id of a component": body(APPS, [suite(suite_id="acme_a")]),
        "id of the core": body(APPS, [suite(suite_id="django-skeleton")]),
        "repeated identity": body(APPS, [suite(), suite()]),
        "no member": body(APPS, [{**suite(), "members": {}}]),
        "unknown field": body(APPS, [{**suite(), "extra": 1}]),
        "missing field": body(APPS, [{k: v for k, v in suite().items() if k != "notes"}]),
        "version not normalized": body(APPS, [suite(version="1.4")]),
        "name too long": body(APPS, [suite(name="x" * 201)]),
        "description too long": body(APPS, [suite(description="x" * 2001)]),
        "suites in v2": body(APPS, [suite()], version=2),
        "suites in v1": body(
            [{k: v for k, v in e.items() if k not in ("dependencies", "conflicts")} for e in APPS], [], 1
        ),
        "v3 without suites": body(APPS, None),
        "suites not a list": body(APPS, {"acme-core": suite()}),
    }
    for name, value in cases.items():
        with subtests.test(name), pytest.raises(PackageError):
            _catalog(value)


def test_member_and_suite_limits():
    many = [entry(f"acme_{n}") for n in range(65)]
    with pytest.raises(PackageError):
        _catalog(body(many, [suite({e["component_id"]: "1.4.0" for e in many})]))
    assert _catalog(body(many, [suite({e["component_id"]: "1.4.0" for e in many[:64]})]))
    with pytest.raises(PackageError):
        _catalog(body(APPS, [suite(suite_id=f"suite-{n}") for n in range(257)]))


def test_build_catalog_is_v2_without_suites_and_v3_with_them(keys, tmp_path):
    plain = build_catalog(
        APPS, tmp_path / "plain.json", keys["private"], publisher=PUBLISHER, generation=1, expires_at=future()
    )
    envelope = json.loads(plain.read_text())
    assert envelope["catalog"]["catalog_version"] == 2 and "suites" not in envelope["catalog"]
    assert validate_catalog(plain, keys["trust"])["suites"] == []
    with_suite = build_catalog(
        APPS,
        tmp_path / "suite.json",
        keys["private"],
        publisher=PUBLISHER,
        generation=1,
        expires_at=future(),
        suites=[suite()],
    )
    verified = validate_catalog(with_suite, keys["trust"])
    assert verified["catalog_version"] == 3 and verified["suites"] == [suite()]
    assert validate_catalog(with_suite, keys["trust"], channels=["beta"])["suites"] == []


def test_the_signature_covers_the_suites(keys, tmp_path):
    path = build_catalog(
        APPS,
        tmp_path / "i.json",
        keys["private"],
        publisher=PUBLISHER,
        generation=1,
        expires_at=future(),
        suites=[suite()],
    )
    envelope = json.loads(path.read_text())
    envelope["catalog"]["suites"][0]["members"]["acme_b"] = "1.4.0"
    envelope["catalog"]["suites"][0]["name"] = "Another"
    with pytest.raises(PackageError):
        validate_catalog(envelope, keys["trust"])


def signed(path, catalog, private):
    key = load_pem_private_key(Path(private).read_bytes(), password=None)
    signature = b64encode(key.sign(canonical_json(catalog))).decode("ascii")
    Path(path).write_bytes(canonical_json({"catalog": catalog, "signature": signature}))
    return Path(path)


def run_index(keys, tmp_path, *artifacts, output, generation, previous=None, drop=False):
    arguments = [
        "index",
        *map(str, artifacts),
        "--output",
        str(output),
        "--private-key",
        str(keys["private"]),
        "--trust-store",
        str(keys["store"]),
        "--publisher",
        PUBLISHER,
        "--expires-at",
        future(),
        "--generation",
        str(generation),
    ]
    if previous:
        arguments += ["--previous", str(previous)]
    if drop:
        arguments.append("--drop-legacy-suites")
    packages.main(arguments)
    return validate_catalog(output, keys["trust"])


def test_a_v3_index_is_still_republished_as_v3(keys, tmp_path):
    """v3 suites (#1088) stay readable and are kept by the next index; new suites are v4 (#1148)."""
    previous = signed(tmp_path / "previous.json", body(APPS, [suite()]), keys["private"])
    kept = run_index(keys, tmp_path, output=tmp_path / "kept.json", generation=2, previous=previous)
    assert kept["catalog_version"] == 3 and kept["suites"] == [suite()]


def test_the_index_no_longer_reads_suite_json(keys, tmp_path):
    previous = signed(tmp_path / "previous.json", body(APPS, None, version=2), keys["private"])
    with pytest.raises(SystemExit):
        packages.main(["index", "--suite", str(tmp_path / "suite.json"), "--previous", str(previous)])


def test_drop_legacy_suites_leaves_the_v3_suites_out_and_keeps_every_entry(keys, tmp_path, capsys):
    """#1193: the members stay as apps; the output names each suite left out."""
    other = suite(suite_id="acme-beta", channel="beta", members={"acme_c": "1.3.0"})
    previous = signed(
        tmp_path / "previous.json",
        body([*APPS, entry("acme_c", "1.3.0", channel="beta")], [suite(), other]),
        keys["private"],
    )
    capsys.readouterr()
    dropped = run_index(keys, tmp_path, output=tmp_path / "v2.json", generation=2, previous=previous, drop=True)
    assert dropped["catalog_version"] == 2 and not dropped.get("suites")
    written = json.loads((tmp_path / "v2.json").read_text())["catalog"]
    assert written["entries"] == [*APPS, entry("acme_c", "1.3.0", channel="beta")]  # Every channel kept.
    report = json.loads(capsys.readouterr().out)
    assert report["dropped_suites"] == [
        {"suite_id": "acme-core", "version": "1.4.0", "channel": "stable"},
        {"suite_id": "acme-beta", "version": "1.4.0", "channel": "beta"},
    ]


def test_drop_legacy_suites_still_verifies_the_previous_index(keys, tmp_path, capsys):
    previous = signed(tmp_path / "previous.json", body(APPS, [suite()]), keys["private"])
    envelope = json.loads(previous.read_text())
    envelope["catalog"]["suites"][0]["name"] = "Another"
    previous.write_text(json.dumps(envelope))
    with pytest.raises(SystemExit):
        run_index(keys, tmp_path, output=tmp_path / "out.json", generation=2, previous=previous, drop=True)
    assert "signature" in capsys.readouterr().err.lower()
    assert not (tmp_path / "out.json").exists()
