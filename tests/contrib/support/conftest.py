"""Support tickets suite (#1285): collected only with SKELETON_BUNDLED_APPS including support."""

import pytest
from django.apps import apps

if not apps.is_installed("skeleton.contrib.support"):
    collect_ignore_glob = ["test_*.py"]

PASSWORD = "Fixture-only-password-2026!"


@pytest.fixture
def desk(skeleton_db):
    """Security fixture with the tickets app active in A and B and ``outsider`` as the platform.

    A: ``admin`` administers, ``alice`` and ``bob`` are members. B: ``bob`` administers, ``alice``
    is a member. ``outsider`` has no organization and administers the platform.
    """
    from skeleton.tenancy.context import system_context
    from skeleton.testing.applications import activate_app, open_app
    from tools.security_fixtures import build_security_fixture

    fixture = build_security_fixture()
    open_app("skeleton_support")
    for organization in (fixture.a, fixture.b):
        activate_app("skeleton_support", organization.pk)
    with system_context(reason="test:platform-admin"):
        fixture.outsider.is_staff = fixture.outsider.is_superuser = True
        fixture.outsider.save(update_fields=["is_staff", "is_superuser"])
    return fixture


@pytest.fixture
def login():
    from django.test import Client
    from django.urls import reverse

    def sign_in(user):
        client = Client(enforce_csrf_checks=True)
        client.get(reverse("account_login"))
        response = client.post(
            reverse("account_login"),
            {"login": user.email, "password": PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
        )
        assert response.status_code == 302
        return client

    return sign_in
