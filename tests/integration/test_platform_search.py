"""Search of the platform administration: header box and Ctrl K palette on /platform/ (#1276)."""

from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from skeleton.accounts.platform import grant_platform_role
from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy.context import request_context, system_context
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Platform-search-Password!1276"


def person(email):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:platform-search-person"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


@pytest.fixture
def setup():
    admin, organization = bootstrap_identity(
        email="search-admin@example.test", organization="busca-acme", name="Busca Acme", password=PASSWORD
    )
    auditor = person("search-auditor@example.test")
    member = person("search-member@example.test")
    with request_context(actor=admin, request_id=uuid4(), source="test:platform-search"):
        grant_platform_role(actor=admin, user=auditor, role="auditor")
    return {"admin": admin, "organization": organization, "auditor": auditor, "member": member}


def csrf_client(user):
    return support.login(user, password=PASSWORD)


def post(client, name, term):
    return client.post(reverse(name), {"q": term, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def test_platform_search_by_post_only_and_by_guard(setup, subtests):
    admin = csrf_client(setup["admin"])
    with subtests.test("the header box and the palette point to the platform's search on /platform/"):
        page = admin.get(reverse("platform:organizations")).content.decode()
        assert f'action="{reverse("platform:search")}"' in page
        assert f'data-palette-url="{reverse("platform:search-palette")}"' in page
    with subtests.test("GET never searches, whatever its query string"):
        body = admin.get(reverse("platform:search") + "?q=Busca").content.decode()
        assert 'id="platform-search-group-' not in body and 'value="Busca"' not in body
    with subtests.test("POST without the CSRF token is refused"):
        assert admin.post(reverse("platform:search"), {"q": "Busca"}).status_code == 403
        assert admin.post(reverse("platform:search-palette"), {"q": "Busca"}).status_code == 403
    with subtests.test("the administrator finds organizations, people and screens"):
        body = post(admin, "platform:search", "busca").content.decode()
        assert "Busca Acme" in body and reverse("platform:organization", args=[setup["organization"].pk]) in body
        assert "search-admin@example.test" in post(admin, "platform:search", "search-admin").content.decode()
        palette = post(admin, "platform:search-palette", "jobs").content.decode()
        assert 'role="option"' in palette and reverse("platform:jobs") in palette
        assert "Nova organização" in strip_tags(post(admin, "platform:search-palette", "nova org").content.decode())
    with subtests.test("accents do not matter for the screens"):
        assert reverse("platform:instance") in post(admin, "platform:search-palette", "configuracao").content.decode()
    with subtests.test("a term out of 2..200 characters is refused"):
        assert post(admin, "platform:search", "a").status_code == 400
        assert "Use de 2 a 200 caracteres." in post(admin, "platform:search-palette", "a").content.decode()


def test_platform_search_negative(setup, subtests):
    auditor = csrf_client(setup["auditor"])
    with subtests.test("a limited role sees only the screens it can open, never organizations or people"):
        body = post(auditor, "platform:search", "busca").content.decode()
        assert reverse("platform:organization", args=[setup["organization"].pk]) not in body
        assert "search-admin@example.test" not in post(auditor, "platform:search", "search-admin").content.decode()
        palette = post(auditor, "platform:search-palette", "audit").content.decode()
        assert reverse("platform:audit") in palette
        assert reverse("platform:jobs") not in post(auditor, "platform:search-palette", "jobs").content.decode()
        assert "Nova organização" not in strip_tags(post(auditor, "platform:search-palette", "nova").content.decode())
    member = csrf_client(setup["member"])
    with subtests.test("a person without a platform role gets 403 and no platform search in the shell"):
        assert post(member, "platform:search", "busca").status_code == 403
        assert post(member, "platform:search-palette", "busca").status_code == 403
        dashboard = member.get(reverse("account_email")).content.decode()
        assert reverse("platform:search") not in dashboard
