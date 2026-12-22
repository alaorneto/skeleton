"""External integrations in the manifest (#1201-#1204): exact hosts, secrets, inbound webhooks, public links.

And the permanent public links that read their query (#1404).
"""

import json

import pytest

from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.packaging.limits import APP_INTEGRATIONS_CORE_MINIMUM, INSTANCE_SECRETS_CORE_MINIMUM
from skeleton.system.packaging.manifest import (
    CONNECTION_STEPS_CORE_MINIMUM,
    MANY_OUTBOUND_HOSTS_CORE_MINIMUM,
    PERMANENT_PUBLIC_LINKS_CORE_MINIMUM,
    POSTING_PUBLIC_LINKS_CORE_MINIMUM,
    outbound_host_port,
)
from skeleton.versioning import version_satisfies


def manifest(**runtime):
    value = manifest_template(
        app_id="org.test.provider", app_label="acme_provider", package_name="acme_provider", publisher="test-publisher"
    )
    value["runtime"].update(runtime)
    return json.loads(canonical_json(value))


SECRET = {"name": "api_token", "label": "Token da API", "help_text": "Fornecido pelo provedor."}


def test_the_four_keys_are_accepted_and_read_into_the_registry():
    accepted = validate_manifest(
        manifest(
            outbound_hosts=["api.provider.example", "hooks.provider.example:8443"],
            secret_fields=[SECRET],
            inbound_webhooks=[{"code": "status", "label": "Status de mensagens"}],
            public_links=[{"scope": "confirm", "label": "Confirmar"}, {"scope": "sign"}],
        )
    )
    assert accepted["runtime"]["outbound_hosts"] == ["api.provider.example", "hooks.provider.example:8443"]
    assert outbound_host_port("api.provider.example") == ("api.provider.example", 443)
    assert outbound_host_port("hooks.provider.example:8443") == ("hooks.provider.example", 8443)
    assert APP_INTEGRATIONS_CORE_MINIMUM == "0.22.0"


@pytest.mark.parametrize(
    "host",
    [
        "*.provider.example",  # Wildcard.
        "*",
        "https://api.provider.example",  # Scheme.
        "api.provider.example/v1",  # Path.
        "user@api.provider.example",  # Credentials.
        "10.0.0.1",  # IP literal.
        "[::1]",
        "127.0.0.1:443",
        "localhost",  # A single label.
        "API.provider.example",  # Exact lowercase names only.
        "api.provider.example:0",  # Invalid port.
        "api.provider.example:65536",
        "api.provider.example:080",
        "api.provider.example:",
        "api..provider.example",
        "-api.provider.example",
        "",
        42,
    ],
)
def test_wildcards_schemes_addresses_and_invalid_ports_are_refused(host):
    with pytest.raises(PackageError, match="outbound_hosts"):
        validate_manifest(manifest(outbound_hosts=[host]))


def test_host_list_shape_is_refused():
    for value in ([], "api.provider.example", ["api.provider.example", "api.provider.example:443"]):
        with pytest.raises(PackageError, match="outbound_hosts"):
            validate_manifest(manifest(outbound_hosts=value))


def hosts(count):
    return [f"s{number}.provider.example" for number in range(count)]


def test_a_provider_with_a_host_per_state_fits():
    """#1476: up to 64 exact hosts; one more is refused."""
    assert len(validate_manifest(manifest(outbound_hosts=hosts(64)))["runtime"]["outbound_hosts"]) == 64
    with pytest.raises(PackageError, match="1 to 64 hosts"):
        validate_manifest(manifest(outbound_hosts=hosts(65)))


@pytest.mark.parametrize(
    "secrets",
    [
        [{**SECRET, "name": "Api-Token"}],  # Invalid name.
        [{**SECRET, "name": "1token"}],
        [{**SECRET, "name": "a" * 41}],
        [SECRET, SECRET],  # Repeated.
        [{"name": "api_token"}],  # No label.
        [{**SECRET, "extra": True}],  # Unknown key.
        [{**SECRET, "help_text": "x" * 501}],
        [],
        [{**SECRET, "scope": "platform"}],  # Unknown scope (#1208).
        [{**SECRET, "scope": "Instance"}],
        [{**SECRET, "scope": None}],
        [SECRET, {**SECRET, "scope": "instance"}],  # One name, two scopes.
    ],
)
def test_secret_names_that_are_invalid_or_repeated_are_refused(secrets):
    with pytest.raises(PackageError):
        validate_manifest(manifest(secret_fields=secrets))


def test_a_secret_is_of_the_organization_or_of_the_instance():
    from skeleton.system.app_registry import SecretField

    accepted = validate_manifest(
        manifest(
            secret_fields=[
                SECRET,
                {"name": "webhook_secret", "label": "Segredo do app do provedor", "scope": "instance"},
                {"name": "account_id", "label": "Conta", "scope": "organization"},
            ]
        )
    )
    scopes = {entry["name"]: entry.get("scope", "organization") for entry in accepted["runtime"]["secret_fields"]}
    assert scopes == {"api_token": "organization", "webhook_secret": "instance", "account_id": "organization"}
    assert SecretField("api_token", "Token").scope == "organization"
    assert INSTANCE_SECRETS_CORE_MINIMUM == "0.23.0"


