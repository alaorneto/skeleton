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
from tests.unit.release_helpers import PUBLISHER, app_package, private_key, public_pem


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


def run_index(keys, tmp_path, *artifacts, output, generation, previous=None, suites=(), suite_version=None):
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
    for path in suites:
        arguments += ["--suite", str(path)]
    if suite_version:
        arguments += ["--suite-version", suite_version]
    packages.main(arguments)
    return validate_catalog(output, keys["trust"])


def suite_file(tmp_path, members=("acme_a", "acme_b"), name="suite.json", **changes):
    """A suite manifest (#1147) whose members are all required."""
    value = {
        "manifest_version": 1,
        "kind": "suite",
        "suite_id": "acme-core",
        "name": "Acme Core",
        "description": "Apps base.",
        "version": "1.4.0",
        "publisher": PUBLISHER,
        "compatibility": {"skeleton": ">=0.20.0,<1.0.0", "python": ">=3.12"},
        "members": {"required": list(members), "optional": []},
        "dependencies": {},
        "documentation_root": "docs",
    }
    path = tmp_path / name
    path.write_text(json.dumps({**value, **changes}))
    return path


def test_index_declares_a_suite_from_the_previous_entries_with_suite_version(keys, tmp_path):
    previous = signed(tmp_path / "previous.json", body(APPS, None, version=2), keys["private"])
    result = run_index(
        keys,
        tmp_path,
        output=tmp_path / "index.json",
        generation=2,
        previous=previous,
        suites=[suite_file(tmp_path)],
        suite_version="1.4.0",
    )
    assert result["catalog_version"] == 3
    assert result["suites"] == [
        {
            "suite_id": "acme-core",
            "version": "1.4.0",
            "channel": "stable",
            "name": "Acme Core",
            "description": "Apps base.",
            "notes": "",
            "members": {"acme_a": "1.4.0", "acme_b": "1.4.0"},
        }
    ]
    # The next index keeps the suite and replaces the one of the same identity.
    again = run_index(
        keys,
        tmp_path,
        output=tmp_path / "again.json",
        generation=3,
        previous=tmp_path / "index.json",
        suites=[suite_file(tmp_path, name="s2.json", description="Nova.")],
        suite_version="1.4.0",
    )
    assert [s["description"] for s in again["suites"]] == ["Nova."]
    kept = run_index(keys, tmp_path, output=tmp_path / "kept.json", generation=4, previous=tmp_path / "again.json")
    assert kept["catalog_version"] == 3 and kept["suites"] == again["suites"]


def test_index_refuses_bad_suite_files_and_missing_members(keys, tmp_path, subtests):
    previous = signed(tmp_path / "previous.json", body(APPS, None, version=2), keys["private"])
    cases = {
        "member without artifact nor entry": (suite_file(tmp_path, ("acme_a", "acme_x"), name="x.json"), "1.4.0"),
        "member at another version": (suite_file(tmp_path, ("acme_a", "acme_c"), name="c.json"), "1.4.0"),
        "suite version without members": (suite_file(tmp_path, name="n.json", version="9.9.9"), None),
        "first format": (
            tmp_path / "legacy.json",
            "1.4.0",
        ),
        "empty members": (suite_file(tmp_path, (), name="e.json"), "1.4.0"),
        "repeated members": (suite_file(tmp_path, ("acme_a", "acme_a"), name="r.json"), "1.4.0"),
        "unknown field": (suite_file(tmp_path, name="u.json", extra=True), "1.4.0"),
    }
    (tmp_path / "legacy.json").write_text(
        json.dumps({"suite_id": "acme-core", "name": "Acme", "description": "", "members": ["acme_a"]})
    )
    for number, (name, (path, version)) in enumerate(cases.items()):
        with subtests.test(name), pytest.raises(SystemExit):
            run_index(
                keys,
                tmp_path,
                output=tmp_path / f"out-{number}.json",
                generation=2,
                previous=previous,
                suites=[path],
                suite_version=version,
            )


@pytest.mark.posix
def test_index_suite_takes_the_version_its_members_share_in_the_artifacts(keys, tmp_path):
    first = app_package(tmp_path / "a", keys["private"], app_id="org.test.first", version="1.4.0")
    result = run_index(
        keys,
        tmp_path,
        first,
        output=tmp_path / "index.json",
        generation=1,
        suites=[suite_file(tmp_path, ("org.test.first",))],
    )
    assert result["suites"][0]["version"] == "1.4.0"
    assert result["suites"][0]["members"] == {"org.test.first": "1.4.0"}
