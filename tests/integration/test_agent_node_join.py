"""A node joins by code and approval, the master key rotates and a forgotten node stays out (#1529-#1531).

Against PostgreSQL, with the two agents of ``test_agent_instance_config``. The new server is the real
``NodeEntry``; only the HTTPS between it and the instance is replaced, by a call to the primary's route.
"""

import dataclasses
import json
import os
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import pytest

from deployment_agent import instance_config, joins, node_entry, prepare, probes, rollout, rotation, sealing
from deployment_agent.bus import Bus
from deployment_agent.source_tokens import publish_transport_key, seal_forwarded
from deployment_agent.storage import AgentError, atomic_json
from skeleton_protocol import joining
from skeleton_protocol.instance import crypto
from tests.integration.test_agent_coordination import agent_url, runtime_url
from tests.integration.test_agent_instance_config import (  # noqa: F401 - fixtures
    OWNER,
    Service,
    following,
    nodes,
    save,
)

pytestmark = pytest.mark.skipif(not OWNER, reason="TEST_MIGRATION_DATABASE_URL is required.")
ACTOR = "platform:1"
PASSWORD = urlsplit(agent_url()).password if OWNER else ""
SECRET = "s3cret-smtp-value"


@pytest.fixture
def instance(nodes, tmp_path, monkeypatch):  # noqa: F811
    """The first node alone, prepared, with shared attachments and a secret in its configuration."""
    first, second, _ = nodes
    files = tmp_path / "files"
    files.mkdir()
    with open(first.config["runtime_env_file"], "a", encoding="ascii") as stream:
        stream.write(f"SKELETON_FILES_ROOT={files}\nSKELETON_BUNDLED_APPS=calendar\n")
    key = tmp_path / "publisher.pem"
    key.write_text("-----BEGIN PUBLIC KEY-----\nx\n-----END PUBLIC KEY-----\n")
    first.config.update(
        approved_publishers={"skeleton": str(key)},
        catalogue_sources=[{"id": "official", "github": "alaorneto/skeleton", "publisher": "skeleton"}],
        health_host="app.example.test",
    )
    first.coordinator._execute("DELETE FROM skeleton_deploy.node_join")
    first.coordinator._execute("DELETE FROM skeleton_deploy.node_admitted")
    first.coordinator._execute("DELETE FROM skeleton_deploy.node WHERE node_id = 'node-b'")
    # The database of the tests is local and without TLS: what each item says is tested on its own below.
    monkeypatch.setattr(probes, "database_problem", lambda url, ca: None)
    monkeypatch.setattr(probes, "cache_problem", lambda url, ca: None)
    token = crypto.encrypt(crypto.load_key(first.copy.key_path), SECRET)
    save(first, {"files_shared": "true", "email_url": token})
    rollout.restart_cluster(first)
    first.store = SimpleNamespace(root=tmp_path / "shared")
    first.store.root.mkdir(exist_ok=True)
    publish_transport_key(first)
    assert joins.may_serve(first)
    first.coordinator.heartbeat()
    first.files, first.second = files, second
    yield first


@pytest.fixture
def prepared(instance):
    prepare.set_credential(instance, {"password": PASSWORD, "actor_id": ACTOR})
    return instance


def issue(service, node_id="node-c"):
    code = joining.new_code()
    selector, proof = joining.split(code)
    joins.issue(
        service,
        {"node_id": node_id, "selector": selector, "digest": joining.digest(proof), "actor_id": ACTOR},
    )
    return code, selector, proof


def listed(service, selector):
    return next(item for item in joins.listing(service)["joins"] if item["selector"] == selector)


def approve(service, selector, fingerprint=None):
    fingerprint = fingerprint or listed(service, selector)["fingerprint"]
    return joins.approve(service, {"selector": selector, "fingerprint": fingerprint, "actor_id": ACTOR})


class Wire:
    """The HTTPS of the new server: JSON both ways to the primary's route."""

    host = "app.example.test"

    def __init__(self, service):
        self.service, self.seen = service, []

    def call(self, action, body):
        body = json.loads(json.dumps({"action": action, **body}))
        self.seen.append(action)
        try:
            return json.loads(json.dumps(joins.exchange(self.service, body)))
        except AgentError as error:
            raise AgentError("join_refused" if error.code == "join_refused" else "join_unreachable") from None


