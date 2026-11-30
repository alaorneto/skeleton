"""The read token of each private source registered on the page (#1043): kept by the agent, never shown.

No network: the opener is the double of ``test_agent_github`` and records every request's headers.
"""

import base64
import json
import stat
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import github as github_module  # noqa: E402
from deployment_agent import source_tokens, sources  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from skeleton.system.packages import build_catalog, release_catalog_entry, validate_release  # noqa: E402
from tests.unit.agent_helpers import bare_service, write_private  # noqa: E402
from tests.unit.release_helpers import PUBLISHER, build_test_release  # noqa: E402
from tests.unit.test_agent_github import API, SIGNED, Response, http_error, release_json  # noqa: E402

pytestmark = pytest.mark.posix
ACTOR = "11111111-2222-4333-8444-555555555555"
TOKEN_A = "github_pat_owner-a-secret-0123456789"
TOKEN_B = "github_pat_owner-b-secret-9876543210"
DEFAULT = "ghp_default-secret-token-0123456789"
REPOS = {"a": "owner-a/apps", "b": "owner-b/apps"}


@pytest.fixture
def network(monkeypatch):
    state = SimpleNamespace(requests=[], responses={})

    class Opener:
        def open(self, request, timeout):
            state.requests.append({"url": request.full_url, "authorization": request.get_header("Authorization")})
            answer = state.responses.get(request.full_url, OSError("unreachable"))
            if isinstance(answer, BaseException):
                raise answer
            return Response(answer)

    monkeypatch.setattr(github_module, "build_opener", lambda *handlers: Opener())
    return state


@pytest.fixture
def published(tmp_path):
    (tmp_path / "publish").mkdir()
    built = build_test_release(tmp_path / "publish")
    verified = validate_release(built["release"], built["trust"])
    entry = release_catalog_entry(verified, artifact=f"v0.6.0/{built['release'].name}")
    index = build_catalog(
        [entry],
        tmp_path / "skeleton-index.json",
        built["private"],
        publisher=PUBLISHER,
        generation=1,
        expires_at=(datetime.now(UTC) + timedelta(days=30)).isoformat(),
    )
    return {**built, "index": index.read_bytes(), "package": built["release"].read_bytes()}


def serve(network, published, repository, number):
    """The latest release of ``repository`` with its index and package; assets ``number`` and ``number + 1``."""
    index_url = f"{API}/repos/{repository}/releases/assets/{number}"
    package_url = f"{API}/repos/{repository}/releases/assets/{number + 1}"
    name = published["release"].name
    assets = [
        {"name": "skeleton-index.json", "size": len(published["index"]), "url": index_url},
        {"name": name, "size": len(published["package"]), "url": package_url},
    ]
    for path in ("latest", "tags/v0.6.0"):
        network.responses[f"{API}/repos/{repository}/releases/{path}"] = release_json(*assets)
    network.responses[index_url] = http_error("x", 302, Location=f"{SIGNED}-{number}")
    network.responses[f"{SIGNED}-{number}"] = published["index"]
    network.responses[package_url] = http_error("x", 302, Location=f"{SIGNED}-{number + 1}")
    network.responses[f"{SIGNED}-{number + 1}"] = published["package"]


@pytest.fixture
def service(tmp_path, published):
    service = bare_service(tmp_path)
    service.config.update(approved_publishers={PUBLISHER: published["public"]}, catalogue_sources=[])
    return service


def register(service, source_id, **options):
    payload = {"id": source_id, "github": REPOS.get(source_id, "owner-c/apps"), "publisher": PUBLISHER, "private": True}
    return sources.set_source(service, {**payload, **options.pop("payload", {})}, actor_id=ACTOR, **options)


def code_of(call):
    with pytest.raises(AgentError) as raised:
        call()
    return raised.value.code


def stored_text(service):
    """Every file the agent keeps, except the token files themselves."""
    texts = []
    for path in service.store.root.rglob("*"):
        if path.is_file() and source_tokens.TOKEN_DIR not in path.parts:
            texts.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(texts)


# ---------------------------------------------------------------------------- kept and never shown


def test_a_token_is_kept_0600_and_never_returned_or_recorded(service):
    listing = register(service, "a", token=TOKEN_A)
    path = source_tokens.token_path(service.store.root, "a")
    assert path.read_text() == TOKEN_A and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    (row,) = [row for row in listing["sources"] if row["id"] == "a"]
    assert row["token"] == {
        "own": True,
        "uses": "source",
        "changed_at": row["token"]["changed_at"],
        "changed_by": ACTOR,
    }
    assert row["problem"] is None and listing["private_available"] is True and listing["default_token"] is False
    assert TOKEN_A not in json.dumps(listing) and TOKEN_A not in stored_text(service)
    history = json.loads((service.store.root / "sources.json").read_text())["history"]
    assert history[-1]["token"] == "replaced" and history[-1]["actor_id"] == ACTOR


