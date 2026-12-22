"""Base packages and add-ons of an organization (#1032).

PostgreSQL with the runtime role. The apps follow the union of the packages in force; members
and storage follow the allowance of the base package plus the add-ons; without a policy every
change is now, with one the change is scheduled and ``apply_due`` applies it on time.
"""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from skeleton.accounts.services import bootstrap_identity
from skeleton.common import packages as hooks
from skeleton.common.exceptions import QuotaLimitExceeded
from skeleton.system import app_registry, availability, bundles, product_packages
from skeleton.tenancy.context import request_context, system_context
from skeleton.tenancy.models import Organization

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.closed_app_defaults, pytest.mark.needs_example_app]
PASSWORD = "Packages-Password!1032"
NOTES = "example_notes"
BASE = "example_base"
MB = product_packages.MB


@pytest.fixture
def setup(monkeypatch, settings):
    from django.urls import get_resolver

    # Load the URLconf before the stand-in exists: built with it, the URLs of the worker would
    # keep a route for it (with the namespace of Notes) after the test.
    get_resolver().url_patterns  # noqa: B018 - forces the import
    notes = app_registry.get_app(NOTES)
    base = replace(
        notes, app_label=BASE, app_id="org.example.base-stand-in", label="Base", dependencies=(), canonical=None
    )
    monkeypatch.setitem(app_registry._manifests, BASE, base)
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    settings.SKELETON_FILES_ORG_QUOTA_BYTES = None
    platform, org_a = bootstrap_identity(
        email="packages-platform@example.test", organization="packages-a", name="A", password=PASSWORD
    )
    owner_b, org_b = bootstrap_identity(
        email="packages-b@example.test", organization="packages-b", name="B", password=PASSWORD
    )
    with system_context(reason="test:packages-demote"):
        owner_b.is_staff = owner_b.is_superuser = False
        owner_b.save(update_fields=["is_staff", "is_superuser"])
    for label in (BASE, NOTES):
        as_platform(
            platform,
            lambda label=label: availability.set_app_availability(label, user=platform, mode="selected", revision=0),
        )
    essencial = save(
        platform,
        {
            "code": "essencial",
            "kind": "base",
            "label": "Essencial",
            "apps": [BASE],
            "included_members": 5,
            "included_storage_bytes": 1024 * MB,
        },
    )
    profissional = save(
        platform, {"code": "profissional", "kind": "base", "label": "Profissional", "apps": [BASE, NOTES]}
    )
    relatorios = save(
        platform,
        {
            "code": "relatorios",
            "kind": "addon",
            "label": "Relatórios",
            "apps": [NOTES],
            "included_members": 2,
            "included_storage_bytes": 512 * MB,
        },
    )
    return platform, org_a, owner_b, org_b, essencial, profissional, relatorios


def as_platform(user, fn):
    with request_context(actor=user, request_id=uuid4(), source="test:packages"):
        return fn()


def save(platform, data, **kwargs):
    return as_platform(platform, lambda: bundles.save_bundle(actor=platform, data=data, **kwargs))


def in_org(organization, fn):
    with system_context(reason="test:packages", organization_id=organization.pk):
        return fn()


def effective(organization):
    from skeleton.system.applications import application_states

    return in_org(organization, lambda: {label for label, state in application_states().items() if state["effective"]})


def packages(organization):
    return in_org(organization, lambda: product_packages.organization_packages(organization.pk))


class Policy:
    """Schedules every change for ``when`` (or now with ``None``) and records what it is told."""

    def __init__(self, when=None, *, gates=False):
        self.when, self.gates, self.changes = when, gates, []

    def change_effective_at(self, organization_id, *, old_bundle_id, new_bundle_id, now):
        return self.when

    def removal_effective_at(self, organization_id, *, bundle_id, now):
        return self.when

    def after_change(self, organization_id, change):
        self.changes.append((organization_id, change))

    def gates_apps(self):
        return self.gates