def test_a_secret_cannot_share_the_name_of_a_configuration_field():
    value = manifest(secret_fields=[{**SECRET, "name": "heading"}])
    value["runtime"]["configuration_fields"] = [{"name": "heading", "type": "str", "default": "x", "max_length": 20}]
    with pytest.raises(PackageError, match="configuration field"):
        validate_manifest(json.loads(canonical_json(value)))


@pytest.mark.parametrize(
    ("key", "entries"),
    [
        ("inbound_webhooks", [{"code": "Status", "label": "x"}]),
        ("inbound_webhooks", [{"code": "status"}]),  # A webhook has a label.
        ("inbound_webhooks", [{"code": "status", "label": "x"}, {"code": "status", "label": "y"}]),
        ("inbound_webhooks", [{"code": f"c{index}", "label": "x"} for index in range(9)]),
        ("public_links", [{"scope": "confirm.read"}]),
        ("public_links", [{"scope": "confirm"}, {"scope": "confirm"}]),
        ("public_links", [{"scope": "confirm", "handler": "x"}]),
        ("public_links", [{"scope": "verify", "permanent": "yes"}]),
        ("public_links", [{"scope": "verify", "query": "code"}]),
        ("public_links", [{"scope": "verify", "query": []}]),
        ("public_links", [{"scope": "verify", "query": ["a", "b", "c", "d", "e", "f"]}]),
        ("public_links", [{"scope": "verify", "query": ["code", "code"]}]),
        ("public_links", [{"scope": "verify", "query": ["secret-code"]}]),
        ("public_links", [{"scope": "verify", "query": ["1code"]}]),
        ("public_links", [{"scope": "verify", "query": [7]}]),
        # A kiosk (#1453): accepts_post only on a permanent scope, failure_limit only with it.
        ("public_links", [{"scope": "kiosk", "accepts_post": True}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "accepts_post": "yes"}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "failure_limit": 5}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "accepts_post": True, "failure_limit": 0}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "accepts_post": True, "failure_limit": 101}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "accepts_post": True, "failure_limit": True}]),
        ("public_links", [{"scope": "kiosk", "permanent": True, "accepts_post": True, "failure_limit": "5"}]),
    ],
)
def test_invalid_webhook_codes_and_link_scopes_are_refused(key, entries):
    with pytest.raises(PackageError):
        validate_manifest(manifest(**{key: entries}))


def test_a_permanent_scope_that_reads_its_query_is_accepted():
    links = [
        {"scope": "confirm"},
        {"scope": "verify", "label": "Conferir", "permanent": True, "query": ["_format", "_secretCode"]},
    ]
    accepted = validate_manifest(manifest(public_links=links))
    assert accepted["runtime"]["public_links"] == links
    assert PERMANENT_PUBLIC_LINKS_CORE_MINIMUM == "0.33.0"


def test_a_permanent_scope_that_takes_a_form_is_accepted():
    links = [
        {"scope": "kiosk", "permanent": True, "accepts_post": True, "failure_limit": 100},
        {"scope": "panel", "permanent": True, "accepts_post": False},
    ]
    accepted = validate_manifest(manifest(public_links=links))
    assert accepted["runtime"]["public_links"] == links
    assert POSTING_PUBLIC_LINKS_CORE_MINIMUM == "0.37.0"


WEBHOOK = {"code": "status", "label": "Status de mensagens"}
STEPS = [
    {"title": "Crie a conta no provedor", "detail": "Use o e-mail da organização."},
    {"title": "Cole o endereço no painel do provedor", "webhook": "status"},
    {"title": "Grave a chave", "secret": "api_token"},
]


def test_the_connection_steps_point_only_to_what_the_app_declares():
    declared = {"secret_fields": [SECRET], "inbound_webhooks": [WEBHOOK]}
    accepted = validate_manifest(manifest(**declared, connection_steps=STEPS))
    assert accepted["runtime"]["connection_steps"] == STEPS
    assert CONNECTION_STEPS_CORE_MINIMUM == "0.42.0"
    refused = [
        [],
        [{"title": "Passo"}] * 9,
        [{"detail": "Sem título"}],
        [{"title": "Passo", "url": "https://provider.example"}],
        [{"title": "Passo", "webhook": "outro"}],
        [{"title": "Passo", "secret": "outra"}],
        [{"title": "Passo", "secret": ["api_token"]}],
        [{"title": "Passo", "webhook": "status", "secret": "api_token"}],
        [{"title": "Um", "webhook": "status"}, {"title": "Dois", "webhook": "status"}],
    ]
    for steps in refused:
        with pytest.raises(PackageError):
            validate_manifest(manifest(**declared, connection_steps=steps))
    # A secret of the instance is the platform's: the organization has nothing to do about it.
    instance = {**declared, "secret_fields": [{**SECRET, "scope": "instance"}]}
    with pytest.raises(PackageError):
        validate_manifest(manifest(**instance, connection_steps=STEPS))


