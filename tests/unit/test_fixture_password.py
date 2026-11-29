"""The password of the fixtures never fails the password validators (#994)."""

import secrets
import string

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from skeleton.testing.people import FIXTURE_PASSWORD, draw_fixture_password


def test_the_drawn_password_is_never_similar_to_a_long_email():
    user_model = get_user_model()
    emails = ["admin-a@flow-service.example.test", "member-b@notifications-delivery.example.test"]
    for password in [FIXTURE_PASSWORD, *(draw_fixture_password() for _ in range(200))]:
        assert len(password) >= 24 and not password.isdigit()
        drawn = "".join(secrets.choice(string.ascii_lowercase + "-") for _ in range(30))
        for email in [*emails, f"{drawn}@{drawn[::-1]}.example.test", "person7@org2.example.test"]:
            validate_password(password, user_model(email=email))
