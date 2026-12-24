"""Both Compose files run the deployment agent (#654): read as text, without Docker.

The rendered configuration is checked again by the CI (``docker compose config``) and the stack
itself by the "Stack Compose em dois nós" job (#685).
"""

import re

import pytest

from tests.unit.test_deploy_hardening import ROOT, compose_blocks

FILES = ("compose.yaml", "compose.sandbox.yaml")
APPLICATION = ("web", "worker", "scheduler")
LAUNCHER = (
    '["python", "-m", "deployment_agent.launcher", "--service", "{service}", "--control", "/control/services", '
    '"--state", "/control-state", "--releases-root", "/releases", "--active", "/releases/current"'
)


@pytest.mark.parametrize("name", FILES)
def test_the_agent_is_the_only_service_with_the_owner_and_nobody_mounts_the_docker_socket(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    _, services = compose_blocks(name)
    assert "docker.sock" not in text and "/var/run/docker" not in text
    assert not {"migrate", "migrator"} & set(services)  # The agent migrates (#652).
    owners = [service for service, block in services.items() if "MIGRATION_DATABASE_URL" in block]
    assert owners == ["agent"]
    if name == "compose.sandbox.yaml":
        assert "SKELETON_MIGRATION_DATABASE_URL: postgres://skeleton_owner:" in services["agent"]
    else:  # The HA node (#685): the owner URL only on a candidate node, given by the operator.
        assert "SKELETON_MIGRATION_DATABASE_URL: ${SKELETON_MIGRATION_DATABASE_URL:-}" in services["agent"]
    for service in APPLICATION:
        assert "MIGRATION_DATABASE_URL" not in services[service], service
        assert "OWNER_DB_PASSWORD" not in services[service], service


@pytest.mark.parametrize("name", FILES)
def test_the_application_services_run_the_active_release_through_the_launcher(name):
    top, services = compose_blocks(name)
    for service in APPLICATION:
        command = next(line for line in services[service].splitlines() if line.startswith("    command:"))
        assert LAUNCHER.format(service=service) in command, (name, service)
        assert "    volumes: *app-volumes\n" in services[service], (name, service)
        assert "build: ." in services[service]  # The runtime image, which carries the launcher.
    volumes = top["x-app-volumes"]
    assert "  - releases:/releases:ro\n" in volumes and "  - control:/control:ro\n" in volumes
    files = "  - files:/files\n" if name == "compose.sandbox.yaml" else "  - ${SKELETON_FILES_SOURCE:-files}:/files\n"
    assert "  - control_state:/control-state\n" in volumes and files in volumes
    environment = top["x-app-environment"]
    for line in (
        "  SKELETON_AGENT_SOCKET: /control/agent.sock\n",
        "  SKELETON_AGENT_TOKEN_FILE: /control/agent.token\n",
        "  SKELETON_MAINTENANCE_MARKER: /control/maintenance\n",
        "  SKELETON_SETUP_SCHEMA: agent\n",
        "  SKELETON_FILES_ROOT: /files\n",
    ):
        assert line in environment, (name, line)


@pytest.mark.parametrize("name", FILES)
def test_the_agent_writes_releases_and_control_and_only_reads_the_launcher_state(name):
    _, services = compose_blocks(name)
    agent = services["agent"]
    assert re.search(r"\n      target: agent\n", agent)
    state = "agent_state" if name == "compose.sandbox.yaml" else "${SKELETON_AGENT_STATE_SOURCE:-agent_state}"
    for mount in ("agent_private:/agent/private", f"{state}:/agent/state", "releases:/releases", "control:/control"):
        assert f"      - {mount}\n" in agent, mount
    assert "      - control_state:/control-state:ro\n" in agent
    assert "agent_private" not in "".join(services[service] for service in APPLICATION)
    # The agent's own code (#772): agent_root, mounted in the agent only (it runs with the owner).
    assert "      - agent_code:/agent/code\n" in agent
    for service, block in services.items():
        assert service == "agent" or "agent_code" not in block, service
    assert (
        "SKELETON_AGENT_PUBLISHER_KEY: ${SKELETON_AGENT_PUBLISHER_KEY:-/opt/agent/publishers/skeleton.pub.pem}" in agent
    )
    assert "SKELETON_AGENT_SOURCE: ${SKELETON_AGENT_SOURCE:-alaorneto/skeleton}" in agent


def test_everything_is_on_in_both_files():
    sandbox, _ = compose_blocks("compose.sandbox.yaml")
    assert "  SKELETON_BUNDLED_APPS: calendar,ledger\n" in sandbox["x-features"]
    assert '  SKELETON_ENABLE_EXAMPLE_APP: "true"\n' in sandbox["x-features"]
    assert '  SKELETON_BILLING_ENABLED: "true"\n' in sandbox["x-features"]
    local, _ = compose_blocks("compose.yaml")
    assert "  SKELETON_BUNDLED_APPS: ${SKELETON_BUNDLED_APPS-calendar,ledger,helpcenter}\n" in local["x-features"]
    assert "  SKELETON_ENABLE_EXAMPLE_APP: ${SKELETON_ENABLE_EXAMPLE_APP:-true}\n" in local["x-features"]
    assert "  SKELETON_BILLING_ENABLED: ${SKELETON_BILLING_ENABLED:-true}\n" in local["x-features"]
    for name in ("compose.yaml", "compose.sandbox.yaml"):
        top, services = compose_blocks(name)
        assert "  <<: *features\n" in top["x-app-environment"]
        assert "      <<: *features\n" in services["agent"]


def test_the_production_file_is_an_application_node_of_a_cluster():
    """#685: no PostgreSQL nor Redis, cluster mode, the launcher waits for the agent."""
    top, services = compose_blocks("compose.yaml")
    assert not {"postgres", "redis"} & set(services)
    assert "  SKELETON_INSTANCE_MODE: cluster\n" in top["x-app-environment"]
    assert "  SKELETON_DRAIN_MARKER: /control/drain\n" in top["x-app-environment"]
    assert (
        "${SKELETON_INSTANCE_ENV_FILE:?" in top["x-instance-env-file"]
        and "required: true" in top["x-instance-env-file"]
    )
    for service in APPLICATION:
        command = next(line for line in services[service].splitlines() if line.startswith("    command:"))
        assert '"--wait-for-agent", "--"' in command, service
        assert "env_file: *instance-env-file" in services[service], service
    agent = services["agent"]
    for line in (
        "SKELETON_COORDINATION_DATABASE_URL: ${SKELETON_COORDINATION_DATABASE_URL:-}",
        "SKELETON_NODE_ID: ${SKELETON_NODE_ID:?",
    ):
        assert line in agent, line
    # The agents talk through the bus in PostgreSQL (#938): no channel, port or certificate.
    for gone in ("SKELETON_CLUSTER_URL", "SKELETON_CLUSTER_DIR", "/run/cluster", "9443", "ports:"):
        assert gone not in agent, gone
    sandbox, sandbox_services = compose_blocks("compose.sandbox.yaml")
    assert {"postgres", "redis"} <= set(sandbox_services)  # The sandbox keeps everything (#685).
    assert "SKELETON_INSTANCE_MODE" not in sandbox["x-app-environment"]


def test_the_images_create_the_volume_mount_points_for_the_service_user():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime = dockerfile.split(" AS runtime\n", 1)[1]
    assert "mkdir -p /files /releases /control /control-state && chown skeleton:skeleton" in runtime
    agent = dockerfile.split(" AS agent\n", 1)[1].split(" AS runtime\n", 1)[0]
    assert "pip install --no-cache-dir --no-deps /core-wheel/*.whl /agent-wheel/*.whl" in agent
    assert "PYTHONPATH" not in agent  # The agent's hooks run without it: the package is installed.
    # The code volume of the self-update (#772) and the entrypoint that picks the volume or the image.
    assert "/agent/code" in agent.split("mkdir -p ", 1)[1].split("\n", 1)[0]
    assert "chmod 755 /agent/code" in agent
    assert 'CMD ["python", "-m", "deployment_agent.entry"]' in agent


def _seconds(value):
    number, unit = re.fullmatch(r"(\d+)([sm])", value).groups()
    return int(number) * (60 if unit == "m" else 1)


@pytest.mark.parametrize("name", FILES)
def test_no_service_waits_for_the_web_and_each_stop_outlasts_its_launchers_grace(name):
    """#1003: the web stays stopped during a maintenance; a stop never cuts the launcher's grace."""
    _, services = compose_blocks(name)
    for service in ("worker", "scheduler"):
        assert "web: {condition: service_healthy}" not in services[service], service
        assert "agent: {condition: service_started}" in services[service], service
    for service in APPLICATION:
        grace = float(re.search(r'"--grace", "(\d+)"', services[service]).group(1))
        period = re.search(r"stop_grace_period: (\w+)", services[service])
        assert period is not None and _seconds(period.group(1)) > grace, service


@pytest.mark.parametrize("name", FILES)
def test_the_agent_is_healthy_only_when_its_socket_accepts_a_connection(name):
    _, services = compose_blocks(name)
    assert "s.connect('/control/agent.sock')" in services["agent"] and "S_ISSOCK" not in services["agent"]


@pytest.mark.parametrize("name", FILES)
def test_the_web_serves_the_maintenance_page_on_its_own_port_while_stopped(name):
    """#1006: the proxy never shows its own 503 while the agent keeps the web stopped."""
    _, services = compose_blocks(name)
    assert '"--maintenance-bind", "0.0.0.0:8000"' in services["web"] and '"--bind", "0.0.0.0:8000"' in services["web"]
    for service in ("worker", "scheduler"):
        assert "--maintenance-bind" not in services[service]
