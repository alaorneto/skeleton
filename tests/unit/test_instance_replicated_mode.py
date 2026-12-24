"""One configuration on several nodes (#1528): the web reads its copy and writes only through the agent."""

import os
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command

from skeleton.instance import checks, writer
from skeleton.instance.crypto import decrypt, load_key, write_keys
from skeleton.instance.resolve import instance_env, instance_mode, is_cluster, is_replicated
from skeleton.instance.schema import BY_ENV
from skeleton.instance.store import InstanceStore
from skeleton_protocol.client import sanitize_cluster, sanitize_instance_config
from skeleton_protocol.instance.crypto import encrypt


class Agent:
    """The local agent's answers; keeps what the web sent."""

    def __init__(self):
        self.sent = []

    def instance_config(self, **_):
        return {"revision": 7}

    def set_instance_config(self, changes, *, expected_revision, actor_id):
        self.sent.append((changes, expected_revision, actor_id))
        return {"revision": expected_revision + 1, "applied": 7}


@pytest.fixture
def node(tmp_path, monkeypatch):
    database, key = tmp_path / "instance.sqlite3", tmp_path / "keys" / "master.key"
    for name in BY_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(database))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(key))
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "replicated")
    write_keys(key, [Fernet.generate_key()])
    store = InstanceStore(database)
    fernet = load_key(key)
    store.replace_all(
        {"default_from_email": ("a@example.test", False), "email_url": (encrypt(fernet, "smtp://x"), True)},
        revision=7,
        source="agent:replicated",
    )
    agent = Agent()
    monkeypatch.setattr(writer, "agent_client", lambda: agent)
    return store, fernet, agent


def test_the_copy_is_read_like_a_standalone_store(node, settings):
    assert instance_mode() == "replicated" and is_replicated() and not is_cluster()
    env = instance_env(settings.BASE_DIR)
    assert env("DEFAULT_FROM_EMAIL") == "a@example.test" and env("EMAIL_URL") == "smtp://x"


def test_writes_go_to_the_agent_validated_and_encrypted_and_never_to_the_file(node, settings):
    store, fernet, agent = node
    before = store.settings()
    writer.write_setting(
        settings.BASE_DIR, "default_from_email", "b@example.test", source="platform:1", expected_revision=5
    )
    writer.write_setting(settings.BASE_DIR, "email_url", "smtp+tls://u:p@smtp.example.test:587", source="cli:set")
    writer.clear_setting(settings.BASE_DIR, "default_from_email", source="cli:unset")
    assert agent.sent[0] == ({"default_from_email": "b@example.test"}, 5, "platform:1")
    token = agent.sent[1][0]["email_url"]
    assert "smtp" not in token and decrypt(fernet, token) == "smtp+tls://u:p@smtp.example.test:587"
    assert agent.sent[1][1:] == (7, "cli:set") and agent.sent[2][0] == {"default_from_email": None}
    with pytest.raises(ValueError):
        writer.write_setting(settings.BASE_DIR, "default_from_email", "a\nb", source="x")
    with pytest.raises(ValueError):
        writer.clear_setting(settings.BASE_DIR, "database_url", source="x")
    assert store.settings() == before and len(agent.sent) == 3


def test_the_commands_use_the_agent_and_the_setup_never_opens(node, monkeypatch, settings):
    from skeleton.setup.mode import setup_required

    _, _, agent = node
    assert not setup_required(settings.BASE_DIR)
    out = StringIO()
    call_command("instance", "set", "default_from_email", "c@example.test", stdout=out)
    monkeypatch.setenv("DEFAULT_FROM_EMAIL", "d@example.test")
    monkeypatch.setenv("EMAIL_URL", "smtp+tls://u:p@smtp.example.test:587")
    call_command("instance", "import-env", stdout=out)
    call_command("instance", "status", stdout=out)
    assert set(agent.sent[-1][0]) == {"default_from_email", "email_url"}  # One revision with every key.
    assert "cluster restart" in out.getvalue() and "Revisão da cópia deste nó: 7" in out.getvalue()
    with pytest.raises(CommandError, match="instance_replicated"):
        call_command("instance", "setup-token", stdout=out)


