"""The fixed cost of an authenticated page (#1168): SQL statements of the dashboard and the profile.

Before #1168 the dashboard ran 31 statements and the profile 15 (``tools/page_cost.py``); the
ceilings below keep the 30% cut. A page that needs more is a reason to look, not to raise them.
"""

import pytest
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from tests import support
from tools.page_cost import measure, render

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Request-cost-Password-2026!"
CEILINGS = {"dashboard": 21, "profile": 10}


def test_the_dashboard_and_the_profile_stay_under_their_statements(subtests):
    user, organization = bootstrap_identity(
        email="cost@example.test", organization="cost", name="Cost", password=PASSWORD
    )
    client = support.login(user, password=PASSWORD, csrf=False)
    pages = {
        "dashboard": reverse("web:dashboard", kwargs={"organization_id": organization.pk}),
        "profile": reverse("web:profile"),
    }
    for name, path in pages.items():
        with subtests.test(name):
            cost = measure(client, path, repeat=1)
            assert cost.status == 200
            assert cost.statements <= CEILINGS[name], render(cost, sql=True)
