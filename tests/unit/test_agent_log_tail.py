"""The redacted tail of a run's command logs (#1232): what leaves the agent, and what never does.

Secrets are planted in the environment files, the token files, a URL, an ``Authorization`` header
and ``NAME=value`` lines; each must come out as ``[REDACTED]``. Paths of the agent become
placeholders, and an identifier out of format answers ``not_found`` before any file is touched.
"""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl", reason="O agente de deployment exige fcntl (Linux ou macOS).")

from deployment_agent import oplogs  # noqa: E402
from deployment_agent.server import ControlHandler  # noqa: E402
from deployment_agent.storage import AgentError  # noqa: E402
from tests.unit.agent_helpers import TOKEN, bare_service, exchange_json, http_request, write_private  # noqa: E402

pytestmark = pytest.mark.posix
RUN = "11111111-2222-4333-8444-555555555555"
DATABASE_PASSWORD = "db-pass-PLANTED-1232"
DJANGO_SECRET = "django-secret-PLANTED-0123456789"
SOURCE_TOKEN = "github_pat_PLANTEDsourcetoken0123456789"
HEADER_TOKEN = "header-PLANTED-abcdef0123456789"


@pytest.fixture
def service(tmp_path):
    service = bare_service(tmp_path)
    runtime = write_private(
        tmp_path / "runtime.env",
        f"DATABASE_URL=postgres://skeleton:{DATABASE_PASSWORD}@db:5432/skeleton\n"
        f"SECRET_KEY={DJANGO_SECRET}\nDEBUG=0\nSTATIC_ROOT=/srv/static\n",
    )
    service.config.update(runtime_env_file=runtime, project_root=str(tmp_path / "project"))
    tokens = service.store.root / "source-tokens"
    tokens.mkdir(mode=0o700)
    write_private(tokens / "acme", SOURCE_TOKEN)
    return service


def write_log(service, name, text, run=RUN):
    directory = service.store.root / "logs" / run
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    (directory / name).write_text(text)
    return directory / name


def planted(service):
    return "\n".join(
        (
            "Running migrations:",
            f"  connecting to postgres://skeleton:{DATABASE_PASSWORD}@db:5432/skeleton",
            f"  SECRET_KEY={DJANGO_SECRET}",
            f"  Authorization: Bearer {HEADER_TOKEN}",
            f"  using token {SOURCE_TOKEN}",
            '  {"password": "json-PLANTED-pw", "api_key": "json-PLANTED-key"}',
            "  smtp://mailer:smtp-PLANTED-pw@mail.example/",
            f"  File {service.store.root}/logs/x and {service.config['releases_root']}/5-plan/manage.py",
            "django.db.utils.ProgrammingError: relation does not exist",
        )
    )


def test_planted_secrets_leave_only_as_redacted(service):
    write_log(service, "01-migration_failed.log", planted(service))
    result = oplogs.listing(service, RUN)
    text = result["step"]["text"]
    for secret in (
        DATABASE_PASSWORD,
        DJANGO_SECRET,
        HEADER_TOKEN,
        SOURCE_TOKEN,
        "json-PLANTED-pw",
        "json-PLANTED-key",
        "smtp-PLANTED-pw",
    ):
        assert secret not in text, secret
    assert text.count("[REDACTED]") >= 7
    assert "relation does not exist" in text and "Running migrations:" in text
    assert str(service.store.root) not in text and service.config["releases_root"] not in text
    assert "<storage>/logs/x" in text and "<releases>/5-plan/manage.py" in text


def test_the_answer_names_steps_never_paths(service):
    write_log(service, "01-current_schema_invalid.log", "a\n")
    write_log(service, "02-migration_failed.log", "b\n")
    write_log(service, "notes.txt", "ignored")
    result = oplogs.listing(service, RUN)
    assert [row["name"] for row in result["steps"]] == ["01-current_schema_invalid", "02-migration_failed"]
    assert result["step"]["name"] == "02-migration_failed"
    assert oplogs.listing(service, RUN, "01")["step"]["text"] == "a\n"
    assert str(service.store.root) not in json.dumps(result)


