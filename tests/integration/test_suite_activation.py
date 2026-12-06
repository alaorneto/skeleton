"""Availability and activation of a suite as one unit (#1150)."""

from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.service_api.applications import ApplicationAdministrationService
from skeleton.service_api.errors import Conflict, InvalidInput, NotFound
from skeleton.service_api.suites import SuiteAdministrationService
from skeleton.system import availability, suites
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.service_api import acting_as, assert_service_contract, build_service_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
NOTES = "example_notes"
EXTRA = "suite_extra"
SUITE = "com.example.notes-suite"


@pytest.fixture
def scenario(monkeypatch):
    """Notes (required) and a registered fixture app (optional) in one suite, both open to all."""
    from examples.notes.models import Note
    from skeleton.system import app_registry
    from skeleton.system.models import AppAvailability

    scenario = build_service_scenario(Note, slug="suite-activation")
    notes = app_registry.get_app(NOTES)
    extra = app_registry.AppManifest(
        app_label=EXTRA, label="Extra", description="Opcional.", app_id="com.example.suite-extra", version=notes.version
    )
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_app(extra)
    app_registry.register_suite(
        app_registry.SuiteManifest(
            suite_id=SUITE,
            name="Notas",
            description="Notas em suíte.",
            version=notes.version,
            publisher="example",
            required=(notes.app_id,),
            optional=(extra.app_id,),
        )
    )
    with system_context(reason="test:suite-availability"):
        if not AppAvailability.objects.filter(app_label=EXTRA).exists():
            AppAvailability(app_label=EXTRA, mode="all", upgrade_state=AppAvailability.UPGRADE_DONE).save()
        AppAvailability.objects.filter(app_label=NOTES).update(mode="all")
    yield scenario
    app_registry.unregister_app(EXTRA)


def _platform():
    from skeleton.accounts.services import bootstrap_identity

    user, _ = bootstrap_identity(
        email=f"suite-platform-{uuid4().hex[:8]}@example.test",
        organization=f"suite-platform-{uuid4().hex[:8]}",
        name="Plataforma",
        password=PLATFORM_PASSWORD,
    )
    return user


def as_platform(user, function):
    with request_context(actor=user, request_id=uuid4(), source="test:suite-platform"):
        return function()


def _suite(scenario, organization=None):
    with acting_as(
        scenario.admin_a if organization in (None, scenario.a) else scenario.admin_b, organization or scenario.a
    ) as admin:
        return SuiteAdministrationService().suite(actor=admin, suite_id=SUITE)


def _configure(scenario, *, enabled, revision=None, organization=None):
    organization = organization or scenario.a
    admin = scenario.admin_a if organization == scenario.a else scenario.admin_b
    current = _suite(scenario, organization)
    with acting_as(admin, organization) as actor:
        return SuiteAdministrationService().configure(
            actor=actor,
            suite_id=SUITE,
            enabled=enabled,
            expected_revision=current.revision if revision is None else revision,
        )


def _member(scenario, label, *, enabled, organization=None):
    organization = organization or scenario.a
    admin = scenario.admin_a if organization == scenario.a else scenario.admin_b
    service = ApplicationAdministrationService()
    with acting_as(admin, organization) as actor:
        state = service.application(actor=actor, app_label=label)
        return service.configure(
            actor=actor,
            app_label=label,
            enabled=enabled,
            configuration=tuple((item.name, item.value) for item in state.configuration),
            expected_revision=state.revision,
        )


def test_contract():
    assert_service_contract(SuiteAdministrationService)


def test_the_suite_switches_its_members_and_the_optional_one_only_with_it_on(scenario):
    state = _suite(scenario)
    assert state.enabled and state.optional == (EXTRA,)
    assert [(member.app_label, member.suite_id) for member in state.members] == [(NOTES, SUITE), (EXTRA, SUITE)]
    with pytest.raises(InvalidInput):  # A required member never goes off alone.
        _member(scenario, NOTES, enabled=False)
    _member(scenario, EXTRA, enabled=True)
    assert [member.enabled for member in _suite(scenario).members] == [True, True]
    _member(scenario, EXTRA, enabled=False)  # An optional member goes off alone.
    _member(scenario, EXTRA, enabled=True)
    off = _configure(scenario, enabled=False)
    assert not off.enabled and [member.enabled for member in off.members] == [False, False]
    with pytest.raises(InvalidInput):  # The optional member comes on only with the suite on.
        _member(scenario, EXTRA, enabled=True)
    with pytest.raises(InvalidInput):  # Nor does a required member alone.
        _member(scenario, NOTES, enabled=True)
    on = _configure(scenario, enabled=True)
    assert on.enabled and [member.enabled for member in on.members] == [True, False]


