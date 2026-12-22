"""Platform administration of organizations: list, creation, detail, administrators and storage quota (#929)."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.administration import designate_organization_admin, organization_overview
from skeleton.access.services import LastAdministrator
from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.billing import engine, standing
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.services import create_organization, update_organization
from skeleton.web.views import form_error, pagination

from .billing_text import amounts
from .forms import (
    OrganizationAdministratorForm,
    OrganizationCreateForm,
    OrganizationForm,
)
from .guards import platform_page
from .helpers import _model, _search, _show_chips
from .package_text import summaries

# --------------------------------------------------------------------------- organizations


@platform_page
@require_safe
def organizations(request):
    query, filters = _search(request)
    queryset = _model("sk_tenancy.Organization").objects.order_by("name")
    if query:
        from .helpers import list_search

        queryset = list_search(queryset, query, ("name", "slug"))
    from skeleton.tenancy import signup
    from skeleton.tenancy.models import OrganizationSignup

    options = [("", gettext("Todas")), ("active", gettext("Ativas")), ("inactive", gettext("Inativas"))]
    if signup.enabled():
        options.append(("signup", gettext("Criadas por cadastro")))
    # ?signup=1 is the address before the chips (#715), still honoured.
    requested = request.GET.get("show") or ("signup" if request.GET.get("signup") == "1" else "")
    show, chips, filters = _show_chips(request, filters, options, requested=requested)
    # The indicators above the list (#1305): the whole instance, before the search.
    active = _model("sk_tenancy.Organization").objects.filter(is_active=True)
    month = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    totals = standing.overdue_totals() if engine.billing_enabled() else None
    stats = {
        "active": active.count(),
        "created": active.filter(created_at__gte=month).count(),
        "overdue": totals,
        "owed": amounts(totals["amounts"]) if totals else "",
        "people": _model("sk_accounts.User").objects.filter(account_type="human", is_active=True).count(),
    }
    by_signup = show == "signup"
    if by_signup:
        # Created by the self-service signup (#715).
        queryset = queryset.filter(pk__in=OrganizationSignup.objects.values("signup_organization_id"))
    elif show in ("active", "inactive"):
        queryset = queryset.filter(is_active=show == "active")
    rows = pagination(request, queryset, validated_filters=filters)
    _describe_rows(rows)
    return render(
        request,
        "skeleton/web/platform/organizations.html",
        {
            "platform_section": "organizations",
            "rows": rows,
            "q": query,
            "by_signup": by_signup,
            "chips": chips,
            "stats": stats,
            "billing_enabled": totals is not None,
            "signup_enabled": signup.enabled(),
            "signup_blocked": signup.enabled() and signup.unavailable_reason() is not None,
        },
    )


def _describe_rows(rows):
    """Put on each organization of the page its package and payment, in three global queries (#1491)."""
    from django.db.models import Count

    from skeleton.system.models import OrganizationAddon, OrganizationBundle

    ids = [row.pk for row in rows]
    packages = dict(
        OrganizationBundle.objects.filter(bundled_organization_id__in=ids).values_list(
            "bundled_organization_id", "bundle__label"
        )
    )
    addons = dict(
        OrganizationAddon.objects.filter(addon_organization_id__in=ids)
        .values_list("addon_organization_id")
        .annotate(total=Count("pk"))
        .order_by()
    )
    accounts = standing.of_organizations(ids) if engine.billing_enabled() else {}
    for row in rows:
        row.package = packages.get(row.pk, "")
        row.addons = addons.get(row.pk, 0)
        row.standing = accounts.get(row.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_create(request):
    form = OrganizationCreateForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    organization = _create(request, form, data)
            except ValidationError as exc:
                status = form_error(form, exc)
            except IntegrityError:
                form.add_error("slug", gettext("Já existe uma organização com este identificador."))
                status = 409
            else:
                messages.success(request, gettext("Organização %(name)s criada.") % {"name": organization.name})
                return redirect("platform:organization", sysid=organization.pk)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "organizations",
            "form": form,
            "title": gettext("Nova organização"),
            "breadcrumbs": [
                {"label": gettext("Organizações"), "url": reverse("platform:organizations")},
                {"label": gettext("Nova organização")},
            ],
            "description": gettext("Ela já nasce com o pacote e com quem a administra."),
            "note": gettext("A pessoa ainda não tem conta?"),
            "note_link": {"label": gettext("Criar conta para outra pessoa"), "url": reverse("platform:user-create")},
            "submit_label": gettext("Criar organização"),
            "cancel_url": reverse("platform:organizations"),
        },
        status=status,
    )


