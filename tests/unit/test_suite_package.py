"""The signed suite package (.sksuite), the v4 index and the agent's verification of a suite (#1148).

Packages need ``os.O_NOFOLLOW``: these tests run on Linux or macOS.
"""

import hashlib
import io
import json
import shutil
import subprocess
import zipfile
from base64 import b64encode
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("fcntl", reason="Pacotes assinados exigem os.O_NOFOLLOW (Linux ou macOS).")

from cryptography.hazmat.primitives.serialization import load_pem_private_key  # noqa: E402

from skeleton.system import packages  # noqa: E402
from skeleton.system.packages import (  # noqa: E402
    PackageError,
    build_catalog,
    build_package,
    build_suite_package,
    canonical_json,
    inspect_suite_package,
    run_command,
    validate_catalog,
    validate_suite_package,
)
from skeleton.system.suite_scaffold import build_suite_scaffold, create_suite  # noqa: E402
from tests.unit.agent_helpers import bare_service  # noqa: E402
from tests.unit.release_helpers import PUBLISHER, private_key, public_pem  # noqa: E402

pytestmark = pytest.mark.posix
SUITE_ID = "com.example.acme"
A, B, C = f"{SUITE_ID}.acme-a", f"{SUITE_ID}.acme-b", f"{SUITE_ID}.acme-c"
PACKAGES = {A: "acme_a", B: "acme_b", C: "acme_c"}


