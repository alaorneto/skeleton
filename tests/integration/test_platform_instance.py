"""Instance configuration at /platform/instance/ (#147): access, read-only env keys, no secrets.

The page writes to the instance SQLite only (no data table); it runs with the PostgreSQL
fixture because the platform guard and the login read identities from the database.
"""

import logging

import pytest
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.instance.store import InstanceStore
from skeleton.instance.writer import write_setting

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Instance-page-Password-2026!"
SECRET = "very-private-smtp-password"


@pytest.fixture
def store(tmp_path, monkeypatch, settings):
    monkeypatch.setenv("SKELETON_INSTANCE_DB", str(tmp_path / "instance.sqlite3"))
    monkeypatch.setenv("SKELETON_INSTANCE_KEY_FILE", str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("DEFAULT_FROM_EMAIL", raising=False)
    monkeypatch.delenv("EMAIL_URL", raising=False)
    write_setting(settings.BASE_DIR, "email_url", f"smtp+tls://user:{SECRET}@smtp.example.test:587", source="test")
    return InstanceStore(tmp_path / "instance.sqlite3")


def login(email, password=PASSWORD):
    client = Client(enforce_csrf_checks=True)
    client.get(reverse("account_login"))
    response = client.post(
        reverse("account_login"),
        {"login": email, "password": password, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    assert response.status_code == 302
    return client


@pytest.fixture
def platform():
    user, _ = bootstrap_identity(
        email="instance-platform@example.test", organization="instance-platform", name="Platform", password=PASSWORD
    )
    return user, login(user.email)


def change(client, key, value, action="set"):
    return client.post(
        reverse("platform:instance-setting"),
        {"key": key, "value": value, "action": action, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )


def test_only_the_platform_reaches_the_page(store, platform):
    from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario

    assert Client().get(reverse("platform:instance")).status_code == 302  # Anonymous: login.
    from django.apps import apps

    if apps.is_installed("examples.notes"):
        from examples.notes.models import Note

        scenario = build_service_scenario(Note, slug="instance-page")
        member = login(scenario.admin_a.email, FIXTURE_PASSWORD)
        assert member.get(reverse("platform:instance")).status_code == 403
        assert change(member, "default_from_email", "x@example.test").status_code == 403
    _, client = platform
    assert client.get(reverse("platform:instance")).status_code == 200


def test_secrets_never_leave_and_changes_are_logged_without_values(store, platform, caplog):
    user, client = platform
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        html = client.get(reverse("platform:instance")).content.decode()
        assert "email_url" in html and SECRET not in html and "••••" in html
        assert change(client, "default_from_email", "ops@example.test\nBcc: x@example.test").status_code == 400
        assert change(client, "default_from_email", "ops@example.test").status_code == 302
        assert change(client, "email_url", "").status_code == 400  # A secret needs a new value.
        assert change(client, "email_url", f"smtp+tls://user:{SECRET}-2@smtp.example.test:587").status_code == 302
    assert store.settings()["default_from_email"][0] == "ops@example.test"
    log = store.changes()
    assert ("default_from_email", "create", f"platform:{user.pk}") in [entry[:3] for entry in log]
    assert SECRET not in repr(log) and SECRET not in caplog.text
    assert SECRET not in store.path.read_bytes().decode("latin-1")
    events = [(getattr(record, "event", None), getattr(record, "reason_code", None)) for record in caplog.records]
    assert ("instance.setting_changed", "set:email_url") in events
    assert change(client, "default_from_email", "", action="clear").status_code == 302
    assert "default_from_email" not in store.settings()


def test_environment_keys_are_read_only(store, platform, monkeypatch):
    _, client = platform
    monkeypatch.setenv("DEFAULT_FROM_EMAIL", "env@example.test")
    html = client.get(reverse("platform:instance")).content.decode()
    # The badge sits in the last column, where editable keys have "Alterar"; not next to the value (#835).
    row = html.split('id="setting-default_from_email"', 1)[1].split('class="setting-row"', 1)[0]
    assert '<span class="setting-toggle"><span class="badge badge-warning">Somente leitura</span></span>' in row
    assert row.count("Somente leitura") == 1 and "Alterar" not in row
    assert change(client, "default_from_email", "ops@example.test").status_code == 409
    assert "default_from_email" not in store.settings()


def test_changes_need_a_recent_authentication(store, platform):
    _, client = platform
    session = client.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    response = change(client, "default_from_email", "ops@example.test")
    assert response.status_code == 302 and response["Location"].startswith(reverse("account_reauthenticate"))
    assert "default_from_email" not in store.settings()
    restart = client.post(
        reverse("platform:instance-restart"), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    )
    assert restart["Location"].startswith(reverse("account_reauthenticate"))


REQUIRED = {
    "secret_key": ("DJANGO_SECRET_KEY", "a-long-secret-key-only-for-this-test-2026-abcdefghijk"),
    "allowed_hosts": ("DJANGO_ALLOWED_HOSTS", "instance.example.test"),
    "database_url": ("DATABASE_URL", "postgres://runtime:pw@db.example.test:5432/skeleton"),
}


def test_required_keys_cannot_be_cleared(store, platform, monkeypatch, settings, caplog):
    """Clearing a key the instance needs to start would lock the site in setup mode (#267)."""
    _, client = platform
    for key, (_env, value) in REQUIRED.items():
        write_setting(settings.BASE_DIR, key, value, source="test")
    for env, _ in REQUIRED.values():
        monkeypatch.delenv(env, raising=False)
    with caplog.at_level(logging.INFO, logger="skeleton.security"):
        for key in REQUIRED:
            assert change(client, key, "", action="clear").status_code == 409, key
    assert set(REQUIRED) <= set(store.settings())
    events = [getattr(record, "reason_code", "") or "" for record in caplog.records]
    assert not [code for code in events if code.startswith("clear:")]


def test_clear_button_only_for_optional_keys(store, platform, monkeypatch, settings):
    _, client = platform
    monkeypatch.delenv("DJANGO_ALLOWED_HOSTS", raising=False)
    write_setting(settings.BASE_DIR, "allowed_hosts", "instance.example.test", source="test")
    write_setting(settings.BASE_DIR, "default_from_email", "ops@example.test", source="test")
    html = client.get(reverse("platform:instance")).content.decode()
    # One block per key, from its anchor (#779).
    rows = {row.split('"', 1)[0]: row for row in html.split('id="setting-')[1:]}
    assert 'value="clear"' not in rows["allowed_hosts"]
    assert 'value="clear"' in rows["default_from_email"] and 'value="clear"' in rows["email_url"]
    assert html.count('value="clear"') == 2  # The two optional keys stored: email_url and default_from_email.


def test_invalid_keyring_is_refused_with_400(store, platform, caplog):
    """A keyring item that is not a Fernet key never reaches the store (#323)."""
    _, client = platform
    refused = "not-a-fernet-key-but-secret-2026"
    with caplog.at_level(logging.INFO):
        response = change(client, "integration_encryption_keys", refused)
    assert response.status_code == 400
    assert refused not in response.content.decode() and refused not in caplog.text
    assert "integration_encryption_keys" not in store.settings()
    assert refused not in repr(store.changes())


KEYRING = "app_secret_encryption_keys"


def generate(client, key=KEYRING, value=""):
    return change(client, key, value, action="generate")


def test_an_empty_keyring_is_generated_once_and_never_shown(store, platform, settings, monkeypatch, caplog):
    """A keyring born after the setup is empty in an old instance: the page creates its first key (#1544)."""
    from skeleton.instance.crypto import decrypt, load_key
    from skeleton.instance.resolve import instance_paths

    user, client = platform
    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS", raising=False)
    row = client.get(reverse("platform:instance")).content.decode().split(f'id="setting-{KEYRING}"', 1)[1]
    assert 'value="generate"' in row.split('class="setting-row"', 1)[0]
    with caplog.at_level(logging.INFO):
        assert generate(client).status_code == 302
    stored, secret = store.settings()[KEYRING]
    key = decrypt(load_key(instance_paths(settings.BASE_DIR)[1]), stored)
    assert secret and len(key) == 44
    html = client.get(reverse("platform:instance")).content.decode()
    assert key not in html and key not in caplog.text and key not in repr(store.changes())
    assert (KEYRING, "create", f"platform:{user.pk}") in [entry[:3] for entry in store.changes()]
    assert f"generate:{KEYRING}" in [getattr(record, "reason_code", None) for record in caplog.records]
    # The key that exists stays: a new one would leave what it ciphered unreadable.
    row = html.split(f'id="setting-{KEYRING}"', 1)[1].split('class="setting-row"', 1)[0]
    assert 'value="generate"' not in row
    again = generate(client)
    assert again.status_code == 409 and "tornaria ilegível" in again.content.decode()
    assert store.settings()[KEYRING][0] == stored


def test_of_two_requests_at_once_only_one_creates_the_key(store, platform, settings, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from skeleton.instance.writer import KeyringExists, generate_keyring

    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS", raising=False)
    barrier = Barrier(4)

    def attempt(number):
        barrier.wait()
        try:
            generate_keyring(settings.BASE_DIR, KEYRING, source=f"test:{number}")
        except KeyringExists:
            return False
        return True

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(attempt, range(4))) == [False, False, False, True]
    assert [entry[:2] for entry in store.changes()].count((KEYRING, "create")) == 1


def test_only_an_empty_keyring_of_the_instance_is_generated(store, platform, monkeypatch):
    _, client = platform
    assert generate(client, "secret_key").status_code in (400, 409)
    assert generate(client, "default_from_email").status_code == 400  # Not a keyring.
    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS", raising=False)
    assert generate(client, value="a-key-somebody-pasted").status_code == 400  # Never dropped in silence.
    monkeypatch.setenv("APP_SECRET_ENCRYPTION_KEYS", "")
    row = client.get(reverse("platform:instance")).content.decode().split(f'id="setting-{KEYRING}"', 1)[1]
    assert 'value="generate"' not in row.split('class="setting-row"', 1)[0]
    assert generate(client).status_code == 409  # The environment rules, even with an empty value.
    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS")
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "cluster")
    refused = generate(client)
    assert refused.status_code == 409 and b"instance_cluster_mode" in refused.content
    assert KEYRING not in store.settings()


def test_generating_a_key_needs_a_recent_authentication(store, platform, monkeypatch):
    _, client = platform
    monkeypatch.delenv("APP_SECRET_ENCRYPTION_KEYS", raising=False)
    session = client.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    assert generate(client)["Location"].startswith(reverse("account_reauthenticate"))
    assert KEYRING not in store.settings()


def test_cluster_mode_makes_the_page_read_only(store, platform, monkeypatch):
    """Cluster mode (#673): every node reads the environment; nothing writes the SQLite here."""
    _, client = platform
    before = store.path.read_bytes()
    monkeypatch.setenv("SKELETON_INSTANCE_MODE", "cluster")
    html = client.get(reverse("platform:instance")).content.decode()
    assert "modo cluster" in html and "Pedir reinício" not in html
    assert 'name="action" value="set"' not in html
    response = change(client, "default_from_email", "ops@example.test")
    assert response.status_code == 409 and b"instance_cluster_mode" in response.content
    restart = client.post(
        reverse("platform:instance-restart"), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    )
    assert restart.status_code == 409
    assert store.path.read_bytes() == before


def test_an_invalid_cache_prefix_is_refused_with_400_without_repeating_it(store, platform, caplog):
    """#675: the prefix of the cache keys is validated on every write."""
    _, client = platform
    refused = "Prefixo Errado Zq9"
    with caplog.at_level(logging.INFO):
        response = change(client, "cache_key_prefix", refused)
    assert response.status_code == 400
    assert refused not in response.content.decode() and refused not in caplog.text
    assert "cache_key_prefix" not in store.settings()
    assert change(client, "cache_key_prefix", "inst-a").status_code == 302
    assert store.settings()["cache_key_prefix"][0] == "inst-a"


def test_restart_is_confirmed_first(store, platform, monkeypatch):
    """The page links to a confirmation; only its POST asks for the restart (#769)."""
    from skeleton.setup import restart

    calls = []
    monkeypatch.setattr(restart, "request_restart", lambda: calls.append("restart") or "manual")
    _, client = platform
    page = client.get(reverse("platform:instance")).content.decode()
    assert f'href="{reverse("platform:instance-restart")}"' in page
    confirmation = client.get(reverse("platform:instance-restart"))
    html = confirmation.content.decode()
    assert confirmation.status_code == 200 and calls == []
    assert (
        '<button type="submit" class="btn btn-danger"><svg ' in html
        and "</svg>Reiniciar agora</button>" in html.replace("\n", "")
    )
    response = client.post(
        reverse("platform:instance-restart"), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
    )
    assert response.status_code == 302 and calls == ["restart"]


def test_sections_filters_and_the_error_on_its_own_row(store, platform):
    """Keys grouped by section, filtered on the server, edited by kind, refused on their own row (#779)."""
    _, client = platform
    html = client.get(reverse("platform:instance")).content.decode()
    assert 'id="grupo-security"' in html and 'id="grupo-messaging"' in html
    trust = html.split('id="setting-trust_proxy"', 1)[1].split("</details>", 1)[0]
    # A boolean is a Sim/Não radio pair, not free text (#958).
    assert 'type="radio" name="value" value="true"' in trust and 'value="false"' in trust
    scanner = html.split('id="setting-files_scanner"', 1)[1].split("</details>", 1)[0]
    assert 'value="clamav"' in scanner and "ClamAV" in scanner  # A closed choice lists its options.
    count = html.split('id="setting-trusted_proxy_count"', 1)[1].split("</details>", 1)[0]
    assert 'type="number"' in count
    filtered = client.get(reverse("platform:instance"), {"q": "proxy"}).content.decode()
    assert 'id="setting-trust_proxy"' in filtered and 'id="setting-email_url"' not in filtered
    by_origin = client.get(reverse("platform:instance"), {"origem": "instance"}).content.decode()
    assert 'id="setting-email_url"' in by_origin and 'id="setting-trust_proxy"' not in by_origin
    # Not hexadecimal, with a space and an accent: it cannot turn up by chance in a UUID or the CSRF token (#808).
    rejected = "três proxies"
    refused = change(client, "trusted_proxy_count", rejected)
    page = refused.content.decode()
    assert refused.status_code == 400
    row = page.split('id="setting-trusted_proxy_count"', 1)
    assert row[0].endswith('<details class="setting-row" ') and row[1].startswith(" open>")
    assert 'id="error-trusted_proxy_count"' in page and rejected not in page
