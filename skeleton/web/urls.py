from django.urls import path

from skeleton.common.health import probe_response
from skeleton.tenancy.routing import ORG
from skeleton.web import (
    admission_views,
    brand_views,
    deferred_views,
    external_views,
    identity_views,
    portal_views,
    privacy_views,
    settings_views,
    setup_wizard,
    signup_views,
    site_domain_views,
    views,
)
from skeleton.web.invitation_views import resend
from skeleton.web.organization_settings_views import (
    favicon,
    organization_icon,
    organization_icon_update,
    organization_logo,
    organization_logo_update,
    organization_security,
    organization_settings,
    organization_slug_check,
    organization_slug_update,
    site_icon,
    site_logo,
    site_manifest,
)
from skeleton.web.page_editor import editor_urls

app_name = "web"
urlpatterns = [
    path("", views.home, name="home"),
    path("profile/", views.profile, name="profile"),
    path("me/appearance/", views.color_scheme, name="color-scheme"),
    # The portal of external people (#533); its app routes are mounted by app_routing.
    path("portal/", portal_views.portal, name="portal"),
    path("portal/<uuid:organization_id>/", portal_views.portal_organization, name="portal-organization"),
    path("profile/privacy/", privacy_views.privacy, name="privacy"),
    path("profile/privacy/export/", privacy_views.privacy_export, name="privacy-export"),
    path("profile/privacy/erasure/", privacy_views.privacy_erasure, name="privacy-erasure"),
    path("health/live/", probe_response, name="health-live"),
    path("health/ready/", probe_response, name="health-ready"),
    # Internal certificate-issuance question of the proxy, only on the health host (#489).
    path("health/site-host/", site_domain_views.site_host_check, name="health-site-host"),
    path("join/", admission_views.join_directory, name="join"),
    path("organizations/new/", signup_views.organization_signup, name="organization-signup"),
    path("organizations/new/slug/", signup_views.organization_signup_slug, name="organization-signup-slug"),
    path("join/requests/<uuid:sysid>/withdraw/", admission_views.join_withdraw, name="join-withdraw"),
    # Public brand of the organization host (#484, #485): 404 on the main domain.
    path("site/logo/", site_logo, name="site-logo"),
    path("site/icon/", site_icon, name="site-icon"),
    path("site/manifest.webmanifest", site_manifest, name="site-manifest"),
    path("favicon.ico", favicon, name="favicon"),
    # The theme and the images of the instance (#597): public, also on organization hosts.
    path("brand/theme.css", brand_views.brand_theme, name="brand-theme"),
    path("brand/logo/", brand_views.brand_logo, name="brand-logo"),
    path("brand/logo-dark/", brand_views.brand_logo_dark, name="brand-logo-dark"),
    path("brand/icon/", brand_views.brand_icon, name="brand-icon"),
    path("brand/fonts/<str:name>", brand_views.brand_font, name="brand-font"),
    path("brand/manifest.webmanifest", brand_views.brand_manifest, name="brand-manifest"),
    path("join/<uuid:organization_id>/", admission_views.join_organization, name="join-organization"),
    path("join/domain/<uuid:organization_id>/", admission_views.join_by_domain, name="join-by-domain"),
    path("join/<uuid:organization_id>/<str:token>/", admission_views.join_link, name="join-link"),
    # The public page on the organization's own address for anonymous visitors (#623), else the home.
    path(ORG, views.organization_home, name="dashboard"),
    # Deferred widgets of the dashboard and deferred slot panels (#1166): they load after the page.
    path(f"{ORG}dashboard/widgets/<str:name>/", deferred_views.dashboard_widget, name="dashboard-widget"),
    path(f"{ORG}slots/<str:slot>/<str:name>/", deferred_views.slot_panel, name="slot-panel"),
    # The settings area of the organization (#621): the hub; the entries keep their own routes.
    path(f"{ORG}admin/", settings_views.organization_admin, name="organization-admin"),
    path(f"{ORG}setup/", setup_wizard.organization_setup, name="organization-setup"),
    path(f"{ORG}admin/me/", settings_views.membership, name="membership"),
    *editor_urls(f"{ORG}admin/pages/public/", "organization-page-public", settings_views.organization_public_page),
    *editor_urls(f"{ORG}admin/pages/home/", "organization-page-home", settings_views.organization_home_page),
    path(f"{ORG}admission/", admission_views.admission_policy, name="admission"),
    # External people of the portal (#532).
    path(f"{ORG}admin/external/", external_views.external_admin, name="external"),
    path(
        f"{ORG}admin/external/accesses/<uuid:sysid>/revoke/",
        external_views.external_access_revoke,
        name="external-access-revoke",
    ),
    path(
        f"{ORG}admin/external/invitations/<uuid:sysid>/revoke/",
        external_views.external_invitation_revoke,
        name="external-invitation-revoke",
    ),
    path(f"{ORG}identity/", identity_views.identity, name="identity"),
    path(
        f"{ORG}identity/<uuid:sysid>/",
        identity_views.identity_admission_update,
        name="identity-admission",
    ),
    path(f"{ORG}admission/links/", admission_views.join_links, name="join-links"),
    path(f"{ORG}admission/domains/", admission_views.verified_domains, name="verified-domains"),
    path(
        f"{ORG}admission/domains/<uuid:sysid>/",
        admission_views.verified_domain_action,
        name="verified-domain-action",
    ),
    path(
        f"{ORG}admission/links/<uuid:sysid>/revoke/",
        admission_views.join_link_revoke,
        name="join-link-revoke",
    ),
    path(f"{ORG}requests/", admission_views.join_requests, name="join-requests"),
    path(
        f"{ORG}requests/<uuid:sysid>/decide/",
        admission_views.join_request_decide,
        name="join-request-decide",
    ),
    path(f"{ORG}leave/", views.leave_organization, name="leave-organization"),
    path(f"{ORG}settings/", organization_settings, name="organization-settings"),
    path(f"{ORG}settings/security/", organization_security, name="organization-security"),
    path(f"{ORG}settings/logo/", organization_logo, name="organization-logo"),
    path(f"{ORG}settings/logo/update/", organization_logo_update, name="organization-logo-update"),
    path(f"{ORG}settings/slug/", organization_slug_update, name="organization-slug"),
    path(f"{ORG}settings/slug/check/", organization_slug_check, name="organization-slug-check"),
    path(f"{ORG}settings/icon/", organization_icon, name="organization-icon"),
    path(f"{ORG}settings/icon/update/", organization_icon_update, name="organization-icon-update"),
    path(f"{ORG}settings/domains/", site_domain_views.site_domain_list, name="site-domains"),
    path(
        f"{ORG}settings/domains/<uuid:sysid>/",
        site_domain_views.site_domain_action,
        name="site-domain-action",
    ),
    path(f"{ORG}catalog/", views.catalog, name="catalog"),
    path(f"{ORG}search/", views.global_search, name="search"),
    path(f"{ORG}audit/", views.audit, name="audit"),
    path(f"{ORG}invitations/<uuid:sysid>/resend/", resend, name="invitation-resend"),
    path(f"{ORG}access/<str:resource>/", views.access_list, name="access-list"),
    path(f"{ORG}access/<str:resource>/new/", views.access_edit, name="access-create"),
    path(f"{ORG}access/<str:resource>/<uuid:sysid>/edit/", views.access_edit, name="access-edit"),
    path(f"{ORG}access/<str:resource>/<uuid:sysid>/delete/", views.access_delete, name="access-delete"),
    path(
        f"{ORG}tables/<str:table_key>/references/<str:field_name>/",
        views.reference_picker,
        name="reference-picker",
    ),
    path(f"{ORG}tables/<str:table_key>/", views.records, name="records"),
    path(f"{ORG}tables/<str:table_key>/new/", views.record_edit, name="record-create"),
    path(
        f"{ORG}tables/<str:table_key>/deleted/",
        views.records,
        {"deleted": True},
        name="deleted-records",
    ),
    path(f"{ORG}tables/<str:table_key>/<uuid:sysid>/", views.record_detail, name="record"),
    path(f"{ORG}tables/<str:table_key>/<uuid:sysid>/edit/", views.record_edit, name="record-edit"),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/delete/",
        views.record_edit,
        {"operation": "delete"},
        name="record-delete",
    ),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/restore/",
        views.record_edit,
        {"operation": "restore"},
        name="record-restore",
    ),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/access/",
        views.record_edit,
        {"operation": "access"},
        name="record-access",
    ),
]
