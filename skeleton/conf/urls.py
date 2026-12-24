"""Core routing, with project-owned routes supplied by the entrypoint."""

from django.urls import include, path

from skeleton.accounts import oidc
from skeleton.accounts.ldap import views as ldap_views
from skeleton.accounts.views import email as account_email
from skeleton.accounts.views import (
    email_remove,
    external_invitation_view,
    external_signup_view,
    invitation_view,
    logout,
    mfa_reauthenticate,
    reauthenticate,
    reauthentication_continue,
    verification_sent,
)
from skeleton.web import node_join
from skeleton.web.app_routing import application_urlpatterns


def application_urls(project_urls=()):
    routes = [
        path("", include("skeleton.web.application_urls")),
        path("", include("skeleton.api.application_urls")),
        path("", include("skeleton.web.billing_urls")),
        path("", include("skeleton.api.billing_urls")),
        *application_urlpatterns(),
        path("accounts/oidc/<str:provider_id>/login/", oidc.login, name="openid_connect_login"),
        path("accounts/oidc/<str:provider_id>/login/callback/", oidc.callback, name="openid_connect_callback"),
        path("accounts/ldap/<str:provider_id>/login/", ldap_views.login, name="ldap_login"),
        path("accounts/logout/", logout, name="account_logout"),
        # allauth's page after the sign-up, with the address the message went to (#1490).
        path("accounts/confirm-email/", verification_sent, name="account_email_verification_sent"),
        # allauth's email page with the removal behind a confirmation (#945).
        path("accounts/email/", account_email, name="account_email"),
        path("accounts/email/<int:pk>/remove/", email_remove, name="account_email_remove"),
        # The confirmation of identity goes back to the page of the action, never runs it (#1116).
        path("accounts/reauthenticate/", reauthenticate, name="account_reauthenticate"),
        path("accounts/reauthenticate/continue/", reauthentication_continue, name="account_reauthenticate_continue"),
        path("accounts/2fa/reauthenticate/", mfa_reauthenticate, name="mfa_reauthenticate"),
        path("accounts/", include("allauth.urls")),
        # OIDC provider for native clients and the connected devices page (#603).
        path("", include("skeleton.accounts.idp.urls")),
        # Anonymous download of native client updates, outside /api/v1/ (#606).
        path("", include("skeleton.system.native_clients.urls")),
        path("platform/", include("skeleton.web.platform.urls")),
        # A new server that joins this instance (#1530): it answers only while an inclusion is under way.
        path("node-join/<slug:action>/", node_join.step, name="node-join"),
        path("node-entry/", node_join.entered, name="node-entry"),
        path("node-entry/<path:rest>", node_join.entered),
        path("invite/<uuid:organization_id>/<str:token>/", invitation_view, name="invitation"),
        # The acceptance of an invitation to an organization's portal (#532).
        path(
            "portal/invite/<uuid:organization_id>/<str:token>/",
            external_invitation_view,
            name="external-invitation",
        ),
        # The self signup of an app to an organization's portal, when the organization opened it (#1423).
        path(
            "portal/signup/<uuid:organization_id>/<str:app_label>/",
            external_signup_view,
            name="external-signup",
        ),
    ]
    if project_urls:
        routes.append(path("", include(project_urls)))
    routes.append(path("", include("skeleton.notifications.urls")))
    routes.append(path("", include("skeleton.files.urls")))
    routes.append(path("", include("skeleton.billing.urls")))
    routes.append(path("", include("skeleton.comments.urls")))
    routes.append(path("", include("skeleton.transfer.urls")))
    # Printable documents (docs/documents.md).
    routes.append(path("", include("skeleton.documents.urls")))
    # Before api/v1/: its generic o/<org>/<resource>/ would otherwise capture webhooks/.
    routes.append(path("", include("skeleton.integrations.urls")))
    # Process flows (docs/flows.md): also before api/v1/, for the same reason.
    routes.append(path("", include("skeleton.flows.urls")))
    # The help center (#1278): /o/<org>/help/, served by the app that registered it.
    routes.append(path("", include("skeleton.web.help_urls")))
    # The same help center outside any organization (#1328): /help/, the person's articles.
    routes.append(path("", include("skeleton.web.account_help_urls")))
    routes.extend(
        [
            path("api/v1/", include("skeleton.api.urls")),
            path("", include("skeleton.web.urls")),
        ]
    )
    return routes
