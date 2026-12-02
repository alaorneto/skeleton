from django.urls import path

from . import views

# The ledger is a library (#1112): only its settings screens, reached from Settings → Apps.
app_name = "skeleton_ledger"
urlpatterns = [
    path("settings/", views.settings, name="settings"),
    path("settings/default-book/", views.default_book, name="default-book"),
    path("settings/lock/", views.lock, name="lock"),
    path("settings/member-access/", views.member_access, name="member-access"),
    path("settings/accounts/", views.accounts, name="accounts"),
    path("settings/accounts/chart/", views.apply_chart, name="apply-chart"),
    path("settings/accounts/keys/", views.bind_key, name="bind-key"),
    path("settings/accounts/<uuid:sysid>/active/", views.account_active, name="account-active"),
]