def test_cas_isolation_and_default_deny(scenario):
    stale = _suite(scenario).revision
    _configure(scenario, enabled=False)
    with pytest.raises(Conflict):
        _configure(scenario, enabled=True, revision=stale)
    assert not _suite(scenario).enabled
    assert _suite(scenario, scenario.b).enabled  # B keeps its own choice.
    with acting_as(scenario.member, scenario.a) as actor:
        for call in (
            lambda: SuiteAdministrationService().suites(actor=actor),
            lambda: SuiteAdministrationService().suite(actor=actor, suite_id=SUITE),
            lambda: SuiteAdministrationService().configure(
                actor=actor, suite_id=SUITE, enabled=True, expected_revision=0
            ),
        ):
            with pytest.raises(NotFound):
                call()


def test_the_audit_shows_every_member_of_one_suite_action(scenario):
    from skeleton.audit.models import AuditEvent
    from skeleton.system.models import AppInstallation

    _member(scenario, EXTRA, enabled=True)
    _configure(scenario, enabled=False)
    with system_context(reason="test:suite-audit", organization_id=scenario.a.pk):
        rows = {row.pk: row.app_label for row in AppInstallation.objects.filter(app_label__in=(NOTES, EXTRA))}
        last = {
            rows[event.record_sysid]: event.request_id
            for event in AuditEvent.objects.filter(record_sysid__in=rows).order_by("created_at")
        }
    assert set(last) == {NOTES, EXTRA} and len(set(last.values())) == 1


def test_platform_availability_belongs_to_the_suite(scenario):
    from skeleton.system.models import AppAvailability

    platform = _platform()
    with pytest.raises(ValidationError) as refused:
        as_platform(
            platform, lambda: availability.set_app_availability(NOTES, user=platform, mode="selected", revision=1)
        )
    assert refused.value.error_dict["mode"][0].code == "suite_member"
    for call in (
        lambda: availability.grant_app(EXTRA, user=platform, organization_id=scenario.a.pk),
        lambda: availability.revoke_app(NOTES, user=platform, organization_id=scenario.a.pk),
    ):
        with pytest.raises(ValidationError):
            as_platform(platform, call)
    summary = as_platform(platform, lambda: suites.suite_availability_summary(SUITE, user=platform))
    assert summary.mode == "all" and summary.members == (NOTES, EXTRA)
    as_platform(
        platform,
        lambda: suites.set_suite_availability(SUITE, user=platform, mode="selected", revision=summary.revision),
    )
    with pytest.raises(ConcurrentUpdate):
        as_platform(
            platform,
            lambda: suites.set_suite_availability(SUITE, user=platform, mode="all", revision=summary.revision),
        )
    with system_context(reason="test:suite-rows"):
        assert set(AppAvailability.objects.filter(app_label__in=(NOTES, EXTRA)).values_list("mode", flat=True)) == {
            "selected"
        }
    # Selected without grants: closed in A and B; granting the suite opens every member in A only.
    assert not _suite_available(scenario, scenario.a)
    as_platform(platform, lambda: suites.grant_suite(SUITE, user=platform, organization_id=scenario.a.pk))
    assert _suite_available(scenario, scenario.a) and not _suite_available(scenario, scenario.b)
    granted = as_platform(platform, lambda: suites.suite_availability_summary(SUITE, user=platform))
    [grant] = granted.grants
    assert grant.organization_id == scenario.a.pk
    with pytest.raises(ConcurrentUpdate):
        as_platform(
            platform,
            lambda: suites.revoke_suite(
                SUITE, user=platform, organization_id=scenario.a.pk, expected_revision=grant.revision + 1
            ),
        )
    as_platform(
        platform,
        lambda: suites.revoke_suite(
            SUITE, user=platform, organization_id=scenario.a.pk, expected_revision=grant.revision
        ),
    )
    assert not _suite_available(scenario, scenario.a)


def _suite_available(scenario, organization):
    from skeleton.system.applications import application_states

    with acting_as(scenario.admin_a if organization == scenario.a else scenario.admin_b, organization):
        states = application_states()
        return states[NOTES]["available"] and states[EXTRA]["available"]


def test_the_inventory_consolidates_the_members_to_the_most_restrictive(scenario):
    from skeleton.system.models import AppAvailability, AppOrganizationGrant

    with system_context(reason="test:suite-consolidate"):
        notes = AppAvailability.objects.get(app_label=NOTES)
        extra = AppAvailability.objects.get(app_label=EXTRA)
        extra.mode = "selected"
        extra.save(update_fields={"mode"})
        AppOrganizationGrant(availability=extra, granted_organization=scenario.b).save()
        suites.consolidate_availability([NOTES, EXTRA])
        notes.refresh_from_db()
        assert notes.mode == "selected"
        assert list(
            AppOrganizationGrant.objects.filter(availability=notes).values_list("granted_organization_id", flat=True)
        ) == [scenario.b.pk]
        before = AppAvailability.objects.get(app_label=NOTES).revision
        suites.consolidate_availability([NOTES, EXTRA])  # Already agreeing: nothing written.
        assert AppAvailability.objects.get(app_label=NOTES).revision == before


