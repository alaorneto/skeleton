"""Base packages and add-ons that cite installed suites (#1142).

PostgreSQL with the runtime role. A cited suite brings its required members and the optional
ones the package lists, as the installed suite has them now; a change of composition reaches
only the organizations whose packages cite the suite.
"""

from dataclasses import replace
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.system import app_registry, bundles, product_packages
from skeleton.tenancy.context import request_context, system_context

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.closed_app_defaults, pytest.mark.needs_example_app]
PASSWORD = "Package-suites-Password!1142"
NOTES = "example_notes"
TWO = "suite_two"
OPT = "suite_opt"
NEW = "suite_new"
LOOSE = "example_loose"
SUITE = "com.example.acme"


def _stand_in(label):
    notes = app_registry.get_app(NOTES)
    return replace(
        notes, app_label=label, app_id=f"com.example.{label}", label=label.title(), dependencies=(), canonical=None
    )


def _suite(required, optional):
    notes = app_registry.get_app(NOTES)
    return app_registry.SuiteManifest(
        suite_id=SUITE,
        name="Acme",
        description="",
        version=notes.version,
        publisher="example",
        required=tuple(app_registry.get_app(label).app_id for label in required),
        optional=tuple(app_registry.get_app(label).app_id for label in optional),
    )


@pytest.fixture
def setup(monkeypatch, settings):
    from django.urls import get_resolver

    from skeleton.system.models import AppAvailability

    get_resolver().url_patterns  # noqa: B018 - the URLconf before the stand-ins (see test_product_packages)
    for label in (TWO, OPT, NEW, LOOSE):
        monkeypatch.setitem(app_registry._manifests, label, _stand_in(label))
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_suite(_suite((NOTES, TWO), (OPT,)))
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    platform, org_a = bootstrap_identity(
        email="package-suites-platform@example.test", organization="package-suites-a", name="A", password=PASSWORD
    )
    owner_b, org_b = bootstrap_identity(
        email="package-suites-b@example.test", organization="package-suites-b", name="B", password=PASSWORD
    )
    with system_context(reason="test:package-suites"):
        owner_b.is_staff = owner_b.is_superuser = False
        owner_b.save(update_fields=["is_staff", "is_superuser"])
        for label in (NOTES, TWO, OPT, NEW, LOOSE):
            row = AppAvailability.objects.filter(app_label=label).first()
            if row is None:
                AppAvailability(app_label=label, mode="selected", upgrade_state=AppAvailability.UPGRADE_DONE).save()
            elif row.mode != "selected":
                row.mode = "selected"
                row.save(update_fields={"mode"})
    return platform, org_a, org_b


def as_platform(user, fn):
    with request_context(actor=user, request_id=uuid4(), source="test:package-suites"):
        return fn()


def save(platform, data, **kwargs):
    return as_platform(platform, lambda: bundles.save_bundle(actor=platform, data=data, **kwargs))


def effective(organization):
    from skeleton.system.applications import application_states

    with system_context(reason="test:package-suites", organization_id=organization.pk):
        return {label for label, state in application_states().items() if state["effective"]}


def _acme(platform, *, optional=True, code="acme"):
    return save(
        platform,
        {
            "code": code,
            "kind": "base",
            "label": "Acme",
            "apps": [LOOSE],
            "suites": [{"suite_id": SUITE, "optional": [f"com.example.{OPT}"] if optional else []}],
        },
    )


def test_a_package_with_a_suite_gives_its_members_and_its_apps(setup):
    platform, org_a, org_b = setup
    package = _acme(platform)
    assert package.suites == [{"suite_id": SUITE, "optional": [f"com.example.{OPT}"]}]
    assert product_packages.bundle_apps(package) == sorted([LOOSE, NOTES, OPT, TWO])
    as_platform(platform, lambda: bundles.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=package))
    assert {NOTES, TWO, OPT, LOOSE} <= effective(org_a)
    assert effective(org_b) & {NOTES, TWO, OPT, LOOSE} == set()  # B has no package (A/B).
    without = _acme(platform, optional=False, code="acme-sem-opcional")
    assert OPT not in product_packages.bundle_apps(without)