@pytest.mark.parametrize(
    "options,expected",
    [
        ({}, "github_token_missing"),
        ({"token": "has space inside"}, "invalid_github_token"),
        ({"token": "ünicode-token"}, "invalid_github_token"),
        ({"token": "x" * 513}, "invalid_github_token"),
        ({"token": TOKEN_A, "remove_token": True}, "invalid_source"),
        ({"token": TOKEN_A, "payload": {"private": False}}, "invalid_source"),
    ],
)
def test_refusals_write_nothing(service, options, expected):
    assert code_of(lambda: register(service, "a", **options)) == expected
    assert not (service.store.root / "sources.json").exists()
    assert not source_tokens.token_path(service.store.root, "a").exists()


def test_replace_remove_and_fall_back_to_the_default(service, tmp_path):
    register(service, "a", token=TOKEN_A)
    register(service, "a", token=TOKEN_B)
    assert source_tokens.token_path(service.store.root, "a").read_text() == TOKEN_B
    register(service, "a")  # Empty: keeps the token it has.
    assert source_tokens.token_path(service.store.root, "a").read_text() == TOKEN_B
    assert code_of(lambda: register(service, "a", remove_token=True)) == "github_token_missing"
    service.config["github"] = {"token_file": write_private(tmp_path / "default-token", DEFAULT)}
    listing = register(service, "a", remove_token=True)
    assert not source_tokens.token_path(service.store.root, "a").exists()
    (row,) = listing["sources"]
    assert row["token"]["uses"] == "default" and row["token"]["own"] is False
    register(service, "a", token=TOKEN_A)
    register(service, "a", payload={"private": False})  # No longer private: the token goes.
    assert not source_tokens.token_path(service.store.root, "a").exists()
    history = json.loads((service.store.root / "sources.json").read_text())["history"]
    assert [entry.get("token") for entry in history] == ["replaced", "replaced", None, "removed", "replaced", "removed"]


def test_removing_the_source_deletes_its_token(service):
    register(service, "a", token=TOKEN_A)
    sources.remove_source(service, "a", actor_id=ACTOR)
    assert not source_tokens.token_path(service.store.root, "a").exists()
    assert "a" not in json.loads((service.store.root / "sources.json").read_text())["tokens"]


def test_a_source_of_the_agent_file_never_uses_a_token_file_of_the_page(service, tmp_path):
    register(service, "a", token=TOKEN_A)
    service.config["catalogue_sources"] = [
        {"id": "a", "github": "owner-a/apps", "publisher": PUBLISHER, "private": True}
    ]
    assert source_tokens.token_file_for(service, service.config["catalogue_sources"][0]) is None


# ---------------------------------------------------------------------------- each source with its own token


def test_two_private_sources_of_different_owners_each_send_only_their_token(service, published, network):
    serve(network, published, REPOS["a"], 10)
    serve(network, published, REPOS["b"], 20)
    register(service, "a", token=TOKEN_A)
    register(service, "b", token=TOKEN_B)
    result = service.check_updates()
    assert {row["id"]: row["state"] for row in result["sources"]} == {"a": "available", "b": "available"}
    service.fetch_release("django-skeleton", "0.6.0", "a")
    for request in network.requests:
        if request["url"].startswith(f"{API}/repos/{REPOS['a']}/"):
            assert request["authorization"] == f"Bearer {TOKEN_A}"
        elif request["url"].startswith(f"{API}/repos/{REPOS['b']}/"):
            assert request["authorization"] == f"Bearer {TOKEN_B}"
        else:
            assert request["url"].startswith(SIGNED) and request["authorization"] is None  # Never on a redirect.
    assert TOKEN_A not in stored_text(service) and TOKEN_B not in stored_text(service)


def test_a_new_token_applies_at_the_next_read(service, published, network):
    serve(network, published, REPOS["a"], 10)
    register(service, "a", token=TOKEN_A)
    service.check_updates()
    register(service, "a", token=TOKEN_B)
    network.requests.clear()
    service.check_updates()
    assert network.requests[0]["authorization"] == f"Bearer {TOKEN_B}"


def test_without_a_token_of_its_own_the_default_applies(service, published, network, tmp_path):
    service.config["github"] = {"token_file": write_private(tmp_path / "default-token", DEFAULT)}
    serve(network, published, REPOS["a"], 10)
    register(service, "a")
    service.check_updates()
    assert network.requests[0]["authorization"] == f"Bearer {DEFAULT}"