@pytest.fixture
def server(tmp_path, instance):
    """A new server with its own volumes, already past the first-access token."""
    root = tmp_path / "new"
    environ = {
        "SKELETON_AGENT_PRIVATE": str(root / "private"),
        "SKELETON_INSTANCE_DB": str(root / "instance" / "instance.sqlite3"),
        "SKELETON_INSTANCE_KEY_FILE": str(root / "instance" / "master.key"),
        "SKELETON_FILES_ROOT": str(instance.files),
    }
    restarted = []
    wire = Wire(instance)
    entry = node_entry.NodeEntry(
        environ, lambda: restarted.append(True), connect=lambda address, ca: wire, sleep=lambda s: time.sleep(0.02)
    )
    token = entry.token
    answer = entry.exchange(request("POST", "token", {"token": token}))
    cookie = re.search(
        r"skeleton_node_entry=([^;]+); Path=/node-entry/; HttpOnly; SameSite=Strict; Secure",
        answer["headers"]["Set-Cookie"],
    )[1]
    csrf = re.search(r'name="csrf" value="([^"]+)"', entry.exchange(request("GET", cookie=cookie))["html"])[1]
    return SimpleNamespace(
        entry=entry, environ=environ, restarted=restarted, wire=wire, cookie=cookie, csrf=csrf, root=root, token=token
    )


def request(method, route="", form=None, cookie="", **extra):
    return {
        "method": method, "path": f"/node-entry/{route}{'/' if route else ''}", "form": form or {}, "cookie": cookie,
        "secure": True, "local": False, **extra,
    }  # fmt: skip


def ask(server, code):
    form = {"csrf": server.csrf, "address": "https://app.example.test", "code": code}
    return server.entry.exchange(request("POST", "join", form, server.cookie))


def screen(server):
    return server.entry.exchange(request("GET", cookie=server.cookie))["html"]


def finish(server):
    server.entry.worker.join(20)
    assert not server.entry.worker.is_alive()


# ------------------------------------------------------------------------------- the preparation (#1529)


def test_the_preparation_names_each_item(tmp_path):
    ca = tmp_path / "ca.crt"
    tls = f"?sslmode=verify-full&sslrootcert={ca.as_posix()}"
    assert probes.database_problem(f"postgres://u:p@db.example.test/x{tls}", ca) is None
    assert probes.database_problem("postgres://u:p@postgres/x", ca) == "database_local"
    assert probes.database_problem("postgres://u:p@db.example.test/x", ca) == "database_without_tls"
    assert probes.database_problem("postgres://u:p@db.example.test/x?sslmode=require&sslrootcert=/x", ca) == (
        "database_ca_path"
    )
    assert probes.cache_problem("redis://redis:6379/0", ca) == "cache_local"
    assert probes.cache_problem("redis://r.example.test/0", ca) == "cache_without_tls"
    assert probes.files_problem("local", None) == "files_local" and probes.files_problem("s3", None) is None


def test_the_password_is_tested_kept_once_and_never_returned(instance, capfd):
    codes = {item["name"]: item["code"] for item in prepare.preparation(instance)["checks"]}
    assert codes.pop("credential") == "node_credential_missing" and set(codes.values()) == {None}
    for wrong in ("not-the-password", "", "a\nb"):
        with pytest.raises(AgentError) as refused:
            prepare.set_credential(instance, {"password": wrong, "actor_id": ACTOR})
        assert refused.value.code == "agent_role_refused" and not refused.value.details
    assert prepare.set_credential(instance, {"password": PASSWORD, "actor_id": ACTOR}) == {"state": "stored"}
    path = instance.store.root / prepare.CREDENTIAL
    assert path.stat().st_mode & 0o777 == 0o600
    answer = prepare.preparation(instance)
    assert answer["ready"] and PASSWORD not in json.dumps(answer) and PASSWORD not in capfd.readouterr().err


def test_another_role_is_never_the_credential(instance, monkeypatch):
    for url in (OWNER, runtime_url()):
        monkeypatch.setattr(prepare, "credential_url", lambda *args, url=url: url)
        with pytest.raises(AgentError, match="agent_role_privileges"):
            prepare.set_credential(instance, {"password": "x", "actor_id": ACTOR})
    assert prepare.stored_credential(instance) is None


def test_a_follower_seals_the_password_before_the_bus(instance):
    publish_transport_key(instance)
    body = seal_forwarded(instance.second, "/nodes/credential", {"password": PASSWORD, "actor_id": ACTOR})
    assert PASSWORD not in json.dumps(body)
    assert prepare.set_credential(instance, body) == {"state": "stored"}


def test_the_url_of_the_nodes_keeps_the_address_and_uses_the_ca_every_node_has(tmp_path):
    owner = (
        "postgresql://owner:o@db.example.test:5433/app?sslmode=verify-full&sslrootcert=/etc/x.crt&sslkey=/k&passfile=/p"
    )
    url = prepare.credential_url(owner, "p@ss/word", tmp_path / "ca.crt")
    parts = urlsplit(url)
    assert parts.netloc == "skeleton_agent:p%40ss%2Fword@db.example.test:5433" and parts.path == "/app"
    assert "sslmode=verify-full" in parts.query and "ca.crt" in parts.query
    assert not {"sslkey", "passfile", "etc"} & set(re.split(r"\W+", parts.query))


