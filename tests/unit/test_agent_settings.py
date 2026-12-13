"""The agent's operational settings changed from the screen (#1238): closed list, checks, CAS and precedence."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import settings  # noqa: E402
from deployment_agent.config import Config  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import agent_config  # noqa: E402

pytestmark = pytest.mark.posix
ACTOR = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def service(tmp_path):
    path = agent_config(tmp_path, auto_rollback=True, update_check_interval=3600)
    Path(json.loads(path.read_text())["storage_root"]).mkdir(mode=0o700)
    return SimpleNamespace(config=Config.load(path), path=path)


def rows(service):
    return {row["key"]: row for row in settings.listing(service)["settings"]}


def test_the_listing_says_the_value_in_force_and_where_it_comes_from(service):
    found = rows(service)
    assert set(found) == set(settings.EDITABLE)
    assert (found["auto_rollback"]["value"], found["auto_rollback"]["origin"]) == (True, "file")
    assert (found["update_check_interval"]["value"], found["update_check_interval"]["origin"]) == (3600, "file")
    assert (found["backup"]["value"], found["backup"]["origin"]) == ({"mode": "pg_dump"}, "default")
    assert settings.listing(service)["revision"] == 0


def test_a_change_counts_at_once_survives_a_restart_and_never_touches_agent_json(service):
    before = service.path.read_bytes()
    result = settings.update(service, "auto_rollback", False, revision=0, actor_id=ACTOR)
    assert service.config.get("auto_rollback") is False  # The next operation reads it, no restart.
    assert result["revision"] == 1 and rows(service)["auto_rollback"]["origin"] == "screen"
    [entry] = result["history"]
    assert (entry["key"], entry["from"], entry["to"], entry["actor_id"]) == ("auto_rollback", True, False, ACTOR)
    assert service.path.read_bytes() == before
    stored = Path(service.config["storage_root"]) / "settings.json"
    assert oct(stored.stat().st_mode & 0o777) == "0o600"
    assert Config.load(service.path).get("auto_rollback") is False  # Laid over the file at the next start.
    settings.update(service, "auto_rollback", None, revision=1, actor_id=ACTOR)  # Back to the file.
    assert service.config.get("auto_rollback") is True and rows(service)["auto_rollback"]["origin"] == "file"


def test_two_edits_with_the_same_revision_only_one_wins(service):
    settings.update(service, "update_check_interval", 7200, revision=0, actor_id=ACTOR)
    with pytest.raises(AgentError, match="settings_conflict"):
        settings.update(service, "update_check_interval", 1800, revision=0, actor_id=ACTOR)
    assert service.config.get("update_check_interval") == 7200


@pytest.mark.parametrize(
    ("key", "value", "code"),
    [
        ("allow_version_jumps", True, "setting_not_editable"),
        ("approved_publishers", {}, "setting_not_editable"),
        ("storage_root", "/tmp/x", "setting_not_editable"),
        ("auto_rollback", "yes", "invalid_auto_rollback"),
        ("update_check_interval", 60, "invalid_update_check_interval"),
        ("update_check_interval", 10**9, "invalid_update_check_interval"),
        ("update_check_interval", True, "invalid_update_check_interval"),
        ("rehearsal_max_bytes", 10, "invalid_rehearsal_max_bytes"),
        ("recovery_paths", ["media"], "invalid_recovery_path"),
        ("recovery_paths", ["/srv/media/../../etc"], "invalid_recovery_path"),
        ("recovery_paths", ["/etc"], "recovery_path_forbidden"),
        ("recovery_paths", ["/"], "recovery_path_forbidden"),
        ("backup", {"mode": "external"}, "external_backup_not_acknowledged"),
        ("backup", {"mode": "s3"}, "invalid_backup_config"),
        ("backup", {"mode": "pg_dump", "path": "/x"}, "invalid_backup_config"),
    ],
)
def test_a_key_off_the_list_or_a_bad_value_is_refused_with_the_reason(service, key, value, code):
    with pytest.raises(AgentError) as refused:
        settings.update(service, key, value, revision=0, actor_id=ACTOR)
    assert refused.value.code == code
    assert settings.listing(service)["revision"] == 0


def test_a_recovery_path_cannot_reach_the_agent_private_state(service, tmp_path):
    for path in (service.config["storage_root"], str(tmp_path), service.config["releases_root"] + "/x"):
        with pytest.raises(AgentError, match="recovery_path_forbidden"):
            settings.update(service, "recovery_paths", [path], revision=0, actor_id=ACTOR)
    result = settings.update(service, "recovery_paths", ["/srv/media"], revision=0, actor_id=ACTOR)
    assert rows(service)["recovery_paths"]["value"] == ["/srv/media"] and result["revision"] == 1
    assert (
        settings.update(
            service, "backup", {"mode": "external", "acknowledge_continuous_backup": True}, revision=1, actor_id=ACTOR
        )["revision"]
        == 2
    )


def test_a_bad_stored_value_is_left_out_at_the_start_and_never_stops_the_agent(service, capsys):
    stored = Path(service.config["storage_root"]) / "settings.json"
    stored.write_text(
        json.dumps(
            {"revision": 4, "values": {"auto_rollback": False, "allow_version_jumps": True, "update_check_interval": 5}}
        )
    )
    stored.chmod(0o600)
    loaded = Config.load(service.path)
    assert loaded.get("auto_rollback") is False
    assert "allow_version_jumps" not in loaded.values and loaded.get("update_check_interval") == 3600
    assert "agent.settings_ignored" in capsys.readouterr().err
    stored.write_text("{")
    assert Config.load(service.path).get("auto_rollback") is True  # Unreadable: the file's values.


def test_the_socket_route_checks_the_fields(service):
    from deployment_agent.server import ControlHandler

    handler = SimpleNamespace(server=SimpleNamespace(service=service))
    with pytest.raises(AgentError, match="unknown_fields"):
        ControlHandler._settings_set(handler, {"key": "auto_rollback", "value": False, "revision": 0, "path": "/x"})
    with pytest.raises(AgentError, match="setting_not_editable"):
        ControlHandler._settings_set(handler, {"key": "python", "value": "/bin/sh", "revision": 0, "actor_id": ACTOR})
    result = ControlHandler._settings_set(
        handler, {"key": "auto_rollback", "value": False, "revision": 0, "actor_id": ACTOR}
    )
    assert result["revision"] == 1