def test_production_without_the_copy_says_what_is_missing(tmp_path, monkeypatch, settings):
    from skeleton.conf.profiles import production_settings

    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "replicated")
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "none.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "none.key"))
    for name in BY_ENV:
        monkeypatch.delenv(name, raising=False)
    base = {
        "env": instance_env(settings.BASE_DIR),
        "BASE_DIR": settings.BASE_DIR,
        "DEBUG": False,
        "SKELETON_INSTANCE_MODE": "replicated",
        "SKELETON_ORGANIZATION_BASE_DOMAIN": "",
        "SKELETON_DEV_APPS": (),
    }
    with pytest.raises(ImproperlyConfigured, match="Modo replicated.*database_url"):
        production_settings(base)


def test_a_node_starts_from_its_copy_with_the_database_down(tmp_path):
    """Production settings of a real process: it lives, and the balancer reads 503 (#1528)."""
    database, key = tmp_path / "instance.sqlite3", tmp_path / "keys" / "master.key"
    write_keys(key, [Fernet.generate_key()])
    values = {
        "DJANGO_SECRET_KEY": "k" * 60,
        "DJANGO_ALLOWED_HOSTS": "node.example.test",
        "DATABASE_URL": "postgres://skeleton_runtime:x@127.0.0.1:1/x",
        "CACHE_URL": "rediscache://127.0.0.1:1/0",
        "SKELETON_CACHE_KEY_PREFIX": "node",
        "EMAIL_URL": "smtp://127.0.0.1:1",
        "DEFAULT_FROM_EMAIL": "a@example.test",
        "SKELETON_PUBLIC_URL": "https://node.example.test",
        "MFA_ENCRYPTION_KEYS": Fernet.generate_key().decode(),
    }
    fernet = load_key(key)
    InstanceStore(database).replace_all(
        {BY_ENV[name].key: (encrypt(fernet, value), True) for name, value in values.items()},
        revision=3,
        source="agent:replicated",
    )
    code = (
        "import django; django.setup()\n"
        "from django.test import Client\n"
        "ask = lambda path: Client(raise_request_exception=False).get(path, secure=True, HTTP_HOST='node.example.test')\n"
        "print(ask('/health/live/').status_code, ask('/health/ready/').status_code)"
    )
    kept = {name: value for name, value in os.environ.items() if name in ("PATH", "HOME", "SYSTEMROOT", "TEMP", "TMP")}
    environ = {
        **kept,
        "DJANGO_SETTINGS_MODULE": "config.settings.production",
        "SKELETON_INSTANCE_MODE": "replicated",
        "SKELETON_INSTANCE_DB": str(database),
        "SKELETON_INSTANCE_KEY_FILE": str(key),
    }
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(  # noqa: S603 - this interpreter and a fixed program
        [sys.executable, "-c", code], cwd=root, env=environ, capture_output=True, text=True, timeout=120, check=False
    )
    assert result.stdout.split() == ["200", "503"], result.stderr[-2000:]


def test_attachments_on_a_local_disk_only_warn(settings):
    """An error would stop the updates of an instance that still has one node: the preparation refuses the next."""
    settings.SKELETON_INSTANCE_MODE = "replicated"
    settings.STORAGES = {
        **settings.STORAGES,
        "skeleton_files": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    }
    settings.SKELETON_FILES_SHARED = False
    assert [problem.id for problem in checks.replicated_problems()] == ["skeleton.W079"]
    settings.SKELETON_FILES_SHARED = True
    assert checks.replicated_problems() == [] == checks.cluster_problems()


def test_the_client_keeps_only_the_closed_shape():
    clean = sanitize_instance_config(
        {
            "revision": 3,
            "applied": "2",
            "pending": ["default_language", "invented", 4],
            "settings": {"default_language": "en", "email_url": "gAAAAtoken", "invented": "x"},
            "failure": {"revision": 3, "node": "node-b", "code": "Bad code!", "at": "x"},
            "applying": {"revision": 3, "node": "node-b", "path": "/secret"},
            "rotation": "explode",
            "nodes": [{"node_id": "node-a", "revision": 3, "alive": 1, "url": "x"}, "x"],
            "key": "x",
        }
    )
    assert clean == {
        "revision": 3,
        "applied": None,
        "pending": ["default_language"],
        "settings": {"default_language": "en", "email_url": None},
        "failure": None,
        "applying": {"revision": 3, "node": "node-b"},
        "rotation": None,
        "rotation_waiting": [],
        "rotated_at": None,
        "nodes": [{"node_id": "node-a", "revision": 3, "alive": False}],
    }
    assert sanitize_cluster({"mode": "cluster", "configuration": "replicated"})["replicated"] is True
    assert sanitize_cluster({"mode": "cluster"})["replicated"] is False