# ------------------------------------------------------------------------------- the inclusion (#1530)


def test_a_server_joins_with_the_code_and_the_approval(prepared, server, capfd):
    code, selector, _ = issue(prepared)
    assert ask(server, code.lower().replace("-", " "))["status"] == 303
    html, seen = screen(server), listed(prepared, selector)
    assert seen["state"] == "requested" and seen["fingerprint"] in html and "Compare a impressão" in html
    row = prepared.coordinator.query_one(
        "SELECT sealed FROM skeleton_deploy.node_join WHERE selector = %s", (selector,)
    )
    assert row[0] == "" and not server.restarted  # Nothing is prepared before the approval.
    with pytest.raises(AgentError, match="node_join_changed"):
        approve(prepared, selector, "0000-0000-0000")
    approve(prepared, selector)
    finish(server)
    assert server.restarted and "Instalação da versão" in screen(server)
    # What the server received: the instance's key and values, the nodes' role and never the owner.
    environ = node_entry.node_environment(server.environ)
    assert environ["SKELETON_NODE_ID"] == "node-c" and environ["SKELETON_AGENT_ROLE"] == "follower"
    assert urlsplit(environ["SKELETON_COORDINATION_DATABASE_URL"]).username == "skeleton_agent"
    assert environ["SKELETON_BUNDLED_APPS"] == "calendar" and environ["SKELETON_PUBLIC_HOST"] == "app.example.test"
    place = node_entry.Place.of(server.environ)
    assert place.copy.plain(place.copy.store.settings())["email_url"] == SECRET
    owner = urlsplit(OWNER)
    everything = "".join(path.read_text("utf-8", "ignore") for path in server.root.rglob("*") if path.is_file())
    assert f"{owner.username}:" not in everything
    # The package left the database, the code does not work again and nothing secret was logged.
    row = prepared.coordinator.query_one(
        "SELECT sealed, state FROM skeleton_deploy.node_join WHERE selector = %s", (selector,)
    )
    assert row == ("", "delivered")
    logged = capfd.readouterr().err
    assert "agent.node_join_delivered" in logged and not [
        x for x in (code, PASSWORD, SECRET, server.token) if x in logged
    ]
    with pytest.raises(AgentError, match="node_already_admitted"):
        issue(prepared)


def joined_service(server, tmp_path, name="node-c"):
    """The agent of a server that joined, as its next start would build it."""
    environ = node_entry.node_environment(server.environ)
    service = Service(tmp_path / "joined", name, role="follower", url=environ["SKELETON_COORDINATION_DATABASE_URL"])
    place = node_entry.Place.of(server.environ)
    text = (
        f"SKELETON_INSTANCE_MODE=replicated\nSKELETON_INSTANCE_DB={place.copy.database}\n"
        f"SKELETON_INSTANCE_KEY_FILE={place.copy.key_path}\n"
    )
    runtime = place.private / "runtime.env"
    runtime.write_text(text)
    runtime.chmod(0o600)
    service.config["runtime_env_file"] = str(runtime)
    service.copy = service.coordinator.copy = instance_config.local_copy(service.config)
    service.coordinator.private_root = place.private
    return service


@pytest.fixture
def joined(prepared, server, tmp_path):
    code, selector, _ = issue(prepared)
    ask(server, code)
    approve(prepared, selector)
    finish(server)
    service = joined_service(server, tmp_path)
    service.selector = selector
    yield service
    service.coordinator.close()


def beat(service):
    from deployment_agent.coordination import read_services

    service.coordinator.heartbeat(
        release="gen-1", generation=1, services=read_services(service.config["service_control"]["state_root"])
    )


def test_the_inclusion_ends_when_the_node_serves_the_release(prepared, joined):
    assert joins.may_serve(joined)
    prepared.coordinator.publish_release("gen-1", 1, "0" * 64)
    joins.settle(prepared)
    assert listed(prepared, joined.selector)["state"] == "delivered"
    beat(joined)
    joins.settle(prepared)
    assert listed(prepared, joined.selector)["state"] == "joined"


def test_a_delivered_node_that_never_appears_fails_and_frees_its_name(prepared, joined):
    prepared.coordinator._execute("UPDATE skeleton_deploy.node_join SET changed_at = now() - interval '2 hours'")
    joins.settle(prepared)
    seen = listed(prepared, joined.selector)
    assert (seen["state"], seen["error"]) == ("failed", "node_join_silent")
    assert joins.admission(prepared.coordinator, "node-c") == "removed" and not joins.may_serve(joined)
    issue(prepared)


def refused(service, body):
    with pytest.raises(AgentError) as error:
        joins.exchange(service, body)
    return error.value.code, error.value.status, error.value.details