def test_package_validation(setup):
    platform, *_rest = setup
    essencial, relatorios = _rest[3], _rest[5]
    for data in (
        {"code": "x", "kind": "addon", "label": "X", "apps": [NOTES], "is_default": True},  # An add-on default.
        {"code": "y", "kind": "addon", "label": "Y", "apps": []},  # An add-on that brings nothing.
        {"code": "z", "kind": "addon", "label": "Z", "apps": [], "included_members": 0},
        {"code": "w", "kind": "plan", "label": "W", "apps": []},
        {"code": "v", "kind": "base", "label": "V", "apps": [], "included_members": -1},
    ):
        with pytest.raises(ValidationError):
            save(platform, data)
    members_only = save(platform, {"code": "usuarios", "kind": "addon", "label": "Usuários", "included_members": 3})
    assert members_only.kind == "addon" and members_only.apps == []
    default_base = save(platform, {"code": "inicial", "label": "Inicial", "is_default": True})  # Kind defaults to base.
    assert default_base.kind == "base"
    with pytest.raises(ValidationError) as changed:
        save(
            platform,
            {"kind": "addon", "apps": [BASE]},
            sysid=essencial.pk,
            expected_revision=essencial.revision,
        )
    assert "kind" in changed.value.message_dict
    with pytest.raises(ValidationError):  # The database refuses an add-on default, too.
        with system_context(reason="test:packages-default"):
            relatorios.is_default = True
            relatorios.save(update_fields={"is_default"})


def test_base_change_and_add_ons_without_a_policy(setup):
    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    as_platform(platform, lambda: bundles.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=profissional))
    assert {BASE, NOTES} <= effective(org_a)
    in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    with pytest.raises(ValidationError) as twice:
        in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    assert twice.value.error_dict["bundle"][0].code == "already_contracted"
    with pytest.raises(ValidationError):  # An add-on is not a base package, and the reverse.
        in_org(org_a, lambda: product_packages.change_base(org_a, relatorios))
    with pytest.raises(ValidationError):
        in_org(org_a, lambda: product_packages.add_addon(org_a, essencial))
    # Down to Essencial: Notes stays, the add-on still brings it.
    as_platform(platform, lambda: bundles.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=essencial))
    assert {BASE, NOTES} <= effective(org_a)
    current = packages(org_a)
    assert current.base.pk == essencial.pk and [addon.pk for addon in current.addons] == [relatorios.pk]
    # Without the add-on, nothing brings Notes any more.
    removed = in_org(org_a, lambda: product_packages.remove_addon(org_a, relatorios))
    assert removed.deleted_at is not None and removed.ends_at is not None
    assert BASE in effective(org_a) and NOTES not in effective(org_a)
    assert packages(org_a).addons == ()
    # Contracting it again creates another row and brings Notes back.
    again = in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    assert again.pk != removed.pk and NOTES in effective(org_a)
    # B is untouched (A/B): no package, no app of A.
    assert packages(org_b).base is None and packages(org_b).addons == ()
    assert effective(org_b) & {BASE, NOTES} == set()


def test_a_change_outside_the_organization_context_is_refused(setup):
    from django.core.exceptions import PermissionDenied

    from skeleton.common.exceptions import MissingTenantContext

    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    with pytest.raises(MissingTenantContext):
        in_org(org_b, lambda: product_packages.change_base(org_a, essencial))
    with request_context(actor=owner_b, request_id=uuid4(), source="test:packages-denied"):
        with pytest.raises(PermissionDenied):
            product_packages.assign_addon(actor=owner_b, organization_id=org_b.pk, bundle=relatorios)
    assert packages(org_b).addons == ()


def test_a_policy_schedules_changes_and_apply_due_applies_them(setup):
    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    in_org(org_a, lambda: product_packages.change_base(org_a, profissional))
    in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    in_org(org_b, lambda: product_packages.change_base(org_b, profissional))
    at = timezone.now() + timedelta(days=3)
    policy = Policy(at)
    with hooks.package_policy_override(policy):
        in_org(org_a, lambda: product_packages.change_base(org_a, essencial))
        # Choosing the current package again cancels the change; choosing the other schedules it again.
        in_org(org_a, lambda: product_packages.change_base(org_a, profissional))
        in_org(org_a, lambda: product_packages.change_base(org_a, essencial))
        in_org(org_a, lambda: product_packages.remove_addon(org_a, relatorios))
        scheduled = packages(org_a)
        assert scheduled.base.pk == profissional.pk and scheduled.scheduled_base.pk == essencial.pk
        assert scheduled.scheduled_for == at and scheduled.addon_ends == {relatorios.pk: at}
        assert {BASE, NOTES} <= effective(org_a)  # Nothing changed yet.
        assert product_packages.organization_packages(org_a.pk, at=at).base.pk == essencial.pk
        assert product_packages.organization_packages(org_a.pk, at=at).addons == ()
        assert product_packages.apply_due(now=at - timedelta(minutes=1)) == 0
        assert packages(org_a).base.pk == profissional.pk
        assert product_packages.apply_due(now=at + timedelta(minutes=1)) == 2
    applied = packages(org_a)
    assert applied.base.pk == essencial.pk and applied.scheduled_base is None and applied.addons == ()
    assert BASE in effective(org_a) and NOTES not in effective(org_a)
    assert packages(org_b).base.pk == profissional.pk  # B had nothing due.
    changes = [
        (change.kind, change.bundle_id, change.previous_bundle_id, change.applied_schedule)
        for _, change in policy.changes
    ]
    assert changes == [
        (hooks.BASE_SCHEDULED, essencial.pk, profissional.pk, False),
        (hooks.BASE_UNSCHEDULED, essencial.pk, profissional.pk, False),
        (hooks.BASE_SCHEDULED, essencial.pk, profissional.pk, False),
        (hooks.ADDON_REMOVAL_SCHEDULED, relatorios.pk, None, False),
        (hooks.BASE, essencial.pk, profissional.pk, True),
        (hooks.ADDON_REMOVED, relatorios.pk, None, True),
    ]
    assert {organization_id for organization_id, _ in policy.changes} == {org_a.pk}
    assert [change.at for _, change in policy.changes][-2:] == [at, at]