def test_only_the_tail_from_a_whole_line(service):
    lines = [f"line {number:06d} {'x' * 50}" for number in range(3000)]
    write_log(service, "01-build_failed.log", "\n".join(lines) + "\n")
    step = oplogs.listing(service, RUN)["step"]
    assert step["truncated"] is True and len(step["text"].encode()) <= oplogs.TAIL_BYTES
    assert step["text"].startswith("line ") and step["text"].endswith(lines[-1] + "\n")


def test_terminal_control_characters_are_dropped(service):
    write_log(service, "01-build_failed.log", "\x1b[31mred\x1b[0m\x07 done\n")
    assert oplogs.listing(service, RUN)["step"]["text"] == "red done\n"


def test_without_the_secrets_no_text_leaves(service, tmp_path):
    write_log(service, "01-migration_failed.log", planted(service))
    service.config["migration_env_file"] = str(tmp_path / "missing.env")
    result = oplogs.listing(service, RUN)
    assert result["redaction"] == "unavailable" and result["step"] is None
    assert [row["name"] for row in result["steps"]] == ["01-migration_failed"]


@pytest.mark.parametrize("value", ["../active", "not-a-uuid", "", None, RUN.upper() + "x"])
def test_an_identifier_out_of_format_is_not_found_before_any_file(service, value, monkeypatch):
    monkeypatch.setattr(oplogs, "steps", lambda directory: pytest.fail("no file is read"))
    with pytest.raises(AgentError) as raised:
        oplogs.listing(service, value)
    assert (raised.value.code, raised.value.status) == ("not_found", 404)


@pytest.mark.parametrize("step", ["1", "001", "../x", 3])
def test_a_step_out_of_format_is_not_found(service, step):
    write_log(service, "01-build_failed.log", "x\n")
    with pytest.raises(AgentError, match="not_found"):
        oplogs.listing(service, RUN, step)


def test_a_run_without_logs_or_a_missing_step_is_not_found(service):
    with pytest.raises(AgentError, match="not_found"):
        oplogs.listing(service, RUN)
    write_log(service, "01-build_failed.log", "x\n")
    with pytest.raises(AgentError, match="not_found"):
        oplogs.listing(service, RUN, "02")


def test_a_planted_link_is_never_followed(service, tmp_path):
    secret = tmp_path / "elsewhere.log"
    secret.write_text("outside\n")
    directory = service.store.root / "logs" / RUN
    directory.mkdir(parents=True, mode=0o700)
    (directory / "01-build_failed.log").symlink_to(secret)
    assert oplogs.listing(service, RUN) == {"id": RUN, "steps": [], "redaction": "ok", "step": None}


# ---------------------------------------------------------------------------- the socket route


@pytest.fixture
def server(tmp_path):
    calls = []

    def operation_logs(run_id, step=None):
        calls.append((run_id, step))
        return {"id": run_id, "steps": [], "redaction": "ok", "step": None}

    service = SimpleNamespace(
        config={"token_file": write_private(tmp_path / "control-token", TOKEN)},
        operation_logs=operation_logs,
        operation=lambda operation_id: pytest.fail("not the operation route"),
    )
    tickets = SimpleNamespace(issue=lambda operation_id: None)
    return SimpleNamespace(server=SimpleNamespace(service=service, tickets=tickets), calls=calls)


def test_the_route_reaches_the_logs_with_or_without_a_step(server):
    assert exchange_json(ControlHandler, server.server, http_request("GET", f"/operations/{RUN}/logs"))[0] == 200
    assert exchange_json(ControlHandler, server.server, http_request("GET", f"/operations/{RUN}/logs/02"))[0] == 200
    assert server.calls == [(RUN, None), (RUN, "02")]


def test_the_route_refuses_anything_longer(server):
    status, body = exchange_json(ControlHandler, server.server, http_request("GET", f"/operations/{RUN}/logs/02/x"))
    assert (status, body) == (404, {"error": "not_found"}) and server.calls == []
