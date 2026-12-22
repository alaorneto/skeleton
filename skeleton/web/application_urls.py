"""Routes of the organization's apps panel (paths and names unchanged, #338)."""

from django.urls import path

from skeleton.tenancy.routing import ORG
from skeleton.web.application_people import application_people
from skeleton.web.applications import (
    application_activate,
    application_admin,
    application_admin_screen,
    application_configuration,
    application_list,
    application_secrets,
    suite_configuration,
    suite_member_switch,
    suite_switch,
)

urlpatterns = [
    path(f"{ORG}apps/", application_list, name="application-list"),
    path(f"{ORG}apps/<str:app_label>/admin/", application_admin, name="application-admin"),
    path(
        f"{ORG}apps/<str:app_label>/admin/screens/<str:screen_id>/",
        application_admin_screen,
        name="application-admin-screen",
    ),
    # Under admin/, which no app uses: the rest of apps/<label>/ belongs to the routes of the app.
    path(f"{ORG}apps/<str:app_label>/admin/people/", application_people, name="application-people"),
    path(f"{ORG}apps/<str:app_label>/admin/secrets/", application_secrets, name="application-secrets"),
    path(f"{ORG}apps/<str:app_label>/activate/", application_activate, name="application-activate"),
    path(f"{ORG}apps/suites/<str:suite_id>/switch/", suite_switch, name="application-suite-switch"),
    path(
        f"{ORG}apps/suites/<str:suite_id>/configuration/",
        suite_configuration,
        name="application-suite-configuration",
    ),
    path(
        f"{ORG}apps/suites/<str:suite_id>/members/<str:app_label>/switch/",
        suite_member_switch,
        name="application-suite-member-switch",
    ),
    path(
        f"{ORG}apps/<str:app_label>/configuration/",
        application_configuration,
        name="application-configuration",
    ),
]