def test_undoing_a_scheduled_removal_and_a_policy_that_gates_apps(setup):
    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    in_org(org_a, lambda: product_packages.change_base(org_a, essencial))
    in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    at = timezone.now() + timedelta(days=3)
    policy = Policy(at)
    with hooks.package_policy_override(policy):
        in_org(org_a, lambda: product_packages.remove_addon(org_a, relatorios))
        kept = in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    assert kept.ends_at is None and kept.deleted_at is None
    assert [change.kind for _, change in policy.changes] == [
        hooks.ADDON_REMOVAL_SCHEDULED,
        hooks.ADDON_REMOVAL_UNSCHEDULED,
    ]
    # Billing on (gates apps): an app leaving a package keeps its activation; the entitlement closes it.
    with hooks.package_policy_override(Policy(None, gates=True)):
        in_org(org_a, lambda: product_packages.remove_addon(org_a, relatorios))
    assert NOTES in effective(org_a)


def test_members_and_storage_follow_the_packages(setup):
    from skeleton.files.quota import quota_for, set_quota
    from skeleton.system.limits import check_limit, limit_status

    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    in_org(org_a, lambda: product_packages.change_base(org_a, profissional))
    assert in_org(org_a, lambda: limit_status("members").limit) is None  # A base without members: no limit.
    assert in_org(org_a, lambda: quota_for(org_a.pk)) == (None, False)
    in_org(org_a, lambda: product_packages.change_base(org_a, essencial))
    in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    status = in_org(org_a, lambda: limit_status("members"))
    assert status.limit == 7 and [item.source for item in status.contributions] == ["packages"]
    in_org(org_a, lambda: check_limit(org_a.pk, "members", 7 - status.used))  # Up to the 7th member.
    with pytest.raises(QuotaLimitExceeded):  # The 8th member.
        in_org(org_a, lambda: check_limit(org_a.pk, "members", 8 - status.used))
    assert in_org(org_a, lambda: quota_for(org_a.pk)) == (1_610_612_736, False)
    # The platform's quota wins.
    in_org(org_a, lambda: set_quota(org_a, actor=None, quota_bytes=1000, expected_revision=None))
    assert in_org(org_a, lambda: quota_for(org_a.pk)) == (1000, True)
    # B (A/B): nothing of A's packages counts there.
    assert in_org(org_b, lambda: limit_status("members").limit) is None
    assert in_org(org_b, lambda: quota_for(org_b.pk)) == (None, False)


def test_preview_counts_add_ons_and_storage(setup):
    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    in_org(org_a, lambda: product_packages.change_base(org_a, profissional))
    in_org(org_a, lambda: product_packages.add_addon(org_a, relatorios))
    preview = as_platform(
        platform, lambda: bundles.bundle_change_preview(actor=platform, organization_id=org_a.pk, bundle=essencial)
    )
    assert preview.leaving == ()  # Notes stays with the add-on.
    assert (preview.members_before, preview.members_after) == (None, 7)
    assert (preview.storage_before, preview.storage_after) == (None, 1_610_612_736)


