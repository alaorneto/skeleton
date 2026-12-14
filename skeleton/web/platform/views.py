"""Platform administration views. Every view is wrapped by ``platform_page``.

Identity changes go through ``skeleton.accounts.services`` (CAS, lifecycle guards,
``auth_version``), which also require the platform actor; catalog edits only touch
label/description. Creating, editing or removing an identity and creating or editing an
organization require a recent authentication on POST (#226); catalog edits do not. Tenant data is never
read here, except ``organization_overview`` (member count and administrator emails, read
only): platform administration does not grant organization access.

This module keeps the overview and the audit page and re-exports every view that moved to a
module of its own (``users_views``, ``organizations_views``, ``catalog_views``,
``applications_views``, ``organization_apps_views``, ``limits_views``, ``managed_settings_views``
and ``domains_views``, #929), so ``views.<name>`` keeps resolving for the URLs and for callers.
"""

from django.core.exceptions import ValidationError
from django.shortcuts import render
from django.utils.translation import gettext
from django.views.decorators.http import require_safe

from skeleton.web.errors import error_response
from skeleton.web.views import service_pagination

from .applications_views import app_availability as app_availability
from .applications_views import app_detail as app_detail
from .applications_views import app_documentation as app_documentation
from .applications_views import app_grant as app_grant
from .applications_views import app_limits as app_limits
from .applications_views import app_list as app_list
from .applications_views import app_revoke as app_revoke
from .applications_views import app_screen as app_screen
from .applications_views import app_secrets as app_secrets
from .catalog_views import catalog as catalog
from .catalog_views import catalog_field as catalog_field
from .catalog_views import catalog_table as catalog_table
from .domains_views import domain_revoke as domain_revoke
from .domains_views import domains as domains
from .domains_views import site_domain_revoke as site_domain_revoke
from .guards import platform_page
from .helpers import _model
from .limits_views import organization_limits as organization_limits
from .managed_settings_views import organization_policy as organization_policy
from .managed_settings_views import organization_setting_locks as organization_setting_locks
from .organization_apps_views import organization_app_assign as organization_app_assign
from .organization_apps_views import organization_app_configuration as organization_app_configuration
from .organization_apps_views import organization_app_unassign as organization_app_unassign
from .organizations_views import organization_administrators as organization_administrators
from .organizations_views import organization_create as organization_create
from .organizations_views import organization_detail as organization_detail
from .organizations_views import organization_slug as organization_slug
from .organizations_views import organization_storage as organization_storage
from .organizations_views import organizations as organizations
from .users_views import MFA_METHOD_LABELS as MFA_METHOD_LABELS
from .users_views import user_create as user_create
from .users_views import user_delete as user_delete
from .users_views import user_detail as user_detail
from .users_views import user_mfa_reset as user_mfa_reset
from .users_views import user_role_revoke as user_role_revoke
from .users_views import user_roles as user_roles
from .users_views import users as users

__all__ = [
    "app_availability",
    "app_detail",
    "app_grant",
    "app_revoke",
    "app_documentation",
    "app_list",
    "app_screen",
    "audit",
    "catalog",
    "catalog_field",
    "catalog_table",
    "domain_revoke",
    "domains",
    "organization_administrators",
    "organization_create",
    "organization_detail",
    "organizations",
    "overview",
    "user_create",
    "user_delete",
    "user_role_revoke",
    "user_roles",
    "user_detail",
    "user_mfa_reset",
    "users",
]


# --------------------------------------------------------------------------- overview


@platform_page
@require_safe
def overview(request):
    """The instance at a glance (board S01): indicators, what needs the administrator, the core.

    Only counts and the state the pages already read: nothing here calls the agent or the network
    (the 300 ms budget), so the agent and the nodes stay on their own pages.
    """
    from django.utils import timezone

    from skeleton.appearance.services import active_theme_name
    from skeleton.jobs.models import Job
    from skeleton.system.app_registry import all_apps
    from skeleton.system.releases import CLOSED_PREVIEW_STATES

    from .updates import running_core
    from .updates_common import _described

    User = _model("sk_accounts.User")
    Organization = _model("sk_tenancy.Organization")
    ErasureRequest = _model("sk_accounts.ErasureRequest")
    DeploymentOperation = _model("sk_system.DeploymentOperation")
    month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    humans = User.objects.filter(account_type="human")
    erasures = ErasureRequest.objects.filter(status=ErasureRequest.Status.PENDING)
    oldest_erasure = erasures.order_by("created_at").values_list("created_at", flat=True).first()
    dead = Job.objects.filter(state=Job.State.DEAD)
    dead_count = dead.count()
    last_dead = dead.order_by("-updated_at").only("job_type", "attempts", "job_organization_id").first()
    # Plans closed without running (#821) are history, not recent operations.
    operations = _described(
        DeploymentOperation.objects.exclude(state__in=CLOSED_PREVIEW_STATES).order_by("-created_at")[:5]
    )
    people = {
        user.pk: user.get_full_name() or user.email
        for user in User.objects.filter(pk__in={row.created_by for row in operations if row.created_by}).only(
            "first_name", "last_name", "email"
        )
    }
    for row in operations:
        row.author = people.get(row.created_by, "")
    return render(
        request,
        "skeleton/web/platform/overview.html",
        {
            "platform_section": "overview",
            "core": running_core(),
            "theme_name": active_theme_name(),
            "now": timezone.now(),
            "organizations_active": Organization.objects.filter(is_active=True).count(),
            "organizations_this_month": Organization.objects.filter(created_at__gte=month_start).count(),
            "identities": humans.count(),
            "identities_active": humans.filter(is_active=True).count(),
            "apps_installed": len(list(all_apps())),
            "dead_jobs": dead_count,
            "last_dead_job": last_dead,
            "erasures_pending": erasures.count(),
            "oldest_erasure": oldest_erasure,
            "operations": operations,
        },
    )


# --------------------------------------------------------------------------- audit


@platform_page(capability="audit.read")
@require_safe
def audit(request):
    from skeleton.accounts.platform import is_platform_admin
    from skeleton.audit.filters import operation_choices, parse_audit_filters
    from skeleton.service_api.audit import AuditLogService
    from skeleton.tenancy.context import platform_audit_scope
    from skeleton.web.presentation import audit_rows

    try:
        filters = parse_audit_filters(request.GET)
    except ValidationError:
        return error_response(request, gettext("Verifique os filtros informados."), status=400)

    def page(**page):
        if is_platform_admin(request.user):
            return AuditLogService().events(actor=request.user, **filters, **page)
        with platform_audit_scope(request.user):  # The auditor's GUC, only for this read (#34).
            return AuditLogService().events(actor=request.user, **filters, **page)

    rows = service_pagination(
        request,
        page,
        validated_filters={name: value for name, value in request.GET.dict().items() if value != ""},
    )
    rows.object_list = audit_rows(rows)
    return render(
        request,
        "skeleton/web/platform/audit.html",
        {
            "platform_section": "audit",
            "rows": rows,
            # Global audit: the actor stays the full identifier, never a tenant's name (#475).
            "show_actor_uuid": True,
            "filters": request.GET,
            "operations": operation_choices(),
        },
    )