def test_a_refused_token_marks_only_its_source_unavailable(service, published, network):
    serve(network, published, REPOS["b"], 20)
    network.responses[f"{API}/repos/{REPOS['a']}/releases/latest"] = http_error("x", 401)
    register(service, "a", token=TOKEN_A)
    register(service, "b", token=TOKEN_B)
    result = service.check_updates()
    states = {row["id"]: (row["state"], row["error_code"]) for row in result["sources"]}
    assert states == {"a": ("unavailable", "github_token_rejected"), "b": ("available", None)}
    rows = {row["id"]: row for row in sources.listing(service)["sources"]}
    assert rows["a"]["last_check"]["error_code"] == "github_token_rejected"
    assert TOKEN_A not in (service.store.root / "catalogue-status.json").read_text()


def test_probe_reads_only_the_release_and_keeps_nothing(service, published, network):
    serve(network, published, REPOS["a"], 10)
    register(service, "a", token=TOKEN_A)
    assert sources.probe_source(service, "a") == {"id": "a", "state": "available", "error_code": None}
    assert [request["url"] for request in network.requests] == [f"{API}/repos/{REPOS['a']}/releases/latest"]
    assert not list(service.store.root.glob("catalogues/*"))
    assert not (service.store.root / "catalogue-status.json").exists()
    network.responses[f"{API}/repos/{REPOS['a']}/releases/latest"] = http_error("x", 403)
    assert sources.probe_source(service, "a")["error_code"] == "github_token_rejected"
    network.responses[f"{API}/repos/{REPOS['a']}/releases/latest"] = http_error("x", 404)
    assert sources.probe_source(service, "a")["error_code"] == "github_release_not_found"
    assert code_of(lambda: sources.probe_source(service, "missing")) == "source_not_found"


def test_a_private_package_reaches_the_other_nodes_by_blob(service, published, network):
    """#1043: the token stays on the primary; the followers verify the bytes they get from the bus."""
    serve(network, published, REPOS["a"], 10)
    register(service, "a", token=TOKEN_A)
    recorded, blobs = [], []
    service.coordinator = SimpleNamespace(
        is_primary=True,
        record_artifact=lambda digest, kind, origin, size: recorded.append(origin),
        set_sources=lambda rows: None,
    )
    service.bus = SimpleNamespace(put_blob=lambda data, purpose: blobs.append(purpose) or "d" * 64)
    service.check_updates()
    service.fetch_release("django-skeleton", "0.6.0", "a")
    assert recorded and all(origin["type"] == "blob" for origin in recorded) and blobs == ["artifact"]
    assert TOKEN_A not in json.dumps(recorded)


# ---------------------------------------------------------------------------- sealed on the bus


class Primary:
    def __init__(self):
        self.is_primary, self.key = True, None

    def set_transport_key(self, value):
        self.key = value


def test_a_follower_seals_the_token_to_the_primary_and_only_the_primary_opens_it(service, tmp_path):
    primary = Primary()
    service.coordinator = primary
    source_tokens.publish_transport_key(service)
    assert stat.S_IMODE((service.store.root / source_tokens.TRANSPORT_KEY).stat().st_mode) == 0o600
    follower = SimpleNamespace(coordinator=SimpleNamespace(transport_key=lambda: primary.key))
    body = {"id": "a", "github": REPOS["a"], "publisher": PUBLISHER, "private": True, "token": TOKEN_A}
    sealed = source_tokens.seal_forwarded(follower, "/sources/set", body)
    assert TOKEN_A not in json.dumps(sealed) and set(sealed["token"]) == {"sealed"}
    assert source_tokens.received_token(service, sealed) == TOKEN_A
    assert source_tokens.seal_forwarded(follower, "/sources/remove", {"id": "a"}) == {"id": "a"}
    other = {**sealed, "id": "b"}  # Bound to its source id.
    assert code_of(lambda: source_tokens.received_token(service, other)) == "token_transport_failed"
    raw = bytearray(base64.b64decode(sealed["token"]["sealed"]))
    raw[-1] ^= 1
    tampered = {**sealed, "token": {"sealed": base64.b64encode(bytes(raw)).decode()}}
    assert code_of(lambda: source_tokens.received_token(service, tampered)) == "token_transport_failed"
    (tmp_path / "other").mkdir()
    stranger = bare_service(tmp_path / "other")  # Another node's storage: no private key to open it.
    assert code_of(lambda: source_tokens.received_token(stranger, sealed)) == "token_transport_unavailable"


def test_without_the_primary_key_the_token_is_never_forwarded(service):
    follower = SimpleNamespace(coordinator=SimpleNamespace(transport_key=lambda: None))
    body = {"id": "a", "github": REPOS["a"], "publisher": PUBLISHER, "private": True, "token": TOKEN_A}
    assert code_of(lambda: source_tokens.seal_forwarded(follower, "/sources/set", body)) == (
        "token_transport_unavailable"
    )
    assert code_of(lambda: source_tokens.seal_forwarded(follower, "/sources/set", {**body, "token": "a b"})) == (
        "invalid_github_token"
    )
