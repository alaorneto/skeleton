"""Help center suite (#1284): collected only with SKELETON_BUNDLED_APPS including docs."""

import pytest
from django.apps import apps

if not apps.is_installed("skeleton.contrib.helpcenter"):
    collect_ignore_glob = ["test_*.py"]

PASSWORD = "Fixture-only-password-2026!"


@pytest.fixture
def helpdesk(skeleton_db):
    """Security fixture with the help center available everywhere and active only in A.

    The default product package may switch the app on in every new organization; B turns it off,
    as its administrator would.
    """
    from django.db import transaction

    from skeleton.system.models import AppInstallation
    from skeleton.tenancy.context import system_context
    from skeleton.testing.applications import activate_app, open_app
    from tools.security_fixtures import build_security_fixture

    fixture = build_security_fixture()
    open_app("skeleton_helpcenter")
    activate_app("skeleton_helpcenter", fixture.a.pk)
    with transaction.atomic(), system_context(reason="fixture:tenant-b", organization_id=fixture.b.pk):
        for record in AppInstallation.all_objects.filter(app_label="skeleton_helpcenter", enabled=True):
            record.enabled = False
            record.save(update_fields={"enabled"})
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