def _create(request, form, data):
    """The organization with the chosen packages, all or nothing (#1491).

    Without a choice, or with the default package chosen, the usual hook gives the default one.
    """
    from contextlib import nullcontext

    from skeleton.system import product_packages

    chosen = data.get("base_package")
    default = product_packages.default_bundle()
    other = chosen is not None and (default is None or chosen.pk != default.pk)
    with product_packages.skip_default_package() if other else nullcontext():
        organization = create_organization(
            owner=data["owner"],
            slug=data["slug"],
            name=data["name"],
            settings=form.provided_settings(),
            storage_location=data["storage_location"] if "storage_location" in form.fields else "default",
        )
    try:
        if other:
            product_packages.assign_bundle(actor=request.user, organization_id=organization.pk, bundle=chosen)
        for addon in data.get("addons") or ():
            product_packages.assign_addon(actor=request.user, organization_id=organization.pk, bundle=addon)
    except ValidationError as error:
        # The packages' own field names ("bundle", "price") mean the choice of this form.
        raise ValidationError({"base_package": error.messages}) from None
    return organization


def _organization_form(organization, data=None):
    return OrganizationForm(
        data,
        organization=organization,
        initial={
            "name": organization.name,
            "slug": organization.slug,
            "is_active": organization.is_active,
            "expected_revision": organization.revision,
        },
    )


def _member_limit(request, organization):
    """The member limit of the organization now (``None``: unlimited), for the platform pages."""
    from skeleton.system.limits import MEMBERS, limit_breakdown

    return next(
        row.status.limit
        for row in limit_breakdown(actor=request.user, organization=organization)
        if row.status.metric == MEMBERS
    )


def _organization_apps(overview):
    """The apps card (#699): each installed app with what it adds to the member limit."""
    from skeleton.system.models import AppAvailability

    labels = [app.app_label for app in overview.applications]
    rows = dict(AppAvailability.objects.filter(app_label__in=labels).values_list("app_label", "limits"))
    return [
        {
            "app": app,
            "offered": app.app_label in rows,
            "members": (rows.get(app.app_label) or {}).get("members", 0),
        }
        for app in overview.applications
    ]


def _app_state(row):
    """One state per app, instead of three yes/no columns: what the organization has now (#1491)."""
    app = row["app"]
    if app.effective:
        return {"code": "active", "label": gettext("Em uso")}
    if app.enabled:
        return {"code": "past_due", "label": gettext("Bloqueado")}
    if app.available:
        return {"code": "inactive", "label": gettext("Não ativado")}
    return {"code": "inactive", "label": gettext("Não atribuído")}


def _organization_page(
    request, organization, *, form=None, admin_form=None, quota_form=None, apps_error=None, status=200
):
    from skeleton.accounts.identity_providers import organization_providers
    from skeleton.files.quota import platform_usage

    # One organization per request: the overview opens a read-only system context for it.
    overview = organization_overview(actor=request.user, organization=organization)
    storage = platform_usage(actor=request.user, organization=organization)
    if admin_form is None and organization.is_active:
        admin_form = OrganizationAdministratorForm(
            administrators=overview.administrators,
            initial={"expected_version": overview.administrators_version},
        )
    return render(
        request,
        "skeleton/web/platform/organization.html",
        {
            "platform_section": "organizations",
            "subject": organization,
            "form": form or _organization_form(organization),
            "overview": overview,
            "admin_form": admin_form,
            "storage": storage,
            "quota_form": quota_form or _quota_form(organization),
            "identity_providers": organization_providers(organization),
            "platform_configurable": _platform_configurable(),
            "storage_location": _storage_location(organization),
            "bundle": _bundle_choices(organization),
            "site_address": _site_address(organization),
            "apps": [{**row, "state": _app_state(row)} for row in _organization_apps(overview)],
            "billing_enabled": engine.billing_enabled(),
            "standing": standing.of_organizations((organization.pk,)).get(organization.pk),
            "apps_error": apps_error,
            "member_limit": _member_limit(request, organization),
        },
        status=status,
    )


def _bundle_choices(organization):
    """The organization's base package and add-ons (#714, #1032) and the active packages to choose.

    The base package select lists only base packages; the add-on select only the active add-ons
    the organization does not have.
    """
    from skeleton.system.models import AppBundle
    from skeleton.system.product_packages import organization_packages

    packages = organization_packages(organization.pk)
    active = AppBundle.objects.filter(is_active=True).order_by("position", "label")
    contracted = {addon.pk for addon in packages.addons}
    held = [row for row in (packages.base, *packages.addons) if row is not None]
    texts = summaries(held)
    return {
        "current_text": texts.get(packages.base.pk) if packages.base is not None else "",
        "current": packages.base,
        "scheduled": packages.scheduled_base,
        "scheduled_for": packages.scheduled_for,
        "addons": [
            {"bundle": addon, "text": texts[addon.pk], "ends_at": packages.addon_ends.get(addon.pk)}
            for addon in packages.addons
        ],
        "choices": list(active.filter(kind=AppBundle.Kind.BASE)),
        "addon_choices": [row for row in active.filter(kind=AppBundle.Kind.ADDON) if row.pk not in contracted],
    }


