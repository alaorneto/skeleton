"""The Suporte app comes on by itself in every organization (#1327), on PostgreSQL with the runtime role.

``skeleton_helpcenter`` declares ``runtime.activation: "default_on"``. Installing it offers it to
every organization (``all``); the job ``system.default_apps`` turns it on where an organization
never switched it and leaves alone any decision of the platform or of the organization. A new
organization gets it in its creation transaction.
"""

import pytest
from django.db import transaction

from skeleton.system.default_apps import apply_default_apps, offer_default_apps
from skeleton.system.models import AppAvailability, AppInstallation, AppOrganizationGrant
from skeleton.tenancy.context import system_context

LABEL = "skeleton_helpcenter"


# Start from the closed default (#22): nothing offered, nothing activated, as on a fresh instance.
pytestmark = pytest.mark.closed_app_defaults


def set_mode(mode):
    with transaction.atomic(), system_context(reason="test:default-apps"):
        row = AppAvailability.all_objects.get(app_label=LABEL)
        row.mode = mode
        row.save(update_fields={"mode"})
        return row


@pytest.fixture
def organizations(skeleton_db):
    """A and B that existed before the app was installed: offered to all now, switched nowhere."""
    from tools.security_fixtures import build_security_fixture

    assert availability() == AppAvailability.Mode.ALL  # The install offered it (bundled sync).
    set_mode(AppAvailability.Mode.SELECTED)  # As if not installed yet while A and B are created.
    fixture = build_security_fixture()
    set_mode(AppAvailability.Mode.ALL)
    assert (installation(fixture.a), installation(fixture.b)) == (None, None)
    return fixture


@pytest.fixture
def fresh_apps():
    """Two bundled apps registered for the test, one default-on and one manual, uninstalled after."""
    from skeleton.system.app_registry import AppManifest, register_app, unregister_app

    labels = ("fresh_default", "fresh_manual")
    for label, default_on in zip(labels, (True, False), strict=True):
        register_app(
            AppManifest(
                app_label=label,
                label=label,
                description="Fixture",
                app_id=f"org.test.{label.replace('_', '-')}",
                bundled=True,
                default_on=default_on,
                default_enabled=False,
            )
        )
    yield labels
    for label in labels:
        unregister_app(label)


def installation(organization):
    """``None`` when the organization never switched the app, else whether it is on."""
    with system_context(reason="test:default-apps", organization_id=organization.pk):
        row = AppInstallation.all_objects.filter(app_label=LABEL).first()
        return None if row is None else row.enabled


def effective(organization):
    from skeleton.system.applications import application_states

    with system_context(reason="test:default-apps", organization_id=organization.pk):
        return application_states()[LABEL]["effective"]


def availability():
    with system_context(reason="test:default-apps"):
        row = AppAvailability.all_objects.filter(app_label=LABEL).first()
        return None if row is None else row.mode


def switch_off(organization):
    """The administrator's choice, by the same path as the apps page."""
    from skeleton.system.applications import _deactivate_by_infrastructure

    with transaction.atomic(), system_context(reason="test:default-apps", organization_id=organization.pk):
        _deactivate_by_infrastructure(LABEL)


def test_installing_offers_a_default_on_app_to_all(organizations, fresh_apps):
    """The bundled sync: born ``all`` when default-on, ``selected`` otherwise; never rewritten."""
    from skeleton.system.bundled import sync_bundled_components

    def mode(label):
        with system_context(reason="test:default-apps"):
            return AppAvailability.all_objects.get(app_label=label).mode

    with transaction.atomic():
        sync_bundled_components()
    assert (mode("fresh_default"), mode("fresh_manual")) == ("all", "selected")
    with transaction.atomic(), system_context(reason="test:default-apps"):
        row = AppAvailability.all_objects.get(app_label="fresh_default")
        row.mode = AppAvailability.Mode.SELECTED  # The platform's later decision.
        row.save(update_fields={"mode"})
    with transaction.atomic():
        sync_bundled_components()
    assert mode("fresh_default") == "selected"
    # The job offers only what nobody decided: here, nothing.
    assert offer_default_apps(("fresh_default",)) == ()


def test_the_job_turns_on_everywhere_once(organizations):
    assert apply_default_apps() == 2
    assert availability() == AppAvailability.Mode.ALL
    assert (installation(organizations.a), installation(organizations.b)) == (True, True)
    assert effective(organizations.a) and effective(organizations.b)
    assert apply_default_apps() == 0  # Idempotent: nothing left to do.


def test_turning_it_off_sticks(organizations):
    apply_default_apps()
    switch_off(organizations.b)
    assert apply_default_apps() == 0
    assert (installation(organizations.a), installation(organizations.b)) == (True, False)
    assert not effective(organizations.b) and effective(organizations.a)


def test_the_platform_decision_stands(organizations):
    """Selected availability: only the granted organization gets the app, and the mode is kept."""
    row = set_mode(AppAvailability.Mode.SELECTED)
    with transaction.atomic(), system_context(reason="test:default-apps"):
        AppOrganizationGrant(availability=row, granted_organization=organizations.a).save()
    assert apply_default_apps() == 1
    assert availability() == AppAvailability.Mode.SELECTED
    assert (installation(organizations.a), installation(organizations.b)) == (True, None)


def test_a_new_organization_starts_with_it(organizations):
    from skeleton.accounts.services import create_organization

    created = create_organization(owner=organizations.admin, slug="default-apps-new", name="Nova")
    assert installation(created) is True and effective(created)
    with system_context(reason="test:default-apps", organization_id=created.pk):
        from skeleton.audit.models import AuditEvent

        record = AppInstallation.objects.get(app_label=LABEL)
        assert AuditEvent.objects.filter(record_sysid=record.pk, operation="create").exists()
    # The other organizations wait for the job: creating one never touches another.
    assert (installation(organizations.a), installation(organizations.b)) == (None, None)


def test_a_new_organization_the_platform_did_not_grant_stays_off(organizations):
    from skeleton.accounts.services import create_organization

    set_mode(AppAvailability.Mode.SELECTED)
    created = create_organization(owner=organizations.admin, slug="default-apps-closed", name="Fechada")
    assert installation(created) is None and not effective(created)
    assert apply_default_apps() == 0
