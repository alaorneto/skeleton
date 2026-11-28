"""Exercise rendered Compose commands and production settings, without a Docker daemon."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from threading import Thread
from wsgiref.simple_server import WSGIRequestHandler, make_server

import pytest
from django.test import RequestFactory, override_settings

ROOT = Path(__file__).resolve().parents[2]
PYTHON = str(ROOT / ".venv/bin/python")


def render(env, *arguments):
    result = subprocess.run(
        ["docker", "compose", *arguments, "config", "--format", "json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


@pytest.fixture
def composition(tmp_path):
    if shutil.which("docker") is None:
        pytest.skip("Renderizar o Compose exige o CLI do Docker.")
    # The production file is an application node of a cluster (#685): its variables and the
    # instance file exported by instance export-env (here nearly empty: the overrides below win).
    instance = tmp_path / "instance.env"
    instance.write_text("SKELETON_PUBLIC_URL=https://production.example.test\n", encoding="utf-8")
    env = dict(
        os.environ,
        POSTGRES_PASSWORD="disposable-pg-password",
        SKELETON_OWNER_DB_PASSWORD="disposableowner",
        SKELETON_RUNTIME_DB_PASSWORD="disposableruntime",
        REDIS_PASSWORD="disposable-redis-password",
        DJANGO_SECRET_KEY="disposable-settings-secret",
        DJANGO_ALLOWED_HOSTS="production.example.test",
        DATABASE_URL="postgres://skeleton_runtime:fixture@127.0.0.1:5433/disposable",
        CACHE_URL="rediscache://:fixture@127.0.0.1:6380/0",
        EMAIL_URL="smtp://localhost:2525",
        DEFAULT_FROM_EMAIL="fixture@example.test",
        MFA_ENCRYPTION_KEYS="dV6nwLEp9c3A8-yiLskMRFbJaUMoXXJ-_SNkrulBj8I=",
        KEYCLOAK_ADMIN_PASSWORD="fixture-only",
        DJANGO_TRUST_PROXY="true",
        DJANGO_CSRF_TRUSTED_ORIGINS="https://frontend.example.test",
        DJANGO_HEALTH_HOST="production.example.test",
        SKELETON_INSTANCE_ENV_FILE=str(instance),
        SKELETON_NODE_ID="node-a",
        SKELETON_CLUSTER_URL="https://node-a.internal:9443",
        SKELETON_CLUSTER_DIR=str(tmp_path),
        SKELETON_RUNTIME_DATABASE_URL="postgres://skeleton_runtime:fixture@db.example.test:5432/skeleton",
        DATA_BIND_ADDRESS="10.0.0.5",
        DATA_CLIENT_CIDR="10.0.1.0/24",
        DATA_TLS_DIR=str(tmp_path),
        POSTGRES_PORT="5433",
        REDIS_PORT="6380",
    )
    return render(env), env


def _self_signed_tls(directory: Path) -> tuple[Path, Path]:
    import datetime
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / "redis.crt"
    key_path = directory / "redis.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


def _free_local_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_rd07_rendered_redis_health_authenticates_real_server(composition, tmp_path):
    import socket

    _, env = composition
    # Redis lives on the data server since #679/#685 and requires TLS (#922).
    config = render(env, "-p", "rd07", "-f", "deploy/data-server/compose.yaml")
    server = shutil.which("redis-server") or str(ROOT / ".private/runtime/redis/redis-8.8.3/src/redis-server")
    cli = shutil.which("redis-cli") or str(ROOT / ".private/runtime/redis/redis-8.8.3/src/redis-cli")
    cert_path, key_path = _self_signed_tls(tmp_path)
    port = _free_local_port()
    process = subprocess.Popen(
        [
            server,
            "--port",
            "0",
            "--bind",
            "127.0.0.1",
            "--tls-port",
            str(port),
            "--tls-cert-file",
            str(cert_path),
            "--tls-key-file",
            str(key_path),
            "--tls-auth-clients",
            "no",
            "--save",
            "",
            "--appendonly",
            "no",
            "--requirepass",
            env["REDIS_PASSWORD"],
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5
        while True:
            if process.poll() is not None:
                pytest.fail(f"Redis fixture failed to start: {process.stderr.read() if process.stderr else ''}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                if time.monotonic() > deadline:
                    pytest.fail("Redis fixture did not open its TLS port in time.")
                time.sleep(0.02)
        command = config["services"]["redis"]["healthcheck"]["test"][1].replace("$$", "$")
        assert "--tls" in command
        command = command.replace("redis-cli", f"{cli} -h 127.0.0.1 -p {port}")
        result = subprocess.run(["/bin/sh", "-c", command], env=env, capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, f"Rendered Redis healthcheck could not authenticate: {result.stderr}"
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_rd08_compose_forwarding_enables_https_and_trusted_csrf_origin(composition):
    config, env = composition
    # Proxy and CSRF origins come from the instance configuration or, as here, from the
    # optional env_file overrides; the rendered environment carries only bootstrap values.
    web = config["services"]["web"]["environment"]
    assert "DJANGO_TRUST_PROXY" not in web and web["DJANGO_SETTINGS_MODULE"] == "config.settings.production"
    env.update(web)
    env.pop("SKELETON_INSTANCE_DB", None)
    env.pop("SKELETON_INSTANCE_KEY_FILE", None)
    code = """