def future():
    return (datetime.now(UTC) + timedelta(days=30)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def keys(tmp_path):
    private, public = private_key(tmp_path / "publisher.key")
    pem = public_pem(public, tmp_path / "publisher.pub.pem")
    store = tmp_path / "trust.json"
    store.write_text(json.dumps({PUBLISHER: str(pem)}))
    return {"private": private, "public": public, "pem": pem, "store": store, "trust": {PUBLISHER: public}}


def generate(tmp_path, version="1.4.0"):
    scaffold = build_suite_scaffold(
        directory="acme",
        suite_id=SUITE_ID,
        publisher=PUBLISHER,
        apps=[("acme_a", A), ("acme_b", B)],
        optional_apps=[("acme_c", C)],
        version=version,
    )
    root, _files = create_suite(scaffold, tmp_path / "src")
    return root


def build_members(root, out, private):
    out.mkdir(exist_ok=True)
    return {
        app_id: build_package(root / package, root / package / "manifest.json", out / f"{package}.skapp", private)
        for app_id, package in PACKAGES.items()
    }


@pytest.fixture
def published(tmp_path, keys):
    root = generate(tmp_path)
    out = tmp_path / "dist"
    members = build_members(root, out, keys["private"])
    suite = build_suite_package(root, members, out / "acme-1.4.0.sksuite", keys["private"])
    return {"root": root, "out": out, "members": members, "suite": suite}


def index(keys, output, *artifacts, generation=1, previous=None, drop=False):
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


def test_the_suite_package_pins_every_member_by_digest(published, keys):
    verified = validate_suite_package(published["suite"], keys["trust"])
    assert verified.suite["suite_id"] == SUITE_ID and verified.manifest["version"] == "1.4.0"
    digests = {app_id: hashlib.sha256(path.read_bytes()).hexdigest() for app_id, path in published["members"].items()}
    assert {app_id: member["sha256"] for app_id, member in verified.members.items()} == digests
    assert {app_id: member["optional"] for app_id, member in verified.members.items()} == {A: False, B: False, C: True}
    assert {item["path"]: item["role"] for item in verified.manifest["files"]} == {
        "docs/README.md": "documentation",
        "icon.svg": "icon",
    }
    inspected = inspect_suite_package(published["suite"])
    assert inspected["trusted"] is False and inspected["kind"] == "suite"
    assert run_command({"operation": "inspect", "path": str(published["suite"]), "trust_store": None})["digest"] == (
        verified.digest
    )


def rewrite(path, change=None, *, resign=None, members=None):
    """A copy of a .sksuite with its manifest changed and signed again by ``resign`` (or kept)."""
    with zipfile.ZipFile(path) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(contents["manifest.json"])
    if change:
        change(manifest)
    raw = canonical_json(manifest)
    contents["manifest.json"] = raw
    if resign is not None:
        key = load_pem_private_key(resign.read_bytes(), password=None)
        contents["manifest.sig"] = b64encode(key.sign(raw))
    contents.update(members or {})
    target = path.with_name("changed.sksuite")
    target.unlink(missing_ok=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
    target.write_bytes(buffer.getvalue())
    return target


def test_a_suite_package_is_refused_when_anything_differs(published, keys, tmp_path, subtests):
    other, _ = private_key(tmp_path / "other.key")
    cases = {
        "signature of another key": dict(change=None, resign=other),
        "manifest changed without signing": dict(change=lambda m: m.update(build="x")),
        "member missing": dict(change=lambda m: m["members"].pop(), resign=keys["private"]),
        "member at another version": dict(
            change=lambda m: m["members"][0].update(version="1.4.1"), resign=keys["private"]
        ),
        "extra file": dict(resign=keys["private"], members={"docs/../evil": b"x"}),
        "icon replaced": dict(
            resign=keys["private"], members={"icon.svg": b'<svg viewBox="0 0 24 24"><script/></svg>'}
        ),
    }
    for name, options in cases.items():
        with subtests.test(name), pytest.raises(PackageError):
            validate_suite_package(rewrite(published["suite"], **options), keys["trust"])
    with subtests.test("untrusted publisher"), pytest.raises(PackageError):
        validate_suite_package(published["suite"], {"someone-else": keys["public"]})


def test_build_suite_package_refuses_members_that_do_not_match(published, keys, tmp_path, subtests):
    root, members = published["root"], published["members"]
    other, _ = private_key(tmp_path / "other.key")
    foreign = build_members(root, tmp_path / "foreign", other)
    cases = {
        "a member missing": ({A: members[A], B: members[B]}, "exactly one package per member"),
        "a member signed by another key": ({**members, A: foreign[A]}, "not signed by the suite's key"),
        "a package of another member": ({**members, A: members[B]}, "is not member"),
    }
    for number, (name, (given, message)) in enumerate(cases.items()):
        with subtests.test(name), pytest.raises(PackageError, match=message):
            build_suite_package(root, given, tmp_path / f"s{number}.sksuite", keys["private"])
        assert not (tmp_path / f"s{number}.sksuite").exists()


def test_index_with_a_suite_package_is_v4_and_without_it_v2(published, keys, tmp_path):
    out = published["out"]
    body = index(keys, tmp_path / "index.json", *published["members"].values(), published["suite"])
    assert body["catalog_version"] == 4
    (suite,) = body["suites"]
    assert suite["kind"] == "suite" and suite["artifact"] == "acme-1.4.0.sksuite"
    assert suite["members"][C] == {
        "version": "1.4.0",
        "digest": hashlib.sha256((out / "acme_c.skapp").read_bytes()).hexdigest(),
        "optional": True,
    }
    assert index(keys, tmp_path / "plain.json", *published["members"].values())["catalog_version"] == 2
    kept = index(keys, tmp_path / "next.json", generation=2, previous=tmp_path / "index.json")
    assert kept["catalog_version"] == 4 and kept["suites"] == body["suites"]


def test_a_v4_index_refuses_a_suite_whose_members_differ(published, keys, tmp_path, subtests):
    body = index(keys, tmp_path / "index.json", *published["members"].values(), published["suite"])
    raw = json.loads((tmp_path / "index.json").read_text())["catalog"]

    def resign(catalog):
        key = load_pem_private_key(keys["private"].read_bytes(), password=None)
        return {"catalog": catalog, "signature": b64encode(key.sign(canonical_json(catalog))).decode("ascii")}

    cases = {
        "member digest differs from the entry": lambda c: c["suites"][0]["members"][A].update(digest="0" * 64),
        "member not in the index": lambda c: c.update(entries=[e for e in c["entries"] if e["component_id"] != B]),
        "member at another version": lambda c: c["suites"][0]["members"][A].update(version="1.4.1"),
        "no required member": lambda c: [m.update(optional=True) for m in c["suites"][0]["members"].values()],
    }
    for name, change in cases.items():
        with subtests.test(name), pytest.raises(PackageError):
            catalog = json.loads(json.dumps(raw))
            change(catalog)
            validate_catalog(resign(catalog), keys["trust"])
    assert body["suites"]
    with subtests.test("a v3 suite beside a v4 one"), pytest.raises(PackageError, match="build-suite"):
        v3 = {key: body["suites"][0][key] for key in ("suite_id", "channel", "name", "description", "notes")}
        v3 |= {"suite_id": "com.example.old", "version": "1.4.0", "members": {A: "1.4.0"}}
        build_catalog(
            body["entries"],
            tmp_path / "mixed.json",
            keys["private"],
            publisher=PUBLISHER,
            generation=3,
            expires_at=future(),
            suites=[*body["suites"], v3],
        )


def test_the_first_signed_suite_over_a_v3_index_needs_drop_legacy_suites(published, keys, tmp_path, capsys):
    """#1193: a publisher with format 3 suites moves to format 4 with the core CLI only."""
    plain = index(keys, tmp_path / "plain.json", *published["members"].values())
    legacy = {
        "suite_id": "com.example.legacy",
        "version": "1.4.0",
        "channel": "stable",
        "name": "Acme (formato 3)",
        "description": "Suíte sem pacote assinado.",
        "notes": "",
        "members": {A: "1.4.0", B: "1.4.0"},
    }
    v3 = build_catalog(
        plain["entries"],
        tmp_path / "v3.json",
        keys["private"],
        publisher=PUBLISHER,
        generation=2,
        expires_at=future(),
        suites=[legacy],
    )
    assert validate_catalog(v3, keys["trust"])["catalog_version"] == 3
    capsys.readouterr()
    with pytest.raises(SystemExit):
        index(keys, tmp_path / "refused.json", published["suite"], generation=3, previous=v3)
    assert "--drop-legacy-suites" in capsys.readouterr().err
    assert not (tmp_path / "refused.json").exists()
    body = index(keys, tmp_path / "v4.json", published["suite"], generation=3, previous=v3, drop=True)
    assert body["catalog_version"] == 4 and [suite["suite_id"] for suite in body["suites"]] == [SUITE_ID]
    assert body["entries"] == plain["entries"]  # The previous entries, never rewritten.
    report = json.loads(capsys.readouterr().out)
    assert report["dropped_suites"] == [{"suite_id": "com.example.legacy", "version": "1.4.0", "channel": "stable"}]
    packages.main(["validate-index", str(tmp_path / "v4.json"), "--trust-store", str(keys["store"])])


def git(root, *arguments):
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *identity, *arguments], cwd=root, check=True, capture_output=True)