def test_package_suites_are_validated(setup, subtests):
    platform, *_ = setup
    package = _acme(platform)
    cases = {
        "suite not installed": [{"suite_id": "com.example.nope", "optional": []}],
        "optional of another suite": [{"suite_id": SUITE, "optional": [f"com.example.{LOOSE}"]}],
        "repeated suite": [{"suite_id": SUITE, "optional": []}, {"suite_id": SUITE, "optional": []}],
        "repeated optional": [{"suite_id": SUITE, "optional": [f"com.example.{OPT}"] * 2}],
        "unknown key": [{"suite_id": SUITE, "apps": []}],
        "not a list": "acme",
    }
    for name, suites in cases.items():
        with subtests.test(name), pytest.raises(ValidationError):
            save(platform, {"code": f"x-{len(name)}", "label": "X", "suites": suites})
    with subtests.test("member listed as an app"), pytest.raises(ValidationError) as member:
        save(platform, {"code": "membro", "label": "Membro", "apps": [TWO]})
    assert member.value.error_dict["apps"][0].code == "suite_member"
    with subtests.test("stale revision"), pytest.raises(ConcurrentUpdate):
        save(platform, {"label": "Acme 2"}, sysid=package.pk, expected_revision=package.revision + 1)


def test_an_uninstalled_suite_stays_cited_and_brings_nothing(setup, monkeypatch):
    platform, *_ = setup
    package = _acme(platform)
    monkeypatch.setattr(app_registry, "_suites", {})
    assert product_packages.uninstalled_suites(package) == [SUITE]
    assert product_packages.bundle_apps(package) == [LOOSE]
    renamed = save(platform, {"label": "Acme renomeado"}, sysid=package.pk, expected_revision=package.revision)
    assert renamed.suites == package.suites  # Kept as it was.


def test_a_new_composition_reaches_only_the_organizations_that_cite_the_suite(setup, monkeypatch):
    platform, org_a, org_b = setup
    package = _acme(platform)
    as_platform(platform, lambda: bundles.assign_bundle(actor=platform, organization_id=org_a.pk, bundle=package))
    loose_only = save(platform, {"code": "avulso", "label": "Avulso", "apps": [LOOSE]})
    as_platform(platform, lambda: bundles.assign_bundle(actor=platform, organization_id=org_b.pk, bundle=loose_only))
    # The new version of the suite brings NEW and withdraws TWO (it stays installed, standalone).
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_suite(_suite((NOTES, NEW), (OPT,)))
    assert product_packages.spread_suite_composition(SUITE, {NEW}, {TWO}) == 1
    assert {NOTES, NEW, OPT} <= effective(org_a) and TWO not in effective(org_a)
    assert effective(org_b) & {NOTES, NEW, OPT, TWO} == set()
    assert product_packages.spread_suite_composition("com.example.other", {NEW}, set()) == 0


def test_the_sync_enqueues_a_composition_change(setup):
    from skeleton.jobs.models import Job
    from skeleton.system.jobs import SUITE_COMPOSITION_JOB
    from skeleton.system.releases import _composition_changes

    def member(label):
        return {"kind": "app", "suite_id": SUITE, "app_label": label, "state": "installed"}

    with system_context(reason="test:package-suites-sync"):
        _composition_changes([member(NOTES), member(NEW)], {SUITE: {NOTES, TWO}}, 7)
        _composition_changes([member(NOTES), member(NEW)], {SUITE: {NOTES, TWO}}, 7)  # Same generation: once.
        _composition_changes([member(NOTES)], {SUITE: {NOTES}}, 8)  # Nothing changed: nothing enqueued.
        jobs = list(Job.objects.filter(job_type=SUITE_COMPOSITION_JOB))
    assert [job.payload for job in jobs] == [{"suite_id": SUITE, "entering": NEW, "leaving": TWO}]


def _inventory(generation, members):
    """What the agent reports after an operation: the suite and its members, as in ``inventory.json``."""
    notes = app_registry.get_app(NOTES)
    return {
        "generation": generation,
        "core": {"version": notes.version, "digest": "", "origin": "installed"},
        "suites": {SUITE: {"version": notes.version, "publisher": "example"}} if members else {},
        "apps": [
            {
                "manifest": {"app_id": f"com.example.{label}", "app_label": label, "version": notes.version},
                "state": "installed",
                "digest": "a" * 64,
                "suite_id": SUITE,
            }
            for label in members
        ],
    }