def login(user):
    client = Client(enforce_csrf_checks=True)
    assert client.get(reverse("account_login")).status_code == 200
    response = client.post(
        reverse("account_login"),
        {"login": user.email, "password": PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    assert response.status_code == 302
    return client


def test_platform_pages(setup):
    platform, org_a, owner_b, org_b, essencial, profissional, relatorios = setup
    url = reverse("platform:organization-addons", args=[org_a.pk])
    admin = login(platform)
    page = admin.get(reverse("platform:organization", args=[org_a.pk]))
    html = page.content.decode()
    assert page.status_code == 200 and url in html  # The choice is on its own page.
    assert [choice.code for choice in page.context["bundle"]["choices"]] == ["essencial", "profissional"]
    choice = admin.get(url, {"bundle": "relatorios"})
    assert choice.status_code == 200 and "Relatórios" in choice.content.decode()
    assert choice.context["preview"].leaving == () and choice.context["entering"] == ["Anotações"]
    assert packages(org_a).addons == ()  # Looking writes nothing.
    token = admin.cookies["csrftoken"].value
    assert admin.post(url, {"bundle": "relatorios", "action": "add"}).status_code == 403  # No CSRF token.
    assert admin.post(url, {"bundle": "essencial", "action": "add", "csrfmiddlewaretoken": token}).status_code == 404
    added = admin.post(url, {"bundle": "relatorios", "action": "add", "csrfmiddlewaretoken": token}, follow=True)
    assert "Add-on Relatórios adicionado." in added.content.decode()
    assert [addon.pk for addon in packages(org_a).addons] == [relatorios.pk]
    assert NOTES in effective(org_a)
    page = admin.get(reverse("platform:organization", args=[org_a.pk]))
    assert page.context["bundle"]["addon_choices"] == [] and 'value="remove"' in page.content.decode()
    # A stale authentication is sent to reauthenticate.
    session = admin.session
    session["account_authentication_methods"][-1]["at"] = 0
    session.save()
    stale = admin.post(url, {"bundle": "relatorios", "action": "remove", "csrfmiddlewaretoken": token})
    assert stale.status_code == 302 and stale["Location"].startswith(reverse("account_reauthenticate"))
    assert [addon.pk for addon in packages(org_a).addons] == [relatorios.pk]
    other = login(owner_b)
    denied = other.post(
        url, {"bundle": "relatorios", "action": "remove", "csrfmiddlewaretoken": other.cookies["csrftoken"].value}
    )
    assert denied.status_code in (403, 404)
    assert [addon.pk for addon in packages(org_a).addons] == [relatorios.pk]
    fresh = login(platform)
    removed = fresh.post(
        url,
        {"bundle": "relatorios", "action": "remove", "csrfmiddlewaretoken": fresh.cookies["csrftoken"].value},
        follow=True,
    )
    assert "Add-on Relatórios removido." in removed.content.decode()
    assert packages(org_a).addons == () and NOTES not in effective(org_a)
    # The base package preview and change through the existing page.
    preview = fresh.get(reverse("platform:organization-bundle", args=[org_a.pk]), {"bundle": "essencial"})
    assert preview.status_code == 200 and preview.context["preview"].members_after == 5
    chooser = fresh.get(reverse("platform:organization-bundle", args=[org_a.pk]))
    assert chooser.status_code == 200 and chooser.context["preview"] is None
    listing = fresh.get(reverse("platform:organizations"))
    rows = {row.slug: (row.package, row.addons) for row in listing.context["rows"]}
    assert rows[org_a.slug][1] == 0
    denied = other.get(url)
    assert denied.status_code in (403, 404)
    assert (
        fresh.get(reverse("platform:organization-bundle", args=[org_a.pk]), {"bundle": "relatorios"}).status_code == 404
    )


def test_the_platform_creates_an_organization_with_its_packages(setup):
    platform, _, owner_b, _, essencial, profissional, relatorios = setup
    admin = login(platform)
    url = reverse("platform:organization-create")
    page = admin.get(url)
    html = page.content.decode()
    assert "Essencial" in html and "Relatórios" in html and reverse("platform:user-create") in html
    data = {
        "name": "Com pacote",
        "slug": "com-pacote",
        "owner": owner_b.email,
        "base_package": "profissional",
        "addons": ["relatorios"],
        "csrfmiddlewaretoken": admin.cookies["csrftoken"].value,
    }
    refused = admin.post(url, {**data, "slug": "sem-pacote", "base_package": "relatorios"})
    assert refused.status_code == 400 and not Organization.objects.filter(slug="sem-pacote").exists()
    assert admin.post(url, data).status_code == 302
    created = Organization.objects.get(slug="com-pacote")
    held = packages(created)
    assert held.base.pk == profissional.pk and [row.pk for row in held.addons] == [relatorios.pk]
    assert NOTES in effective(created)
    listing = admin.get(reverse("platform:organizations"), {"q": "com-pacote"})
    [row] = listing.context["rows"]
    assert (row.package, row.addons) == (profissional.label, 1) and "1 add-on" in listing.content.decode()