@pytest.fixture
def committed(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    root = generate(tmp_path)
    for arguments in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "initial"]):
        git(root, *arguments)
    return root


def test_build_suite_builds_every_member_and_the_suite_from_a_commit(committed, keys, tmp_path):
    result = run_command(
        {
            "operation": "build-suite",
            "suite_root": str(committed),
            "git_ref": "HEAD",
            "output_dir": str(tmp_path / "out"),
            "private_key": str(keys["private"]),
        }
    )
    names = sorted(path.name for path in (tmp_path / "out").iterdir())
    assert names == sorted([f"{app_id}-1.4.0.skapp" for app_id in PACKAGES] + [f"{SUITE_ID}-1.4.0.sksuite"])
    verified = validate_suite_package(result["suite"], keys["trust"])
    assert verified.manifest["build"] == result["commit"]
    for app_id, path in result["members"].items():
        assert verified.members[app_id]["sha256"] == hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_build_suite_writes_nothing_on_a_dirty_tree_or_a_failing_doctor(committed, keys, tmp_path, subtests):
    options = {
        "operation": "build-suite",
        "suite_root": str(committed),
        "git_ref": "HEAD",
        "output_dir": str(tmp_path / "out"),
        "private_key": str(keys["private"]),
    }
    manifest = committed / "acme_b" / "manifest.json"
    original = manifest.read_text(encoding="utf-8")
    with subtests.test("uncommitted change"):
        manifest.write_text(original.replace('"1.4.0"', '"1.5.0"', 1), encoding="utf-8")
        with pytest.raises(PackageError, match="uncommitted"):
            run_command(options)
        assert not (tmp_path / "out").exists()
    with subtests.test("suite-doctor problem in the commit"):
        git(committed, "commit", "-q", "-am", "diverge")
        with pytest.raises(PackageError, match="suite_version_mismatch"):
            run_command(options)
        assert not (tmp_path / "out").exists()
    with subtests.test("output inside the suite"):
        with pytest.raises(PackageError, match="outside"):
            run_command({**options, "output_dir": str(committed / "dist")})