@pytest.mark.parametrize(("count", "width"), [(18, 24), (64, 60)])
def test_a_large_suite_enters_and_leaves_through_the_sync(setup, monkeypatch, count, width):
    """#1549: every member enters at once, and the labels together pass 200 characters."""
    from skeleton.jobs.models import Job
    from skeleton.system.jobs import SUITE_COMPOSITION_JOB
    from skeleton.system.releases import synchronize_inventory
    from skeleton.testing.jobs import run_pending_jobs

    platform, org_a, org_b = setup
    labels = [f"suite_member_{number:02}".ljust(width, "x") for number in range(count)]
    for label in labels:
        monkeypatch.setitem(app_registry._manifests, label, _stand_in(label))
    monkeypatch.setattr(app_registry, "_suites", {})
    app_registry.register_suite(_suite(labels, ()))

    def composition():
        with system_context(reason="test:package-suites-sync"):
            jobs = Job.objects.filter(job_type=SUITE_COMPOSITION_JOB).order_by("created_at", "sysid")
            return [(job.payload["entering"].split(), job.payload["leaving"].split(), job.state) for job in jobs]

    package = save(
        platform,
        {"code": "grande", "kind": "base", "label": "Grande", "suites": [{"suite_id": SUITE, "optional": []}]},
    )
    with system_context(reason="test:package-suites", organization_id=org_a.pk):
        product_packages.record_bundle(org_a, package)  # The organization has the package; no app moved yet.
    with system_context(reason="deployment:reconcile"):
        synchronize_inventory(_inventory(2, labels))
    assert composition() == [(labels, [], Job.State.QUEUED)]
    assert effective(org_a) & set(labels) == set()
    run_pending_jobs()
    assert composition() == [(labels, [], Job.State.SUCCEEDED)]
    assert set(labels) <= effective(org_a) and effective(org_b) & set(labels) == set()  # A/B.
    with system_context(reason="deployment:reconcile"):
        synchronize_inventory(_inventory(3, []))
    assert composition()[1] == ([], labels, Job.State.QUEUED)


def test_only_the_text_type_passes_two_hundred_characters():
    from skeleton.jobs.registry import JobType
    from skeleton.jobs.services import validate_payload

    def check(kind, value):
        return validate_payload(JobType("test.kind", print, {"value": kind}), {"value": value})

    assert check("text", "x" * 4000) == {"value": "x" * 4000}
    for kind, value in (("str", "x" * 201), ("text", "x" * 4096), ("text", "x" * 5000), ("text", 1), ("text", None)):
        with pytest.raises(ValidationError):
            check(kind, value)


def login(user):
    client = Client(enforce_csrf_checks=True)
    assert client.get(reverse("account_login")).status_code == 200
    response = client.post(
        reverse("account_login"),
        {"login": user.email, "password": PASSWORD, "csrfmiddlewaretoken": client.cookies["csrftoken"].value},
    )
    assert response.status_code == 302
    return client


def test_the_platform_form_shows_and_saves_suites(setup):
    platform, *_ = setup
    admin = login(platform)
    page = admin.get(reverse("platform:packages"))
    choices = dict(page.context["form"].fields["suites"].choices)
    assert f"suite:{SUITE}" in choices and f"optional:{SUITE}:com.example.{OPT}" in choices
    assert TWO not in dict(page.context["form"].fields["apps"].choices)  # A member enters by its suite.
    token = admin.cookies["csrftoken"].value
    data = {
        "kind": "base",
        "label": "Acme",
        "code": "acme-form",
        "position": "0",
        "is_active": "on",
        "expected_revision": "0",
        "csrfmiddlewaretoken": token,
    }
    orphan = admin.post(reverse("platform:packages"), {**data, "suites": [f"optional:{SUITE}:com.example.{OPT}"]})
    assert orphan.status_code == 400  # An optional member without its suite.
    created = admin.post(
        reverse("platform:packages"), {**data, "suites": [f"suite:{SUITE}", f"optional:{SUITE}:com.example.{OPT}"]}
    )
    assert created.status_code == 302
    with system_context(reason="test:package-suites"):
        from skeleton.system.models import AppBundle

        saved = AppBundle.objects.get(code="acme-form")
    assert saved.suites == [{"suite_id": SUITE, "optional": [f"com.example.{OPT}"]}]
    detail = admin.get(reverse("platform:package", args=[saved.pk]))
    assert set(detail.context["form"].initial["suites"]) == {f"suite:{SUITE}", f"optional:{SUITE}:com.example.{OPT}"}