def test_every_refusal_is_the_same_and_five_errors_cancel_the_code(prepared):
    _, selector, proof = issue(prepared)
    public = sealing.node_public(prepared.store.root / "other")
    body = {"action": "request", "selector": selector, "proof": proof, "public_key": public}
    _, cancelled, cancelled_proof = issue(prepared, "node-d")
    joins.cancel(prepared, {"selector": cancelled, "actor_id": ACTOR})
    _, expired, expired_proof = issue(prepared, "node-e")
    prepared.coordinator._execute(
        "UPDATE skeleton_deploy.node_join SET expires_at = now() - interval '1 s' WHERE selector = %s", (expired,)
    )
    answers = {
        refused(prepared, {**body, "selector": "ZZZZ"}),
        refused(prepared, {**body, "selector": cancelled, "proof": cancelled_proof}),
        refused(prepared, {**body, "selector": expired, "proof": expired_proof}),
        refused(prepared, {**body, "public_key": "x"}),
        refused(prepared, {**body, "extra": 1}),
        refused(prepared, {**body, "action": "approve"}),
        refused(prepared, {**body, "action": "status"}),
        refused(prepared, {**body, "action": "confirm"}),
        refused(prepared, {"action": "request"}),
        *(refused(prepared, {**body, "proof": "0" * 64}) for _ in range(joining.MAX_ERRORS)),
        refused(prepared, body),  # The right proof, after the fifth error.
    }
    assert answers == {("join_refused", 403, None)}
    seen = listed(prepared, selector)
    assert (seen["state"], seen["error"]) == ("cancelled", "node_join_attempts")


def test_the_first_key_owns_the_code_and_only_it_gets_the_package(prepared):
    _, selector, proof = issue(prepared)
    who = {"selector": selector, "proof": proof}
    mine, other = (sealing.node_public(prepared.store.root / name) for name in ("mine", "other"))
    ask_ = {"action": "request", **who, "public_key": mine}
    assert joins.exchange(prepared, ask_) == joins.exchange(prepared, ask_) == {"state": "requested"}
    assert refused(prepared, {**ask_, "public_key": other})[0] == "join_refused"
    assert "sealed" not in joins.exchange(prepared, {"action": "status", **who})
    approve(prepared, selector)
    sealed = joins.exchange(prepared, {"action": "status", **who})["sealed"]
    with pytest.raises(AgentError):
        sealing.unseal(sealing.node_private(prepared.store.root / "other"), sealed, joins.package_context(selector))
    with pytest.raises(AgentError):
        sealing.unseal(sealing.node_private(prepared.store.root / "mine"), sealed, joins.package_context("ZZZZ"))
    prepared.coordinator._execute("UPDATE skeleton_deploy.node_join SET expires_at = now() - interval '1 s'")
    joins.settle(prepared)
    row = prepared.coordinator.query_one("SELECT state, sealed FROM skeleton_deploy.node_join")
    assert row == ("expired", "") and joins.admission(prepared.coordinator, "node-c") == "unknown"


def requested(service, node_id="node-c", name="mine"):
    """``(who, selector)`` of a server that asked and was approved, played by hand."""
    _, selector, proof = issue(service, node_id)
    who = {"selector": selector, "proof": proof}
    public = sealing.node_public(service.store.root / name)
    joins.exchange(service, {"action": "request", **who, "public_key": public})
    approve(service, selector)
    return who, selector


def test_a_package_that_was_taken_without_an_arrival_is_said(prepared, capfd):
    """Whoever fetched it has the master key: an inclusion that then ends says so, however it ends (#1531)."""

    def fetch(node_id):
        who, selector = requested(prepared, node_id)
        for _ in range(2):
            assert "sealed" in joins.exchange(prepared, {"action": "status", **who})
        return who, selector

    _, cancelled = fetch("node-c")
    joins.cancel(prepared, {"selector": cancelled, "actor_id": ACTOR})
    who, guessed = fetch("node-d")
    for _ in range(joining.MAX_ERRORS):
        refused(prepared, {"action": "status", **who, "proof": "0" * 64})
    _, expired = fetch("node-e")
    _, untouched = requested(prepared, "node-f")
    prepared.coordinator._execute("UPDATE skeleton_deploy.node_join SET expires_at = now() - interval '1 s'")
    joins.settle(prepared)
    seen = {selector: (item["state"], item["error"]) for selector, item in (
        (selector, listed(prepared, selector)) for selector in (cancelled, guessed, expired, untouched)
    )}  # fmt: skip
    assert seen == {
        cancelled: ("cancelled", "node_join_taken"),
        guessed: ("cancelled", "node_join_taken"),
        expired: ("expired", "node_join_taken"),
        untouched: ("expired", ""),
    }
    assert capfd.readouterr().err.count("agent.node_join_fetched") == 3  # Once each, whatever it asked again.


