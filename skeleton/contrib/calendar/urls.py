from django.urls import path

from . import views

# The calendar is a library (#1111): only its settings screen, reached from Settings → Apps.
app_name = "skeleton_calendar"
urlpatterns = [
    path("settings/", views.settings, name="settings"),
    path("settings/member-access/", views.member_access, name="member-access"),
]