@pytest.mark.posix
def test_the_build_raises_the_floor_of_an_app_with_integrations(tmp_path):
    from skeleton.system.packages import build_package, initialize_keys, validate_package

    root = tmp_path / "source"
    root.mkdir()
    (root / "__init__.py").write_text("")
    (root / "apps.py").write_text(
        "from django.apps import AppConfig\nclass DemoConfig(AppConfig):\n"
        '    name = __package__\n    label = "acme_provider"\n'
    )
    (root / "docs").mkdir()
    (root / "docs/spec.md").write_text("## Contract\nHosts.\n## Acceptance\nHosts.\n")
    (root / "docs/adr.md").write_text("## Context\nHosts.\n## Decision\nHosts.\n## Consequences\nHosts.\n")
    # A new publication declares its service API (build_package refuses one without it).
    (root / "service_api.py").write_text("class DemoService:\n    pass\n")
    (root / "docs/service-api.md").write_text(
        "## Serviços\nDemoService.\n## DTOs\nNenhum.\n## Histórico de versões\n0.1.0.\n", encoding="utf-8"
    )
    value = manifest_template(
        app_id="org.test.provider",
        app_label="acme_provider",
        package_name="acme_provider",
        publisher="test-publisher",
        app_config_class="DemoConfig",
        service_classes=["DemoService"],
    )
    value["runtime"]["outbound_hosts"] = ["api.provider.example"]
    value["compatibility"]["skeleton"] = ">=0.9.0,<1.0.0"
    path = root / "manifest.json"
    path.write_bytes(canonical_json(value))
    private, public = initialize_keys(tmp_path / "private.pem", tmp_path / "public.pem")
    package = build_package(root, path, tmp_path / "provider.skapp", private)
    published = validate_package(package, {"test-publisher": public}).manifest
    assert version_satisfies(APP_INTEGRATIONS_CORE_MINIMUM, published["compatibility"]["skeleton"])
    assert not version_satisfies("0.21.0", published["compatibility"]["skeleton"])
    # A secret of the instance (#1208) raises it to the core that stores one.
    value["runtime"]["secret_fields"] = [{**SECRET, "scope": "instance"}]
    path.write_bytes(canonical_json(value))
    package = build_package(root, path, tmp_path / "provider-instance.skapp", private)
    published = validate_package(package, {"test-publisher": public}).manifest
    assert version_satisfies(INSTANCE_SECRETS_CORE_MINIMUM, published["compatibility"]["skeleton"])
    assert not version_satisfies("0.22.0", published["compatibility"]["skeleton"])
    # A permanent public link that reads its query (#1404) raises it to the core that serves one.
    value["runtime"]["public_links"] = [{"scope": "verify", "permanent": True, "query": ["code"]}]
    path.write_bytes(canonical_json(value))
    package = build_package(root, path, tmp_path / "provider-permanent.skapp", private)
    published = validate_package(package, {"test-publisher": public}).manifest
    assert version_satisfies(PERMANENT_PUBLIC_LINKS_CORE_MINIMUM, published["compatibility"]["skeleton"])
    assert not version_satisfies("0.32.0", published["compatibility"]["skeleton"])
    # One that takes a form (#1453), to the core that answers its POST.
    value["runtime"]["public_links"] = [{"scope": "kiosk", "permanent": True, "accepts_post": True}]
    path.write_bytes(canonical_json(value))
    package = build_package(root, path, tmp_path / "provider-kiosk.skapp", private)
    published = validate_package(package, {"test-publisher": public}).manifest
    assert version_satisfies(POSTING_PUBLIC_LINKS_CORE_MINIMUM, published["compatibility"]["skeleton"])
    assert not version_satisfies("0.36.0", published["compatibility"]["skeleton"])
    # The steps to connect the app (#1486), to the core that shows them.
    value["runtime"]["connection_steps"] = [{"title": "Crie a conta no provedor"}]
    path.write_bytes(canonical_json(value))
    package = build_package(root, path, tmp_path / "provider-steps.skapp", private)
    published = validate_package(package, {"test-publisher": public}).manifest
    assert version_satisfies(CONNECTION_STEPS_CORE_MINIMUM, published["compatibility"]["skeleton"])
    assert not version_satisfies("0.41.0", published["compatibility"]["skeleton"])
    del value["runtime"]["connection_steps"]
    # More than 16 hosts (#1476), to the core that accepts them; 16 keep the floor.
    for count, accepted in ((16, True), (17, False)):
        value["runtime"]["outbound_hosts"] = hosts(count)
        path.write_bytes(canonical_json(value))
        package = build_package(root, path, tmp_path / f"provider-{count}.skapp", private)
        published = validate_package(package, {"test-publisher": public}).manifest
        assert version_satisfies(MANY_OUTBOUND_HOSTS_CORE_MINIMUM, published["compatibility"]["skeleton"])
        assert version_satisfies("0.39.0", published["compatibility"]["skeleton"]) is accepted