def test_a_lost_confirmation_ends_on_both_sides(prepared):
    """The server gave up and erased everything: its admission goes back, and its name is free at once (#1531)."""
    who, selector = requested(prepared)
    joins.exchange(prepared, {"action": "confirm", **who})
    assert listed(prepared, selector)["cancellable"]
    report = {"action": "report", **who, "stage": "configuration"}
    assert refused(prepared, report)[0] == "join_refused"  # Without an error there is nothing to end.
    joins.exchange(prepared, {**report, "error": "node_join_failed"})
    seen = listed(prepared, selector)
    assert (seen["state"], seen["error"], seen["cancellable"]) == ("failed", "node_join_failed", False)
    assert joins.admission(prepared.coordinator, "node-c") == "removed"
    who, selector = requested(prepared)
    joins.exchange(prepared, {"action": "confirm", **who})
    joins.cancel(prepared, {"selector": selector, "actor_id": ACTOR})  # The person need not wait an hour.
    assert joins.admission(prepared.coordinator, "node-c") == "removed"


def test_a_node_that_reported_is_only_ended_by_forgetting_it(prepared, joined):
    beat(joined)
    assert not listed(prepared, joined.selector)["cancellable"]
    with pytest.raises(AgentError, match="node_join_ended"):
        joins.cancel(prepared, {"selector": joined.selector, "actor_id": ACTOR})
    assert joins.may_serve(joined)


def test_a_failure_is_said_on_both_screens_keeps_nothing_and_another_code_works(prepared, server, tmp_path):
    code, selector, _ = issue(prepared)
    server.entry.place.files_root = tmp_path / "local"
    ask(server, code)
    approve(prepared, selector)
    finish(server)
    html, seen = screen(server), listed(prepared, selector)
    assert "Este servidor não vê a pasta de anexos" in html and "Tentar de novo" in html
    assert (seen["state"], seen["stage"], seen["error"]) == ("failed", "files", "node_join_files_local")
    assert joins.admission(prepared.coordinator, "node-c") == "unknown" and not server.restarted
    place = server.entry.place
    assert not place.copy.key_path.exists() and not place.copy.database.exists()
    assert node_entry.pending(server.environ)
    place.files_root = prepared.files
    code, selector, _ = issue(prepared)
    ask(server, code)
    approve(prepared, selector)
    finish(server)
    assert server.restarted and not node_entry.pending(server.environ)


def test_a_database_out_of_reach_stops_the_entry_before_anything_is_kept(prepared, server, monkeypatch):
    def down(url):
        raise AgentError("instance_database_unreachable")

    monkeypatch.setattr(probes, "check_database", down)
    code, selector, _ = issue(prepared)
    ask(server, code)
    approve(prepared, selector)
    finish(server)
    seen = listed(prepared, selector)
    assert (seen["state"], seen["stage"], seen["error"]) == ("failed", "database", "node_join_database_unreachable")
    assert "não alcançou o banco de dados" in screen(server) and not server.restarted
    assert not server.entry.place.copy.key_path.exists()