def _storage_location(organization):
    """The organization's storage location row (#705) and the active locations to choose from."""
    from skeleton.files.models import OrganizationStorage, StorageLocation

    row = OrganizationStorage.objects.select_related("location").filter(storage_organization=organization).first()
    return {
        "current": row.location if row is not None else None,
        "choices": list(StorageLocation.objects.filter(is_active=True).order_by("label")),
    }


def _platform_configurable():
    """Labels of the installed apps that declare fields only the platform writes (#702)."""
    from skeleton.system.app_registry import all_apps
    from skeleton.system.applications import platform_fields

    return {manifest.app_label for manifest in all_apps() if platform_fields(manifest)}


def _site_address(organization):
    """The organization's own host for the "Endereço" row (#478): ``None`` hides it, ``""`` is unavailable."""
    from urllib.parse import urlsplit

    from skeleton.tenancy.site import base_domain, organization_origin

    if not base_domain():
        return None
    origin = organization_origin(organization.slug)
    return urlsplit(origin).netloc if origin else ""


@platform_page
@require_safe
def organization_slug(request):
    """Whether the typed identifier is free (#765); ``?organization=`` names the one being edited."""
    import uuid

    from skeleton.web.slug_check import slug_check_response

    try:
        organization_id = uuid.UUID(request.GET["organization"]) if request.GET.get("organization") else None
    except ValueError:
        organization_id = None
    return slug_check_response(request, organization_id=organization_id)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_detail(request, sysid):
    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid)
    form = _organization_form(organization, request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            revision = data.pop("expected_revision")
            try:
                with transaction.atomic():
                    organization = update_organization(
                        organization, actor=request.user, data=data, expected_revision=revision
                    )
            except (ValidationError, ConcurrentUpdate, IntegrityError) as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("Organização atualizada."))
                return redirect("platform:organization", sysid=organization.pk)
        else:
            status = 400
    return _organization_page(request, organization, form=form, status=status)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def organization_administrators(request, sysid):
    """Designate or replace an organization administrator; never reads the organization's data."""
    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid, is_active=True)
    overview = organization_overview(actor=request.user, organization=organization)
    admin_form = OrganizationAdministratorForm(request.POST, administrators=overview.administrators)
    if not admin_form.is_valid():
        return _organization_page(request, organization, admin_form=admin_form, status=400)
    data = admin_form.cleaned_data
    try:
        with transaction.atomic():
            designate_organization_admin(
                actor=request.user,
                organization=organization,
                user=data["email"],
                replace=data["replace"],
                expected_version=data["expected_version"],
            )
    except PermissionDenied:
        admin_form.add_error(
            "email", gettext("A administração da plataforma não designa a si mesma para uma organização.")
        )
        return _organization_page(request, organization, admin_form=admin_form, status=403)
    except (ValidationError, ConcurrentUpdate, LastAdministrator) as exc:
        status = form_error(admin_form, exc)
        return _organization_page(request, organization, admin_form=admin_form, status=status)
    if data["replace"] is not None:
        messages.success(
            request,
            gettext("%(email)s substituiu %(email_)s na administração.")
            % {"email": data["email"].email, "email_": data["replace"].email},
        )
    else:
        messages.success(request, gettext("%(email)s agora administra a organização.") % {"email": data["email"].email})
    return redirect("platform:organization", sysid=organization.pk)


# --------------------------------------------------------------------------- storage quota


def _quota_form(organization, data=None):
    from skeleton.files.models import StorageQuota

    from .forms import StorageQuotaForm

    row = StorageQuota.objects.filter(quota_organization_id=organization.pk).first()
    if row is None:
        initial = {"mode": "default"}
    elif row.quota_bytes is None:
        initial = {"mode": "unlimited", "expected_revision": row.revision}
    else:
        initial = {
            "mode": "limited",
            "quota_mib": row.quota_bytes // StorageQuotaForm.MiB,
            "expected_revision": row.revision,
        }
    return StorageQuotaForm(data, initial=initial)


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def organization_storage(request, sysid):
    """Set the organization's storage quota; never reads its attachments."""
    from skeleton.files.quota import clear_quota, set_quota

    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid)
    form = _quota_form(organization, request.POST)
    if not form.is_valid():
        return _organization_page(request, organization, quota_form=form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            if data["mode"] == "default":
                if data["expected_revision"] is not None:
                    clear_quota(organization, actor=request.user, expected_revision=data["expected_revision"])
            else:
                set_quota(
                    organization,
                    actor=request.user,
                    quota_bytes=form.quota_bytes(),
                    expected_revision=data["expected_revision"],
                )
    except (ConcurrentUpdate, IntegrityError):
        form.add_error(None, gettext("A cota foi alterada por outra operação. Revise e salve de novo."))
        return _organization_page(request, organization, quota_form=form, status=409)
    messages.success(request, gettext("Cota de armazenamento atualizada."))
    return redirect("platform:organization", sysid=organization.pk)
