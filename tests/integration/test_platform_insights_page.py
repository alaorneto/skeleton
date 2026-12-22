"""/platform/insights/: who owes leads straight to the billing of the organization (#1492)."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from skeleton.insights.models import OrganizationSnapshot
from skeleton.tenancy.context import system_context
from tests import support
from tests.integration.test_platform_update_plans import PASSWORD, admin, auditor_of  # noqa: F401

pytestmark = pytest.mark.usefixtures("skeleton_db")


def snapshot(name, amount, days):
    from skeleton.tenancy.models import Organization

    billing = {
        "currency": "BRL",
        "overdue_amount": amount,
        "access_state": "suspended",
        "oldest_due_at": (timezone.now() - timedelta(days=days, hours=1)).isoformat(),
    }
    with system_context(reason="test:insights-page"):
        organization = Organization.objects.create(name=name, slug=name.lower())
    with system_context(reason="test:insights-page", organization_id=organization.pk):
        OrganizationSnapshot.objects.update_or_create(
            subject_organization_id=organization.pk,
            defaults={
                "name": name,
                "slug": name.lower(),
                "is_active": True,
                "organization_created_at": timezone.now(),
                "billing": billing,
                "refreshed_at": timezone.now(),
            },
        )
    return organization


def test_an_overdue_organization_leads_to_its_billing(admin):  # noqa: F811
    late, later = snapshot("Recente", 100, 2), snapshot("Antiga", 200, 34)
    client = support.login(admin, password=PASSWORD, csrf=False)
    html = client.get(reverse("platform:insights")).content.decode()
    assert reverse("platform:organization-billing", args=[late.pk]) in html and "Ver cobrança" in html
    assert "há 34 dias" in html and "há 2 dias" in html
    assert html.index(reverse("platform:organization-billing", args=[later.pk])) < html.index(
        reverse("platform:organization-billing", args=[late.pk])
    )
    # Without the platform administration the billing page would refuse: no link to it.
    auditor = support.login(auditor_of(admin, "insights-auditor@example.test"), password=PASSWORD, csrf=False)
    html = auditor.get(reverse("platform:insights")).content.decode()
    assert "Recente" in html and "Ver cobrança" not in html
