"""Absolute ``next`` URLs accepted only for an enabled organization address (#486)."""

import pytest

from skeleton.tenancy import site as site_module

ENABLED = {"acme"}


@pytest.fixture(autouse=True)
def sites(settings, monkeypatch):
    settings.SKELETON_ORGANIZATION_BASE_DOMAIN = "example.test"
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    settings.ALLOWED_HOSTS = [".example.test", "testserver"]
    monkeypatch.setattr(site_module, "find_site", lambda label: object() if label in ENABLED else None)


@pytest.mark.parametrize(
    "url",
    ["https://acme.example.test/", "https://acme.example.test/tables/x/?q=1", "https://ACME.example.test/"],
)
def test_accepted(url):
    assert site_module.is_site_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.test/",
        "https://acme.example.test.evil.test/",
        "https://acme.example.test@evil.test/",
        "//evil.test/",
        "//acme.example.test/",
        "https://naoexiste.example.test/",
        "https://desligada.example.test/",
        "http://acme.example.test/",
        "https://www.example.test/",
        "https://acme.example.test:8443/",
        "https://app.example.test/",
        "https://a.b.example.test/",
        "https://acme.example.test\\@evil.test/",
        "https://acme.example.test/\nLocation: https://evil.test/",
        "/tables/x/",
        "",
        None,
    ],
)
def test_refused(url):
    assert not site_module.is_site_url(url)


def test_port_must_match_the_public_url(settings):
    settings.SKELETON_PUBLIC_URL = "http://app.example.test:8000"
    assert site_module.is_site_url("http://acme.example.test:8000/")
    assert not site_module.is_site_url("http://acme.example.test/")


def test_custom_domain_is_accepted_only_for_its_active_organization(settings, monkeypatch):
    import uuid

    from skeleton.tenancy import site_domains

    org_a = uuid.UUID("11111111-2222-4333-8444-555555555555")
    org_b = uuid.UUID("22222222-2222-4333-8444-555555555555")
    settings.SKELETON_ORGANIZATION_CUSTOM_DOMAINS = True
    monkeypatch.setattr(site_domains, "custom_hosts", lambda: {"portal.cliente.test": org_a})
    monkeypatch.setattr(site_module, "site_of", lambda oid: object() if oid == org_a else None)
    assert not site_module.is_site_url("https://portal.cliente.test/tables/x/")
    assert site_module.is_site_url("https://portal.cliente.test/tables/x/", organization_id=org_a)
    assert not site_module.is_site_url("https://portal.cliente.test/tables/x/", organization_id=org_b)