# ------------------------------------------------------------------------------- the agent


@pytest.fixture
def agent(tmp_path, keys, published):
    """An agent with a local source serving a v4 index with the suite and its members."""
    source = tmp_path / "source-dir"
    shutil.copytree(published["out"], source)
    service = bare_service(tmp_path)
    service.config["approved_publishers"] = {PUBLISHER: str(keys["pem"])}
    service.config["catalogue_sources"] = [{"id": "local", "path": str(source / "index.json")}]
    service.publish = lambda *artifacts, generation=1: (
        index(keys, source / f"index-{generation}.json", *artifacts, generation=generation),
        shutil.copy(source / f"index-{generation}.json", source / "index.json"),
    )
    service.publish(*sorted(source.glob("*.skapp")), *source.glob("*.sksuite"))
    service.source = source
    service.check_updates()
    return service


def test_the_agent_verifies_a_signed_suite_and_its_members(agent):
    suite = agent.fetch_suite(SUITE_ID, "1.4.0", "local")
    assert suite["kind"] == "suite" and set(suite["members"]) == {A, B, C}
    for app_id in (A, B, C):
        result = agent.fetch_release(app_id, "1.4.0", "local")
        from deployment_agent.catalogue import check_suite_member

        check_suite_member(suite, result)


def test_the_agent_refuses_a_suite_with_distinct_codes(agent, keys, tmp_path, subtests):
    from deployment_agent.catalogue import check_suite_member
    from deployment_agent.storage import AgentError

    suite = agent.fetch_suite(SUITE_ID, "1.4.0", "local")
    member = agent.fetch_release(A, "1.4.0", "local")
    cases = {
        "suite_member_digest_mismatch": {**member, "digest": "0" * 64},
        "suite_member_not_declared": {**member, "manifest": {**member["manifest"], "suite": "com.example.other"}},
        "suite_member_version_mismatch": {**member, "manifest": {**member["manifest"], "version": "1.4.1"}},
        "suite_member_extra": {**member, "manifest": {**member["manifest"], "app_id": "com.example.loose"}},
    }
    for code, result in cases.items():
        with subtests.test(code), pytest.raises(AgentError) as error:
            check_suite_member(suite, result)
        assert error.value.code == code
    with subtests.test("signature invalid"):
        other, _ = private_key(tmp_path / "other.key")
        forged = rewrite(agent.source / "acme-1.4.0.sksuite", resign=other)
        with pytest.raises(AgentError) as error:
            agent.upload(forged.read_bytes())
        assert error.value.code == "package_verification_failed"
    with subtests.test("publisher not trusted"):
        agent.config["approved_publishers"] = {"someone-else": str(keys["pem"])}
        with pytest.raises(AgentError) as error:
            agent.fetch_suite(SUITE_ID, "1.4.0", "local")
        assert error.value.code in ("catalogue_verification_failed", "publisher_not_approved")


def test_a_divergent_suite_package_is_accepted_only_for_its_exact_digest(agent, keys, published):
    """#1139 for the .sksuite: a verified suite package with other bytes than the index is overridable."""
    from deployment_agent import digest_overrides
    from deployment_agent.storage import AgentError

    actor = "6f1c2b3a-4d5e-4f60-8a7b-9c0d1e2f3a4b"
    target = agent.source / "acme-1.4.0.sksuite"
    target.unlink()
    build_suite_package(published["root"], published["members"], target, keys["private"], build="rebuilt")
    found = hashlib.sha256(target.read_bytes()).hexdigest()
    with pytest.raises(AgentError) as error:
        agent.fetch_suite(SUITE_ID, "1.4.0", "local")
    assert error.value.code == "catalogue_artifact_hash_conflict"
    assert error.value.details[0]["found_digest"] == found and error.value.details[0]["overridable"] is True
    with pytest.raises(AgentError):
        agent.fetch_suite(SUITE_ID, "1.4.0", "local", accept_digest="f" * 64, actor_id=actor)
    result = agent.fetch_suite(SUITE_ID, "1.4.0", "local", accept_digest=found, actor_id=actor)
    assert result["digest"] == found and result["digest_override"]["accepted"] == found
    assert digest_overrides.lookup(agent.store, found)["actor_sysid"] == actor