import django; django.setup()
from django.http import HttpResponse
from django.test import RequestFactory
from django.middleware.security import SecurityMiddleware
from django.middleware.csrf import CsrfViewMiddleware, get_token
r=RequestFactory().get('/profile/', HTTP_HOST='production.example.test',HTTP_X_FORWARDED_PROTO='https')
assert SecurityMiddleware(lambda r:HttpResponse('ok'))(r).status_code==200
r=RequestFactory().post('/profile/', HTTP_HOST='production.example.test',HTTP_X_FORWARDED_PROTO='https',HTTP_ORIGIN='https://frontend.example.test')
token=get_token(r);r.COOKIES['csrftoken']=r.META['CSRF_COOKIE'];r.META['HTTP_X_CSRFTOKEN']=token
assert CsrfViewMiddleware(lambda r:HttpResponse('ok')).process_view(r, lambda r:HttpResponse('ok'), (), {}) is None
"""
    result = subprocess.run([PYTHON, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_rd09_rendered_web_health_uses_permitted_production_host(composition):
    from django.core.wsgi import get_wsgi_application

    config, env = composition

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    with override_settings(ALLOWED_HOSTS=["production.example.test"]):
        server = make_server("127.0.0.1", 8000, get_wsgi_application(), handler_class=Quiet)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            command = config["services"]["web"]["healthcheck"]["test"][1:]
            assert command[0] == "python"
            result = subprocess.run([PYTHON, *command[1:]], env=env, capture_output=True, text=True)
            assert result.returncode == 0, "Rendered web healthcheck did not use an allowed Host."
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def test_sbr09_proxy_configuration_keeps_client_ip_buckets_distinct_and_default_safe():
    import environ
    from allauth.core.internal.httpkit import get_client_ip

    from skeleton.api.proxy import proxy_settings

    env = environ.Env()
    configured = proxy_settings(env, values={"DJANGO_TRUST_PROXY": "true", "DJANGO_TRUSTED_PROXY_COUNT": "1"})
    with override_settings(**configured):
        a = RequestFactory().get("/", REMOTE_ADDR="192.0.2.10", HTTP_X_FORWARDED_FOR="198.51.100.1")
        b = RequestFactory().get("/", REMOTE_ADDR="192.0.2.10", HTTP_X_FORWARDED_FOR="198.51.100.2")
        assert get_client_ip(a) == "198.51.100.1"
        assert get_client_ip(b) == "198.51.100.2"
    with override_settings(**proxy_settings(env, values={})):
        assert get_client_ip(a) == "192.0.2.10"
    from django.core.exceptions import ImproperlyConfigured

    with pytest.raises(ImproperlyConfigured):
        proxy_settings(env, values={"DJANGO_TRUSTED_PROXY_COUNT": "1"})


@pytest.mark.parametrize(
    "name",
    [
        "SKELETON_INSTANCE_ENV_FILE",
        "SKELETON_RUNTIME_DATABASE_URL",
        "SKELETON_NODE_ID",
        "SKELETON_CLUSTER_URL",
        "SKELETON_CLUSTER_DIR",
    ],
)
def test_the_production_file_refuses_to_render_without_a_variable_of_the_node(composition, name):
    """#685: an application node never starts half configured; no PostgreSQL nor Redis in the file."""
    config, env = composition
    assert not {"postgres", "redis"} & set(config["services"])
    missing = {key: value for key, value in env.items() if key != name}
    result = subprocess.run(
        ["docker", "compose", "config", "--format", "json"], cwd=ROOT, env=missing, capture_output=True, text=True
    )
    assert result.returncode != 0 and name in result.stderr
