"""Write the fixed format vectors of the protocol library (#1152); run once, then commit them.

    python -m tests.protocol.make_vectors   (on Linux or macOS: packages need os.O_NOFOLLOW)

The vectors are bytes that a released core published: once committed they never change. A
change to the library that stops reading them breaks the agents of the same major, so the tests
in this directory read them with every version of the library. Keys come from fixed seeds:
the private key is never written, and ``publisher.pub.pem`` is all the tests need.
"""

import json
import shutil
import tempfile
from base64 import b64encode
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from skeleton.system.packages import canonical_json
from tests.unit import release_helpers

HERE = Path(__file__).resolve().parent / "vectors"
PUBLISHER = release_helpers.PUBLISHER
SEED = bytes(range(32))  # A test-only seed: these keys sign nothing but these vectors.
EXPIRES = "2099-01-01T00:00:00+00:00"


def key():
    return Ed25519PrivateKey.from_private_bytes(SEED)


def write_private(path):
    path.write_bytes(
        key().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return path


def index(entries, *, version, suites=None):
    catalog = {
        "catalog_version": version,
        "publisher": PUBLISHER,
        "generation": 7,
        "expires_at": EXPIRES,
        "entries": entries,
    }
    if suites is not None:
        catalog["suites"] = suites
    signature = b64encode(key().sign(canonical_json(catalog))).decode("ascii")
    return canonical_json({"catalog": catalog, "signature": signature})


def entry(component_id, version, *, kind="app", digest="a" * 64):
    return {
        "component_id": component_id,
        "kind": kind,
        "version": version,
        "channel": "stable",
        "compatibility": {"skeleton": ">=0.1.0,<1.0.0", "python": ">=3.12,<3.15", "django": ">=6.1,<6.2"},
        "artifact": f"v{version}/{component_id}-{version}.skapp",
        "digest": digest,
        "signature": "A" * 86 + "==",
        "publisher": PUBLISHER,
        "notes": "",
        "migrations": {"leaves": [], "from_versions": ">=0.0.0"},
        "dependencies": {},
        "conflicts": {},
    }


def main():
    HERE.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        private = write_private(work / "publisher.pem")
        release_helpers.public_pem(key().public_key(), HERE / "publisher.pub.pem")
        app = release_helpers.app_package(work, private, app_id="org.vector.demo", version="1.2.0")
        shutil.copyfile(app, HERE / "app.skapp")
        (work / "release").mkdir()
        inputs = release_helpers.release_inputs(work / "release", "0.19.1")
        (work / "core").mkdir()
        core = release_helpers.core_package(work / "core", private, "0.19.1")
        release = release_helpers.build_release(
            core,
            work / "release.skapp",
            private,
            targets=inputs["targets"],
            agent_wheel=inputs["agent"],
        )
        shutil.copyfile(core, HERE / "core.skapp")
        shutil.copyfile(release, HERE / "release.skapp")
    apps = [entry("acme_a", "1.4.0"), entry("acme_b", "1.4.0", digest="b" * 64)]
    (HERE / "index-v2.json").write_bytes(index(apps, version=2))
    v3_suite = {
        "suite_id": "acme-core",
        "version": "1.4.0",
        "channel": "stable",
        "name": "Acme Core",
        "description": "Apps base.",
        "notes": "",
        "members": {"acme_a": "1.4.0", "acme_b": "1.4.0"},
    }
    (HERE / "index-v3.json").write_bytes(index(apps, version=3, suites=[v3_suite]))
    v4_suite = {
        "suite_id": "acme-core",
        "kind": "suite",
        "version": "1.4.0",
        "channel": "stable",
        "name": "Acme Core",
        "description": "Apps base.",
        "notes": "",
        "compatibility": {"skeleton": ">=0.20.0,<1.0.0", "python": ">=3.12,<3.15"},
        "artifact": "v1.4.0/acme-core-1.4.0.sksuite",
        "digest": "c" * 64,
        "signature": "A" * 86 + "==",
        "publisher": PUBLISHER,
        "dependencies": {},
        "conflicts": {},
        "members": {
            "acme_a": {"version": "1.4.0", "digest": "a" * 64, "optional": False},
            "acme_b": {"version": "1.4.0", "digest": "b" * 64, "optional": True},
        },
    }
    (HERE / "index-v4.json").write_bytes(index(apps, version=4, suites=[v4_suite]))
    document = Path("skeleton/system/packaging/deployment.json").read_bytes()
    (HERE / "deployment-1.0.json").write_bytes(document)
    digests = {
        name.name: __import__("hashlib").sha256(name.read_bytes()).hexdigest()
        for name in sorted(HERE.iterdir())
        if name.suffix in (".skapp", ".json") and name.name != "digests.json"
    }
    (HERE / "digests.json").write_text(json.dumps(digests, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