def test_assigning_a_member_brings_its_suite_and_taking_a_required_one_back_takes_it(scenario):
    from skeleton.system.applications import assign_app, unassign_app

    platform = _platform()
    _configure(scenario, enabled=False)
    as_platform(platform, lambda: assign_app(EXTRA, user=platform, organization_id=scenario.a.pk))
    assert [member.enabled for member in _suite(scenario).members] == [True, True]
    as_platform(platform, lambda: unassign_app(EXTRA, user=platform, organization_id=scenario.a.pk))
    assert [member.enabled for member in _suite(scenario).members] == [True, False]
    as_platform(platform, lambda: unassign_app(NOTES, user=platform, organization_id=scenario.a.pk))
    assert not _suite(scenario).enabled


PLATFORM_PASSWORD = "Suite-platform-Password!61"


def _post(client, url, data):
    return client.post(url, {**data, "csrfmiddlewaretoken": client.cookies["csrftoken"].value})


def test_the_organization_page_switches_the_suite_and_its_optional_member(scenario):
    from django.urls import reverse

    from tests import support

    client = support.login(scenario.admin_a, password=scenario.password)
    page = client.get(reverse("application-list", kwargs={"organization_id": scenario.a.pk}))
    assert page.status_code == 200
    [suite] = page.context["suites"]
    assert suite["suite_id"] == SUITE and suite["enabled"]
    assert all(app["app_label"] not in (NOTES, EXTRA) for app in page.context["applications"])
    assert "Desativar a suíte" in page.content.decode()
    member = reverse(
        "application-suite-member-switch",
        kwargs={"organization_id": scenario.a.pk, "suite_id": SUITE, "app_label": EXTRA},
    )
    assert _post(client, member, {"enabled": "1", "revision": "0"}).status_code == 302
    assert [member.enabled for member in _suite(scenario).members] == [True, True]
    switch = reverse("application-suite-switch", kwargs={"organization_id": scenario.a.pk, "suite_id": SUITE})
    stale = _post(client, switch, {"enabled": "0", "revision": "0"})
    assert stale.status_code == 302 and _suite(scenario).enabled  # The stale page comes back with a message.
    current = _suite(scenario).revision
    assert _post(client, switch, {"enabled": "0", "revision": str(current)}).status_code == 302
    assert [member.enabled for member in _suite(scenario).members] == [False, False]
    # A required member's own page cannot switch it: the box is the suite's.
    configuration = client.get(
        reverse("application-configuration", kwargs={"organization_id": scenario.a.pk, "app_label": NOTES})
    )
    assert configuration.context["form"].fields["enabled"].disabled


def test_the_platform_pages_point_members_to_their_suite(scenario):
    from django.urls import reverse

    from tests import support

    platform = _platform()
    client = support.login(platform, password=PLATFORM_PASSWORD)
    listing = client.get(reverse("platform:apps"))
    assert [suite["suite_id"] for suite in listing.context["suites"]] == [SUITE]
    member = client.get(reverse("platform:app-availability", kwargs={"app_label": NOTES}))
    assert member.context["suite"]["suite_id"] == SUITE and "platform:suite-availability" not in member.content.decode()
    assert "Definida pela suíte" in member.content.decode()
    refused = _post(
        client,
        reverse("platform:app-availability", kwargs={"app_label": NOTES}),
        {"mode": "selected", "expected_revision": member.context["availability"].revision},
    )
    assert refused.status_code == 400
    url = reverse("platform:suite-availability", kwargs={"suite_id": SUITE})
    page = client.get(url)
    assert page.status_code == 200 and page.context["availability"].mode == "all"
    revision = page.context["availability"].revision
    assert _post(client, url, {"mode": "selected", "expected_revision": revision}).status_code == 302
    assert _post(client, url, {"mode": "all", "expected_revision": revision}).status_code == 409
    grant = reverse("platform:suite-grant", kwargs={"suite_id": SUITE})
    assert _post(client, grant, {"organization": str(scenario.b.pk)}).status_code == 302
    assert _suite_available(scenario, scenario.b) and not _suite_available(scenario, scenario.a)
    assert (
        client.get(reverse("platform:suite-availability", kwargs={"suite_id": "com.example.nope"})).status_code == 404
    )


def test_the_command_opens_the_whole_suite_and_refuses_a_member(scenario):
    from django.core.management import CommandError, call_command

    from skeleton.system.models import AppAvailability, AppOrganizationGrant

    _configure(scenario, enabled=False)
    call_command("set_app_availability", "--suite", SUITE, "--mode", "selected", "--enable", scenario.a.slug)
    with system_context(reason="test:suite-command"):
        rows = AppAvailability.objects.filter(app_label__in=(NOTES, EXTRA))
        assert {row.mode for row in rows} == {"selected"}
        assert AppOrganizationGrant.objects.filter(availability__in=rows, granted_organization=scenario.a).count() == 2
    assert [member.enabled for member in _suite(scenario).members] == [True, False]
    with pytest.raises(CommandError):
        call_command("set_app_availability", NOTES, "--mode", "all")
    with pytest.raises(CommandError):
        call_command("set_app_availability", "--suite", "com.example.nope", "--mode", "all")