def test_two_servers_join_at_the_same_time_each_with_its_own_code(prepared, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    servers = {name: issue(prepared, name) for name in ("node-c", "node-d")}
    keys = {name: sealing.node_private(tmp_path / name) for name in servers}

    def step(name, action):
        _, selector, proof = servers[name]
        body = {"action": action, "selector": selector, "proof": proof}
        if action == "request":
            body["public_key"] = sealing.node_public_of(keys[name])
        return joins.exchange(prepared, body)

    with ThreadPoolExecutor(2) as pool:
        assert [answer["state"] for answer in pool.map(step, servers, ["request"] * 2)] == ["requested"] * 2
        prints = [listed(prepared, servers[name][1])["fingerprint"] for name in servers]
        assert len(set(prints)) == 2
        for name in servers:
            approve(prepared, servers[name][1])
        answers = list(pool.map(step, servers, ["status"] * 2))
    for name, answer in zip(servers, answers, strict=True):
        package = sealing.unseal(keys[name], answer["sealed"], joins.package_context(servers[name][1]))
        assert json.loads(package)["node_id"] == name


def test_the_administrator_refuses_and_the_new_server_says_so(prepared, server):
    code, selector, _ = issue(prepared)
    ask(server, code)
    joins.cancel(prepared, {"selector": selector, "actor_id": ACTOR})
    finish(server)
    assert "A instância não aceitou o pedido" in screen(server)
    assert ask(server, "nonsense")["status"] == 403 and "cinco grupos" in screen(server)


def test_giving_up_stops_the_request(prepared, server):
    code, selector, _ = issue(prepared)
    ask(server, code)
    server.entry.exchange(request("POST", "give-up", {"csrf": server.csrf}, server.cookie))
    finish(server)
    approve(prepared, selector)
    assert "Pedir entrada" in screen(server) and not node_entry.Place.of(server.environ).copy.key_path.exists()


def test_a_ca_file_that_cannot_be_used_is_said_by_its_variable(tmp_path):
    ca_file = tmp_path / "ca.crt"
    ca_file.write_text("-----BEGIN CERTIFICATE-----\nnot one\n", encoding="ascii")
    with pytest.raises(node_entry.EntryRefused, match="join_ca_file"):
        node_entry.Instance("https://skeleton.example.test", str(ca_file))
    assert "SKELETON_NODE_ENTRY_CA_FILE" in node_entry.SENTENCES["join_ca_file"]
    node_entry.Instance("https://skeleton.example.test", os.devnull)  # Compose's default: no private CA.


def test_the_entry_screen_asks_for_https_the_token_and_the_form_of_its_page(server):
    entry = server.entry
    assert entry.exchange(request("GET", secure=False))["status"] == 403
    assert entry.exchange(request("GET", secure=False, local=True))["status"] == 200
    assert "Token de primeiro acesso" in entry.exchange(request("GET", cookie="forged"))["html"]
    assert entry.exchange(request("POST", "token", {"token": server.token}))["status"] == 403  # Once.
    assert entry.exchange(request("POST", "join", {"csrf": "x"}, server.cookie))["status"] == 303
    assert entry.exchange(request("POST", "join", {"csrf": server.csrf}, "forged"))["status"] == 403
    assert not server.wire.seen


def test_the_first_node_without_its_owner_variable_never_becomes_a_new_server(prepared, server):
    environ = {**server.environ, "SKELETON_INSTANCE_KEY_FILE": str(prepared.copy.key_path)}
    assert not node_entry.pending(environ)


# ------------------------------------------------------------------------------- admission and rotation (#1531)


def test_a_forgotten_node_stops_and_only_a_new_code_brings_it_back(prepared, joined, server):
    assert joins.may_serve(joined)
    beat(joined)
    joins.forget(prepared.coordinator, "node-c")
    assert "node-c" not in [node["node_id"] for node in prepared.coordinator.nodes()]
    restarted = []
    joined.request_restart = lambda: restarted.append(True)
    assert not joins.may_serve(joined)
    joins.leave(joined)
    assert joined.log == [("drain", joined.copy.store.replica_revision())] and restarted
    assert node_entry.pending(server.environ)  # Its next start is the entry screen.
    issue(prepared)


def test_the_primary_does_not_run_a_request_of_a_forgotten_node(prepared, joined):
    from deployment_agent.coordination import LOCK_KEY  # noqa: F401 - the module is loaded

    joined.coordinator.agent_version = "9.0"
    bus, primary = Bus(joined.coordinator, sleep=lambda s: primary.serve_one(prepared, None)), Bus(prepared.coordinator)
    assert "ready" in bus.forward("GET", "/nodes/preparation", None)
    joins.forget(prepared.coordinator, "node-c")
    with pytest.raises(AgentError, match="node_not_admitted"):
        bus.forward("GET", "/nodes/preparation", None)


def ends(service, follower):
    """The two ends of the bus: the follower's, which makes the primary serve while it waits, and the primary's."""
    primary = Bus(service.coordinator)
    return Bus(follower.coordinator, sleep=lambda seconds: primary.serve_one(service, None)), primary


def last_request(service, columns="status, response"):
    return service.coordinator.query_one(
        f"SELECT {columns} FROM skeleton_deploy.request ORDER BY created_at DESC LIMIT 1"
    )


def test_a_server_never_speaks_for_another_on_the_bus(prepared, joined):
    """Every follower has the same database role: only its own key says who asked (#1531)."""
    bus, primary = ends(prepared, joined)
    turn(joined)
    forgotten = joined.coordinator
    joins.admit(prepared.coordinator, "node-d", sealing.node_public(prepared.store.root / "other"), ACTOR)
    joins.forget(prepared.coordinator, "node-c")
    # The forgotten server still has the password, and names a node that is admitted.
    forgotten.settings = dataclasses.replace(forgotten.settings, node_id="node-d")
    with pytest.raises(AgentError, match="primary_unreachable"):
        bus.forward("GET", "/nodes/preparation", None)
    assert last_request(prepared) == (503, {"error": "primary_unreachable"})
    forgotten._execute(
        "INSERT INTO skeleton_deploy.request (id, node_id, method, path)"
        " VALUES (gen_random_uuid(), 'node-d', 'GET', '/nodes/preparation')"
    )
    assert primary.serve_one(prepared, None) and last_request(prepared) == (503, {"error": "primary_unreachable"})


def test_a_copied_or_altered_request_does_not_run(prepared, joined):
    bus, primary = ends(prepared, joined)
    assert "ready" in bus.forward("GET", "/nodes/preparation", None)
    columns = "node_id, method, path, body, upload_digest, proof, stamp"
    copy = f"INSERT INTO skeleton_deploy.request (id, {columns}) SELECT %s, {columns} FROM skeleton_deploy.request"
    request_id = last_request(prepared, "id")[0]
    joined.coordinator._execute(copy + " WHERE id = %s", (str(uuid.uuid4()), request_id))
    assert primary.serve_one(prepared, None) and last_request(prepared)[0] == 503
    # The same row again, under its own id: this primary already ran it.
    joined.coordinator._execute("UPDATE skeleton_deploy.request SET state = 'queued' WHERE id = %s", (request_id,))
    assert primary.serve_one(prepared, None)
    row = prepared.coordinator.query_one("SELECT status FROM skeleton_deploy.request WHERE id = %s", (request_id,))
    assert row == (503,)

    def altered(seconds):
        joined.coordinator._execute("UPDATE skeleton_deploy.request SET path = '/nodes/joins' WHERE state = 'queued'")
        primary.serve_one(prepared, None)

    with pytest.raises(AgentError, match="primary_unreachable"):
        Bus(joined.coordinator, sleep=altered).forward("GET", "/nodes/preparation", None)
    assert last_request(prepared, "path, status") == ("/nodes/joins", 503)


def test_an_answer_the_primary_did_not_give_is_not_believed(prepared, joined):
    def forged(seconds):
        joined.coordinator._execute(
            "UPDATE skeleton_deploy.request SET state = 'done', status = 200, response = '{\"ready\": true}'"
            " WHERE state = 'queued'"
        )

    with pytest.raises(AgentError, match="primary_unreachable"):
        Bus(joined.coordinator, sleep=forged).forward("GET", "/nodes/preparation", None)


def test_the_bus_forgets_the_proof_and_the_package(prepared, joined):
    _, selector, proof = issue(prepared, "node-d")
    bus, primary = Bus(joined.coordinator, sleep=lambda s: primary.serve_one(prepared, None)), Bus(prepared.coordinator)
    body = {"action": "request", "selector": selector, "proof": proof}
    body["public_key"] = sealing.node_public(prepared.store.root / "mine")
    assert bus.forward("POST", "/nodes/join/exchange", body) == {"state": "requested"}
    rows = prepared.coordinator.query_all(
        "SELECT body, response FROM skeleton_deploy.request WHERE path = '/nodes/join/exchange'"
    )
    assert rows and all(row == (None, None) for row in rows)


def test_a_candidate_admits_itself_unless_forgotten(prepared):
    prepared.coordinator._execute("DELETE FROM skeleton_deploy.node_admitted")
    assert joins.may_serve(prepared) and joins.admission(prepared.coordinator, "node-a") == "admitted"
    joins.remove(prepared.coordinator, "node-a")
    assert not joins.may_serve(prepared)
    joins.readmit(prepared.coordinator, "node-a")
    assert joins.may_serve(prepared)


def turn(service):
    """One tick of a node, as ``run_coordination`` does it."""
    assert joins.may_serve(service)
    rotation.follow(service)
    if service.coordinator.is_primary:
        rotation.advance(service)
    instance_config.converge(service, rollout.Follower(service))
    service.coordinator.heartbeat()


def test_the_key_rotates_on_every_node_without_a_restart(prepared, joined):
    turn(joined)
    old = prepared.copy.keys()
    before = (list(prepared.log), list(joined.log))
    save_error = {"changes": {"default_language": "en"}, "expected_revision": 2, "actor_id": ACTOR}
    rotation.start(prepared, {"actor_id": ACTOR})
    with pytest.raises(AgentError, match="instance_key_rotating"):
        instance_config.change(prepared, save_error)
    with pytest.raises(AgentError, match="instance_key_rotating"):
        rotation.start(prepared, {"actor_id": ACTOR})
    for _ in range(3):
        turn(prepared)  # The other node does not answer yet: the old key stays.
    seen = instance_config.overview(prepared)
    assert (seen["rotation"], seen["rotation_waiting"]) == ("distribute", ["node-c"])
    assert old[0] in prepared.copy.keys()
    for _ in range(6):
        turn(joined)
        turn(prepared)
    seen = instance_config.overview(prepared)
    assert seen["rotation"] == "" and seen["rotated_at"] and seen["rotation_waiting"] == []
    assert prepared.copy.keys() == joined.copy.keys() and len(prepared.copy.keys()) == 1
    assert prepared.copy.keys() != old and (prepared.log, joined.log) == before
    for service in (prepared, joined):
        assert service.copy.plain(service.copy.store.settings())["email_url"] == SECRET
    rows = prepared.coordinator.query_all("SELECT key_id FROM skeleton_deploy.instance_revision")
    assert rows == [(prepared.copy.key_ids()[0],)]
    assert prepared.coordinator.query_all("SELECT DISTINCT sealed_key FROM skeleton_deploy.node_admitted") == [("",)]


def test_another_primary_ends_the_rotation_the_first_one_started(prepared, joined, tmp_path):
    """The primary stops with the new key given out and the configuration still under the old one."""
    turn(joined)
    other = Service(tmp_path / "other", "node-b", url=OWNER, key=prepared.copy.key_path)
    try:
        turn(other)
        rotation.start(prepared, {"actor_id": ACTOR})
        prepared.coordinator.close()
        for service in (joined, other):
            turn(service)  # Each one opens the key sealed to it, and keeps the old one.
            assert len(service.copy.keys()) == 2
        assert other.coordinator.try_acquire()
        for _ in range(3):
            turn(other)
        seen = instance_config.overview(other)
        assert seen["rotation"] and seen["rotation_waiting"] == ["node-a"]  # Down, so the old key stays.
        for _ in range(6):
            for service in (prepared, joined, other):
                turn(service)
        assert instance_config.overview(other)["rotation"] == ""
        assert prepared.copy.keys() == joined.copy.keys() == other.copy.keys() and len(other.copy.keys()) == 1
        assert prepared.copy.plain(prepared.copy.store.settings())["email_url"] == SECRET
    finally:
        other.coordinator.close()


def test_forgetting_the_silent_node_lets_the_rotation_end(prepared, joined):
    turn(joined)
    rotation.start(prepared, {"actor_id": ACTOR})
    turn(prepared)
    joins.forget(prepared.coordinator, "node-c")
    for _ in range(5):
        turn(prepared)
    assert instance_config.overview(prepared)["rotation"] == "" and len(prepared.copy.keys()) == 1


def test_the_rotation_waits_for_a_saved_change_and_an_approved_node(prepared):
    save(prepared, {"default_language": "en"})
    with pytest.raises(AgentError, match="instance_change_pending"):
        rotation.start(prepared, {"actor_id": ACTOR})
    instance_config.discard(prepared, {"expected_revision": 3, "actor_id": ACTOR})
    _, selector, proof = issue(prepared)
    public = sealing.node_public(prepared.store.root / "mine")
    joins.exchange(prepared, {"action": "request", "selector": selector, "proof": proof, "public_key": public})
    approve(prepared, selector)
    with pytest.raises(AgentError, match="node_join_running"):
        rotation.start(prepared, {"actor_id": ACTOR})


def test_a_new_password_of_the_nodes_reaches_the_ones_that_joined(prepared, joined, server, monkeypatch):
    turn(joined)
    restarted = []
    joined.request_restart = lambda: restarted.append(True)
    joins.take_credential(joined)
    assert not restarted
    url = (
        prepare.stored_credential(prepared)
        + ("&" if "?" in prepare.stored_credential(prepared) else "?")
        + "application_name=x"
    )
    monkeypatch.setattr(prepare, "credential_url", lambda *args: url)
    prepare.set_credential(prepared, {"password": PASSWORD, "actor_id": ACTOR})
    joins.take_credential(joined)
    assert restarted and node_entry.node_environment(server.environ)["SKELETON_COORDINATION_DATABASE_URL"] == url
    joins.take_credential(joined)
    assert len(restarted) == 1


def test_a_node_away_during_the_change_gets_the_password_when_it_returns(prepared, joined):
    """Admitted and without a row, or without a signal: the new password is kept for it too (#1531)."""
    prepare.set_credential(prepared, {"password": PASSWORD, "actor_id": ACTOR})
    rows = dict(
        prepared.coordinator.query_all("SELECT node_id, sealed_credential <> '' FROM skeleton_deploy.node_admitted")
    )
    assert rows == {"node-a": False, "node-c": True}


def test_the_password_does_not_change_under_an_approved_package(prepared):
    requested(prepared)
    with pytest.raises(AgentError, match="node_join_running"):
        prepare.set_credential(prepared, {"password": PASSWORD, "actor_id": ACTOR})


def test_a_node_that_missed_the_change_recovers_with_the_password_of_its_environment(prepared, joined, server):
    private = Path(server.environ["SKELETON_AGENT_PRIVATE"])
    state = joins.joined_state(private)
    right = state["coordination_url"]
    kept = {**server.environ, "SKELETON_AGENT_DB_PASSWORD": "forgotten-in-the-file"}
    assert node_entry.node_environment(kept)["SKELETON_COORDINATION_DATABASE_URL"] == right
    old = right.replace(f":{quote(PASSWORD, safe='')}@", ":the-old-password@")
    atomic_json(private / joins.JOINED_FILE, {**state, "coordination_url": old}, 0o600)
    assert node_entry.node_environment(kept)["SKELETON_COORDINATION_DATABASE_URL"] == old  # Both are refused.
    typed = {**server.environ, "SKELETON_AGENT_DB_PASSWORD": PASSWORD}
    assert node_entry.node_environment(typed)["SKELETON_COORDINATION_DATABASE_URL"] == right
    assert node_entry.node_environment(server.environ)["SKELETON_COORDINATION_DATABASE_URL"] == right  # Kept.
