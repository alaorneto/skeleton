import datetime
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from skeleton.access import services as access_services
from skeleton.access.capabilities import (
    INVITATIONS_MANAGE,
    capabilities_for,
    has_any_capability,
    require_admin_surface,
    require_resource_capability,
    resource_capability,
)
from skeleton.access.policies import require_record_action
from skeleton.access.resources import LINKS, create_resource, dedicated_model, delete_resource, update_resource
from skeleton.accounts.mfa import mfa_required
from skeleton.common.exceptions import ConcurrentUpdate, LiveReferencesExist, ManagedRecord, RecordSealed
from skeleton.records.dedicated import dedicated_input
from skeleton.records.services import (
    ACCESS_FIELDS,
    change_record_access,
    create_record,
    delete_record,
    exposed_spec,
    readable_specs,
    record_permissions,
    record_queryset,
    require_access_management,
    restore_record,
    update_record,
)
from skeleton.service_api import errors as service_errors
from skeleton.service_api.dto import MAX_OFFSET
from skeleton.system.registry import get_spec
from skeleton.tenancy.context import current_context
from skeleton.web.color_scheme import store_cookie
from skeleton.web.errors import error_response, safe_referer
from skeleton.web.forms import (
    IMAGE_DRAFT,
    ColorSchemeForm,
    ProfileForm,
    dedicated_form,
    dedicated_label,
    explicit_form,
    record_form,
    wire_values,
)
from skeleton.web.people import people_labels
from skeleton.web.presentation import (
    audit_rows,
    detail_sections,
    form_sections,
    grouped_specs,
    list_context,
    list_fields,
    safe_record_label,
)
from skeleton.web.undo import undo_message


def presented_specs(user):
    return [
        {
            "table_key": spec.model._meta.label_lower,
            "label": spec.label or spec.model._meta.verbose_name_plural,
            "description": spec.description,
            "read_fields": spec.read_fields,
        }
        for spec in readable_specs(user)
    ]


def record_breadcrumbs(spec, organization_id):
    from skeleton.system.app_registry import get_app

    try:
        manifest = get_app(spec.model._meta.app_label)
        app_label = manifest.label
    except KeyError:
        app_label = spec.model._meta.app_label
    key = spec.model._meta.label_lower
    return [
        {"label": gettext("Organização"), "url": reverse("web:dashboard", kwargs={"organization_id": organization_id})},
        {
            "label": app_label,
            "url": reverse("web:catalog", kwargs={"organization_id": organization_id})
            + "#app_"
            + spec.model._meta.app_label,
        },
        {
            "label": spec.label or spec.model._meta.verbose_name_plural,
            "url": reverse("web:records", kwargs={"organization_id": organization_id, "table_key": key}),
        },
    ]


def _display(value):
    """Booleans read as Sim/Não on the screens; other values stay as they are."""
    if value is True:
        return gettext("Sim")
    if value is False:
        return gettext("Não")
    return value


def _cell(value, name=""):
    """One cell of an access list (#470): Sim/Não, "—" when empty, dates kept for |moment.

    ``is_active`` is a state, not a plain boolean: it renders with status_badge (#767).
    """
    if name == "is_active" and (value is True or value is False):
        return {"value": "active" if value else "inactive", "kind": "state"}
    if value is True or value is False:
        return {"value": _display(value), "kind": "text"}
    if value is None or value == "":
        return {"value": "—", "kind": "text"}
    if isinstance(value, (datetime.datetime, datetime.date)):
        return {"value": value, "kind": "date"}
    return {"value": str(value), "kind": "text"}


def portal_page(view):
    """A page of the organization's portal for an external person (#533): login, no cache, external context.

    The tenant middleware opened ``external_context`` from the URL; outside it (a member, a token,
    another organization) the page does not exist. The view calls only services marked
    ``allow_external``; their refusals answer like a missing page.
    """

    @never_cache
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        context = current_context()
        if not context.external or context.organization_id is None:
            raise Http404
        try:
            return view(request, *args, **kwargs)
        except (service_errors.NotFound, service_errors.Unavailable, service_errors.Forbidden):
            raise Http404 from None
        except (ValidationError, service_errors.InvalidInput):
            return error_response(request, gettext("Verifique os campos informados."), status=400)
        except (IntegrityError, service_errors.Conflict):
            return error_response(request, gettext("A operação conflita com os dados existentes."), status=409)

    return wrapper


def tenant_page(*, admin=False, capability=None):
    """Tenant HTML page; ``admin`` requires the administrator, ``capability`` a delegated capability.

    ``capability`` is a capability name or ``callable(request, kwargs) -> name``
    for pages whose resource selects it.
    """

    def decorator(view):
        # Outside login_required, so the login redirect is not cached either: a page of
        # business data must not come back from the browser history after logout (#289).
        @never_cache
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if current_context().organization_id is None:
                raise Http404
            needed = capability(request, kwargs) if callable(capability) else capability
            if admin:
                require_admin_surface(request.user)
            elif needed:
                require_resource_capability(request.user, needed)
            if has_any_capability(request.user) and mfa_required(request.user):
                return redirect("mfa_index")
            try:
                # Language and time zone come from skeleton.common.locale.LocaleMiddleware (#170).
                if (admin or needed) and request.method not in {"GET", "HEAD", "OPTIONS"}:
                    with access_services.organization_lock(request.user, capability=needed):
                        return view(request, *args, **kwargs)
                return view(request, *args, **kwargs)
            except (service_errors.NotFound, service_errors.Unavailable):
                # Neutral like the REST mapping: a disabled integration looks like a missing page.
                raise Http404 from None
            except service_errors.Forbidden:
                raise PermissionDenied from None
            except (ValidationError, service_errors.InvalidInput):
                return error_response(request, gettext("Verifique os campos ou filtros informados."), status=400)
            except (IntegrityError, service_errors.Conflict):
                return error_response(request, gettext("A operação conflita com os dados existentes."), status=409)

        return wrapper

    return decorator


PAGE_SIZE = 25


def _page_number(request):
    try:
        page = int(request.GET.get("page", "1"))
        if page < 1 or (page - 1) * PAGE_SIZE > MAX_OFFSET:
            raise ValueError
    except ValueError:
        raise ValidationError(gettext("Página inválida.")) from None
    return page


def pagination(request, queryset, *, validated_filters=None, search_fields=()):
    from django.core.paginator import Paginator

    number = _page_number(request)
    if number == 1 and validated_filters and validated_filters.get("q"):
        # A consulta já autorizada traz a página e o total em uma única passagem.
        # As páginas seguintes conservam o ajuste de página fora da faixa do Paginator.
        from django.db.models import Count, Window

        counted = queryset.annotate(_sk_total=Window(Count("*")))
        # Com índice de cobertura, deixe os campos longos para depois do LIMIT.
        # A segunda leitura preserva a autorização, os filtros e a ordem de relevância.
        required = {"sysid", "created_at", *search_fields}
        if search_fields and any(
            required.issubset((*idx.fields, *idx.include)) for idx in queryset.model._meta.indexes
        ):
            matches = list(counted.values_list("pk", "_sk_total")[:PAGE_SIZE])
            ids = [pk for pk, _ in matches]
            first = list(queryset.filter(pk__in=ids)) if ids else []
            total = matches[0][1] if matches else 0
        else:
            first = list(counted[:PAGE_SIZE])
            total = first[0]._sk_total if first else 0
        paginator = Paginator(first, PAGE_SIZE)
        paginator.count = total
        rows = paginator.page(1)
    else:
        rows = Paginator(queryset, PAGE_SIZE).get_page(number)
    return _page_links(rows, validated_filters)


def service_pagination(request, fetch, *, validated_filters=None):
    """Same page object as ``pagination`` for a service that returns a numbered page.

    ``fetch(page=..., page_size=...)`` returns an object with ``items`` and ``count``. A page
    past the end shows the last one, as ``Paginator.get_page`` does.
    """
    from django.core.paginator import Page, Paginator

    number = _page_number(request)
    result = fetch(page=number, page_size=PAGE_SIZE)
    paginator = Paginator((), PAGE_SIZE)
    paginator.count = result.count
    if number > paginator.num_pages:
        number = paginator.num_pages
        result = fetch(page=number, page_size=PAGE_SIZE)
        paginator = Paginator((), PAGE_SIZE)
        paginator.count = result.count
    return _page_links(Page(list(result.items), number, paginator), validated_filters)


def _page_links(rows, validated_filters):
    from urllib.parse import urlencode

    params = dict(validated_filters or {})
    params.pop("page", None)
    if rows.has_previous():
        rows.previous_url = "?" + urlencode({**params, "page": rows.previous_page_number()})
    if rows.has_next():
        rows.next_url = "?" + urlencode({**params, "page": rows.next_page_number()})
    return rows


def form_error(form, error):
    """Put an internal error on the form and return the status (#325: shared classification)."""
    from skeleton.service_api.internal_errors import classify

    internal = classify(error)
    code = internal.code if internal is not None else None
    if code == "last_administrator":
        form.add_error(None, gettext("A organização precisa manter ao menos um administrador ativo."))
        return 409
    if code == "last_platform_administrator":
        form.add_error(None, gettext("A plataforma precisa manter ao menos um administrador ativo."))
        return 409
    if isinstance(error, ValidationError):
        from skeleton.web.forms import form_error

        form_error(form, error)
        limited = code == "quota_exceeded" or any(
            item.code == "quota_exceeded"
            for items in (error.error_dict.values() if hasattr(error, "error_dict") else [error.error_list])
            for item in items
        )
        return 409 if code == "integrity_conflict" or limited else 400
    if code == "stale_revision":
        form.add_error(None, gettext("O registro foi alterado. Atualize a página antes de tentar novamente."))
    elif code == "live_references":
        form.add_error(None, gettext("Existem vínculos ativos. Revogue-os antes de remover."))
    elif code == "record_sealed":
        form.add_error(None, gettext("O registro está selado e não pode mais ser alterado."))
    elif code == "managed_by_app":
        form.add_error(None, gettext("Oferecido por um aplicativo: só os membros do grupo mudam aqui."))
    else:
        form.add_error(None, gettext("A operação conflita com os dados existentes."))
    return 409


def check_html_revision(form, record):
    if form.cleaned_data["revision"] != record.revision:
        raise ConcurrentUpdate(gettext("Revisão desatualizada."))


@never_cache
def home(request):
    """``/`` of the platform host: "my organizations", or the public home page for anonymous visitors (#622).

    Without a published page an anonymous visitor goes to the login, as before. On an organization
    host ``/`` is rewritten to the organization's route and never reaches this view.
    """
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        from skeleton.appearance.pages import home_page

        page = home_page()
        if not page.published or not page.blocks:
            return redirect_to_login(request.get_full_path())
        return render(request, "skeleton/web/pages/public.html", {"blocks": page.blocks})
    from skeleton.service_api.organizations import OrganizationService
    from skeleton.tenancy.admission import directory
    from skeleton.tenancy.domains import suggestions
    from skeleton.tenancy.invitations import pending_invitation
    from skeleton.web.admission_views import request_rows

    memberships = [
        {"organization_id": item.sysid, "organization_name": item.name, "organization_slug": item.slug}
        for item in OrganizationService().my_organizations(actor=request.user)
    ]
    proof = pending_invitation(request)
    return render(
        request,
        "skeleton/web/home.html",
        {
            "memberships": memberships,
            # Join paths (#25): only the invitation this session opened; never other people's.
            "pending_invitation": {"email": proof.email} if proof else None,
            # The person's own requests (#26, self-discovery) and their email domain's organizations (#28).
            "join_requests": request_rows(request.user),
            "suggested_organizations": [
                {"organization_id": item.organization_id, "organization_name": item.name, "domain": item.domain}
                for item in suggestions(request.user)
            ],
            "join_directory": bool(directory(request.user)),
            # The self-service signup (#715): only when on and below the person's ceiling.
            "can_signup": _can_signup(request.user),
        },
    )


def _can_signup(user):
    from skeleton.tenancy import signup

    return signup.eligible(user)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def leave_organization(request, organization_id):
    """Confirm (GET, no change) and leave (POST with CSRF and the membership revision)."""
    from skeleton.service_api.organizations import OrganizationService
    from skeleton.tenancy.models import Membership

    if current_context().organization_id is None:
        raise Http404
    organization = OrganizationService().current(actor=request.user)
    membership = Membership.objects.filter(user=request.user, is_active=True).first()
    if membership is None:
        raise Http404
    status, error = 200, None
    if request.method == "POST":
        try:
            revision = int(request.POST.get("revision", ""))
        except ValueError:
            revision = None
        try:
            if revision is None:
                raise ConcurrentUpdate("Missing membership revision.")
            with transaction.atomic():
                access_services.leave_organization(request.user, expected_revision=revision)
        except access_services.LastAdministrator:
            status = 409
            error = gettext(
                "Você é a última pessoa que administra esta organização. Designe outro administrador antes de sair."
            )
        except ConcurrentUpdate:
            status = 409
            error = gettext("Seu vínculo mudou desde que esta página foi aberta. Confira e tente de novo.")
        else:
            messages.success(request, gettext("Você saiu de %(name)s.") % {"name": organization.name})
            return redirect("web:home")
    return render(
        request,
        "skeleton/web/leave.html",
        {
            "organization": organization,
            "organization_id": organization_id,
            "revision": membership.revision,
            "error": error,
        },
        status=status,
    )


def _service_form_error(form, error):
    """Show a service error on the form with the same codes as the former internal exceptions."""
    if isinstance(error, service_errors.Conflict) and error.code == "stale_revision":
        return form_error(form, ConcurrentUpdate(gettext("Revisão desatualizada.")))
    if isinstance(error, service_errors.InvalidInput):
        return form_error(form, ValidationError({name: list(messages) for name, messages in error.errors.items()}))
    return form_error(form, ValidationError(error.detail))


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def profile(request):
    """The person's profile. Not wrapped in a savepoint of its own (#1168): the change runs in
    the identity service's savepoint, and the middleware rolls the request back on a 4xx."""
    from skeleton.service_api.identity import IdentityService

    me = IdentityService().me(actor=request.user)
    initial = {
        "first_name": me.first_name,
        "last_name": me.last_name,
        "display_name": me.profile_display_name,
        "timezone": me.timezone,
        "language": me.language,
        "color_scheme": me.color_scheme,
        "user_revision": me.user_revision,
        "profile_revision": me.revision,
    }
    form = ProfileForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        if set(request.POST) - (set(form.fields) | {"csrfmiddlewaretoken"}):
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            values = dict(form.cleaned_data)
            user_revision = values.pop("user_revision")
            profile_revision = values.pop("profile_revision")
            try:
                saved = IdentityService().update_my_profile(
                    actor=request.user,
                    expected_user_revision=user_revision,
                    expected_revision=profile_revision,
                    changes=tuple(values.items()),
                )
                messages.success(request, gettext("Perfil atualizado."))
                response = redirect("web:profile")
                store_cookie(request, response, saved.color_scheme)  # The mirror of the profile (#666).
                return response
            except service_errors.ServiceError as exc:
                status = _service_form_error(form, exc)
        else:
            status = 400
    return render(request, "account/profile.html", {"title": gettext("Perfil"), "form": form}, status=status)


@never_cache
@login_required
@require_http_methods(["POST"])
@transaction.atomic
def color_scheme(request):
    """``POST /me/appearance/``: the light/dark/system switch of the user menu (#666).

    Saves the profile through the identity service (CAS on the profile revision the page showed),
    mirrors it in the cookie and goes back to the page in ``Referer`` only when it is this host's;
    the form never carries the path, so a page does not depend on where it was opened (#483).
    """
    from django.http import HttpResponseBadRequest

    from skeleton.service_api.identity import IdentityService

    form = ColorSchemeForm(request.POST)
    if set(request.POST) - (set(form.fields) | {"csrfmiddlewaretoken"}) or not form.is_valid():
        return HttpResponseBadRequest(gettext("Tema não suportado."), content_type="text/plain; charset=utf-8")
    target = safe_referer(request) or reverse("web:profile")
    response = redirect(target)
    response.status_code = 303
    try:
        saved = IdentityService().update_my_preferences(
            actor=request.user,
            expected_revision=form.cleaned_data["expected_revision"],
            color_scheme=form.cleaned_data["color_scheme"],
        )
    except service_errors.Conflict:
        messages.error(request, gettext("Sua preferência mudou em outra aba ou dispositivo. Confira e tente de novo."))
        return response
    except service_errors.InvalidInput:
        return HttpResponseBadRequest(gettext("Tema não suportado."), content_type="text/plain; charset=utf-8")
    store_cookie(request, response, saved.color_scheme)
    return response


def access_capability(request, kwargs):
    return resource_capability(kwargs.get("resource", ""), method=request.method)


@never_cache
def organization_home(request, organization_id):
    """``/o/<org>/`` (``web:dashboard``): the internal home, or the public page for anonymous visitors (#623).

    Anonymous, on the organization's own host (the site of this very organization) with its public
    page published: the page, with the brand the administrator published. Any other anonymous
    visitor goes to the login, as before (``/o/<uuid>/`` on the main domain is never public). The
    host restricts, it never grants: the page comes from the global mirror, never from the tenant.
    """
    if not request.user.is_authenticated:
        from django.contrib.auth.views import redirect_to_login

        from skeleton.tenancy.pages import published_site_page

        site = getattr(request, "organization_site", None)
        own_host = site is not None and site.organization_id == organization_id
        document = published_site_page(organization_id) if own_host else None
        if document is None:
            return redirect_to_login(request.get_full_path())
        return render(request, "skeleton/web/pages/public.html", {"blocks": document["blocks"]})
    return dashboard(request, organization_id)


@tenant_page()
def dashboard(request, organization_id):
    """The internal home (#624): the published home page, or the default apps, tasks and notifications.

    Tables and the administration live in the settings area (#621); "your membership" stays below.
    """
    from skeleton.common.page_blocks import DEFAULT_ORGANIZATION_HOME
    from skeleton.service_api.organizations import OrganizationService
    from skeleton.tenancy.pages import organization_page
    from skeleton.web.home import render_home

    organization = OrganizationService().current(actor=request.user)
    page = organization_page("home")
    document = page.document if page.published and page.blocks else DEFAULT_ORGANIZATION_HOME
    return render_home(request, organization_id, document, organization=organization)


def member_limit_meter(organization_id):
    """Usage of ``members`` in the current organization for the pages that admit people (#698).

    ``None`` when the organization has no member limit. ``taken`` counts the seats invitations
    reserve; ``full`` is no seat left for a new invitation or entry.
    """
    from django.urls import reverse

    from skeleton.system.limits import MEMBERS, limit_status
    from skeleton.tenancy.invitations import pending_invitations

    status = limit_status(MEMBERS)
    if status.limit is None:
        return None
    reserved = pending_invitations()
    taken = status.used + reserved
    return {
        "used": status.used,
        "limit": status.limit,
        "reserved": reserved,
        "taken": min(taken, status.limit),
        "percent": min(100, round(100 * taken / status.limit)) if status.limit else 100,
        "full": taken >= status.limit,
        "over_limit": status.over_limit,
        "apps_url": reverse("application-list", kwargs={"organization_id": organization_id}),
    }


def _offered_by(resource, item):
    """ "Oferecido por <app>" for what an app's access profile manages (#1059); "" otherwise.

    The marker of a managed role or group, of a managed role's table permission and of a managed
    group's role: those rows change only by the reconciliation, so the list offers no action on them.
    """
    from skeleton.access.profiles import managed_label

    app_label = {
        "roles": lambda: item.managed_by_app,
        "groups": lambda: item.managed_by_app,
        "table-permissions": lambda: item.role.managed_by_app,
        "group-roles": lambda: item.group.managed_by_app,
    }.get(resource, lambda: None)()
    if not app_label:
        return ""
    return gettext("Oferecido por %(app)s") % {"app": managed_label(app_label)}


def _access_value(item, name, record_labels):
    """One column of an access list: the record by its name (#1075), a choice by its label and a
    person by name and e-mail (#1076)."""
    from skeleton.web.people import person_label

    if name == "record_sysid":
        return record_labels.get((item.table_id, item.record_sysid), str(item.record_sysid))
    if item._meta.get_field(name).choices:
        return getattr(item, f"get_{name}_display")()
    value = getattr(item, name)
    if name == "user" and value is not None:
        return person_label(value)
    if name == "membership" and value is not None:
        return person_label(value.user)
    if name == "email" and getattr(item, "name", ""):
        return f"{item.name} ({value})"  # An invitation with the invited person's name.
    return value


@tenant_page(capability=access_capability)
def access_list(request, organization_id, resource):
    model, fields = dedicated_model(resource)
    queryset = model.objects.order_by("created_at", "sysid")
    relations = [name for name in fields if model._meta.get_field(name).is_relation]
    if "membership" in relations:
        relations.append("membership__user__profile")  # The person by name and e-mail (#302, #1076).
    if "user" in relations:
        relations.append("user__profile")
    if relations:
        queryset = queryset.select_related(*relations)
    rows = pagination(request, queryset)
    # The item's name comes first and its code goes on the second line (#767, rule 1 of the tables).
    coded = "code" in fields and "name" in fields
    labels = {name: dedicated_label(model, name) for name in fields}
    shown = ("name", *(name for name in fields if name not in ("code", "name"))) if coded else tuple(fields)
    if resource == "invitations":
        # The invited person by name and e-mail in one column (#1076).
        shown = tuple(name for name in shown if name != "name")
        labels["email"] = gettext("Pessoa")
    grants = resource == "record-grants"
    record_labels = {}
    if grants:
        # The record by its display name, then its table; the UUID goes on the second line (#1075).
        from skeleton.access.record_targets import grant_record_labels

        shown = ("record_sysid", *(name for name in fields if name != "record_sysid"))
        record_labels = grant_record_labels(((item.table, item.record_sysid) for item in rows), user=request.user)
    rows.object_list = [
        {
            "sysid": item.sysid,
            "secondary": item.code if coded else item.record_sysid if grants else item.sysid,
            "revision": item.revision,
            "cells": [
                {**_cell(_access_value(item, name, record_labels), name), "label": labels[name]} for name in shown
            ],
            "offered_by": _offered_by(resource, item),
        }
        for item in rows
    ]
    return render(
        request,
        "skeleton/web/access_list.html",
        {
            "title": get_spec(model._meta.label_lower).label,
            "headings": [labels[name] for name in shown],
            "rows": rows,
            "organization_id": organization_id,
            "resource": resource,
            "is_link": resource in LINKS,
            "create_label": ACCESS_FORM_TEXTS[resource][0],
            "meter": member_limit_meter(organization_id) if resource in ("memberships", "invitations") else None,
        },
    )


@tenant_page(capability=access_capability)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def access_edit(request, organization_id, resource, sysid=None):
    model, fields = dedicated_model(resource)
    item = None
    if sysid:
        if resource in LINKS or resource == "invitations":
            raise Http404
        item = _form_record(request, model.objects.filter(pk=sysid))
        if item is None:
            raise Http404
    form = dedicated_form(
        resource, user=request.user, data=request.POST if request.method == "POST" else None, instance=item
    )
    status = 200
    if request.method == "POST":
        allowed = set(form.fields) | {"csrfmiddlewaretoken"}
        if set(request.POST) - allowed:
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            try:
                if item:
                    check_html_revision(form, item)
                cleaned = dict(form.cleaned_data)
                include_read = cleaned.pop("include_read", False)
                if resource == "memberships" and item is None:
                    cleaned["user"] = _member_identity(cleaned["user"], user=request.user)
                # A savepoint: a refusal after the first write (the "Ler" of a grant) leaves nothing.
                with transaction.atomic():
                    values = dedicated_input(resource, wire_values(cleaned), user=request.user, creating=item is None)
                    if item:
                        saved = update_resource(resource, item, user=request.user, data=values)
                    else:
                        saved = create_resource(resource, user=request.user, data=values, request=request)
                    if resource == "record-grants":
                        _record_grant_done(request, saved, values, include_read=include_read)
                    else:
                        messages.success(request, _access_done(resource, saved, editing=item is not None))
                return redirect("web:access-list", organization_id=organization_id, resource=resource)
            except (
                ValidationError,
                IntegrityError,
                ConcurrentUpdate,
                LiveReferencesExist,
                RecordSealed,
                ManagedRecord,
            ) as exc:
                status = form_error(form, exc)
        else:
            status = 400
    title, submit_label = _access_form_texts(resource, editing=item is not None)
    description, actions = "", []
    if resource == "memberships" and item is None:
        # "Adicionar pessoa" takes someone who already belonged here; anyone else gets an invitation (#1076).
        description = gettext(
            "Adicione pelo e-mail quem já fez parte da organização. Para trazer alguém novo, envie um convite."
        )
        if INVITATIONS_MANAGE in capabilities_for(request.user):
            actions = [
                {
                    "url": reverse(
                        "web:access-create", kwargs={"organization_id": organization_id, "resource": "invitations"}
                    ),
                    "label": gettext("Convidar pessoa"),
                    "kind": "secondary",
                    "icon": "envelope",
                }
            ]
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": title,
            "description": description,
            "actions": actions,
            "submit_label": submit_label,
            "form": form,
            "organization_id": organization_id,
            "cancel_url": reverse("web:access-list", kwargs={"organization_id": organization_id, "resource": resource}),
        },
        status=status,
    )


def _member_identity(value, *, user):
    """The account of "Adicionar pessoa": a UUID as before, or an e-mail resolved without telling
    whether it has an account elsewhere (``member_by_email``, #1076)."""
    from uuid import UUID

    try:
        return str(UUID(str(value).strip()))
    except ValueError:
        return str(access_services.member_by_email(str(value).strip(), user=user).pk)


def _access_done(resource, item, *, editing):
    """The success message of an access form, naming what was done (#1076)."""
    from skeleton.web.people import person_label

    if resource == "memberships":
        person = person_label(item.user)
        if editing:
            return gettext("Vínculo de %(person)s salvo.") % {"person": person}
        return gettext("%(person)s agora faz parte da organização.") % {"person": person}
    if resource == "invitations":
        return gettext("Convite enviado para %(email)s.") % {"email": item.email}
    if resource in ("roles", "groups"):
        texts = {
            ("roles", False): gettext("Papel %(name)s criado."),
            ("roles", True): gettext("Papel %(name)s salvo."),
            ("groups", False): gettext("Grupo %(name)s criado."),
            ("groups", True): gettext("Grupo %(name)s salvo."),
        }
        return texts[(resource, editing)] % {"name": item.name}
    if resource == "member-roles":
        return gettext("Papel %(role)s atribuído a %(person)s.") % {
            "role": item.role.name,
            "person": person_label(item.membership.user),
        }
    if resource == "group-members":
        return gettext("%(person)s entrou no grupo %(group)s.") % {
            "person": person_label(item.membership.user),
            "group": item.group.name,
        }
    if resource == "group-roles":
        return gettext("Papel %(role)s atribuído ao grupo %(group)s.") % {
            "role": item.role.name,
            "group": item.group.name,
        }
    if resource == "table-permissions":
        return gettext("Permissão %(action)s em %(table)s concedida ao papel %(role)s.") % {
            "action": item.get_action_display(),
            "table": item.table.label,
            "role": item.role.name,
        }
    return gettext("Operação concluída.")


def _record_grant_done(request, grant, values, *, include_read):
    """After a record grant (#1075): "Ler" too when asked, a message naming what was granted, and
    a note when the record refers to rows of other tables, which the grant does not reach.

    "Ler" goes through the same service and authorization as the grant itself, in the same
    transaction, and is skipped when the grantee already has it.
    """
    from skeleton.access.models import Action, RecordGrant
    from skeleton.access.record_targets import grant_record_labels, linked_tables
    from skeleton.web.people import person_label

    actions = [grant.get_action_display()]
    if include_read and grant.action != Action.READ:
        if not RecordGrant.objects.filter(
            table_id=grant.table_id,
            record_sysid=grant.record_sysid,
            action=Action.READ,
            membership_id=grant.membership_id,
            group_id=grant.group_id,
            role_id=grant.role_id,
        ).exists():
            create_resource("record-grants", user=request.user, data={**values, "action": Action.READ})
        actions.insert(0, str(Action.READ.label))
    if grant.membership_id:
        grantee = person_label(grant.membership.user)
    else:
        grantee = (grant.group or grant.role).name
    record = grant_record_labels([(grant.table, grant.record_sysid)], user=request.user).get(
        (grant.table_id, grant.record_sysid), str(grant.record_sysid)
    )
    texts = {"grantee": grantee, "actions": ", ".join(actions), "record": record, "table": grant.table.label}
    messages.success(request, gettext("Acesso concedido a %(grantee)s: %(actions)s em %(record)s (%(table)s).") % texts)
    linked = linked_tables(grant.table, grant.record_sysid, user=request.user)
    if linked:
        messages.info(
            request,
            gettext(
                "%(record)s se liga a registros de %(tables)s. A concessão vale só para este registro: se for"
                " preciso acessar aqueles, conceda o acesso a eles também."
            )
            % {"record": record, "tables": ", ".join(linked)},
        )


# Title and button of each access form (#957): the object is named, and the button says what it does.
ACCESS_FORM_TEXTS = {
    "memberships": (gettext_lazy("Adicionar pessoa"), gettext_lazy("Adicionar pessoa")),
    "roles": (gettext_lazy("Novo papel"), gettext_lazy("Criar papel")),
    "groups": (gettext_lazy("Novo grupo"), gettext_lazy("Criar grupo")),
    "invitations": (gettext_lazy("Convidar pessoa"), gettext_lazy("Enviar convite")),
    "member-roles": (gettext_lazy("Atribuir papel a uma pessoa"), gettext_lazy("Atribuir papel")),
    "group-members": (gettext_lazy("Adicionar pessoa a um grupo"), gettext_lazy("Adicionar ao grupo")),
    "group-roles": (gettext_lazy("Atribuir papel a um grupo"), gettext_lazy("Atribuir papel")),
    "table-permissions": (gettext_lazy("Nova permissão de tabela"), gettext_lazy("Conceder permissão")),
    "record-grants": (gettext_lazy("Nova concessão de registro"), gettext_lazy("Conceder acesso")),
}
ACCESS_EDIT_TEXTS = {
    "memberships": (gettext_lazy("Editar vínculo"), gettext_lazy("Salvar vínculo")),
    "roles": (gettext_lazy("Editar papel"), gettext_lazy("Salvar papel")),
    "groups": (gettext_lazy("Editar grupo"), gettext_lazy("Salvar grupo")),
}


def _access_form_texts(resource, *, editing):
    texts = ACCESS_EDIT_TEXTS if editing else ACCESS_FORM_TEXTS
    return texts.get(resource, (gettext_lazy("Editar"), gettext_lazy("Salvar alterações")))


@tenant_page(capability=access_capability)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def access_delete(request, organization_id, resource, sysid):
    model, _ = dedicated_model(resource)
    item = _form_record(request, model.objects.filter(pk=sysid))
    if item is None:
        raise Http404
    form = explicit_form(
        model,
        (),
        user=request.user,
        data=request.POST if request.method == "POST" else None,
        instance=item,
        revision=True,
    )
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                check_html_revision(form, item)
                delete_resource(resource, item, user=request.user)
                if resource == "invitations":
                    messages.success(request, gettext("Convite para %(email)s revogado.") % {"email": item.email})
                return redirect("web:access-list", organization_id=organization_id, resource=resource)
            except (
                ValidationError,
                IntegrityError,
                ConcurrentUpdate,
                LiveReferencesExist,
                RecordSealed,
                ManagedRecord,
            ) as exc:
                status = form_error(form, exc)
        else:
            status = 400
    title, submit_label, confirmation = _access_delete_texts(resource, item)
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": title,
            "form": form,
            "organization_id": organization_id,
            "operation": "delete",
            "submit_label": submit_label,
            "confirmation": confirmation,
            "cancel_url": reverse("web:access-list", kwargs={"organization_id": organization_id, "resource": resource}),
        },
        status=status,
    )


def _access_delete_texts(resource, item=None):
    """Title, button and consequence of removing one access resource (#771); the invitation names
    its e-mail (#1076)."""
    if resource == "memberships":
        return (
            gettext("Remover pessoa"),
            gettext("Remover pessoa"),
            gettext("A pessoa perde o acesso a esta organização e aos dados dela na hora."),
        )
    if resource == "invitations":
        return (
            gettext("Revogar convite"),
            gettext("Revogar convite"),
            gettext("O link do convite para %(email)s deixa de funcionar. Para convidar de novo, envie outro convite.")
            % {"email": getattr(item, "email", "")},
        )
    if resource == "roles":
        return (
            gettext("Remover papel"),
            gettext("Remover papel"),
            gettext("Quem recebia acesso por este papel deixa de recebê-lo."),
        )
    if resource == "groups":
        return (
            gettext("Remover grupo"),
            gettext("Remover grupo"),
            gettext("Os membros do grupo deixam de receber o acesso concedido a ele."),
        )
    return (
        gettext("Revogar acesso"),
        gettext("Revogar"),
        gettext("O acesso concedido por esta ligação deixa de valer na hora."),
    )


@tenant_page()
def catalog(request, organization_id):
    specs = presented_specs(request.user)
    return render(
        request,
        "skeleton/web/catalog.html",
        {
            "title": gettext("Catálogo"),
            "specs": specs,
            "app_groups": grouped_specs(specs),
            "organization_id": organization_id,
        },
    )


@tenant_page()
@require_http_methods(["GET", "POST"])
def global_search(request, organization_id):
    """Search page: the groups of ``skeleton.records.search.global_search`` as links (#584, #1245).

    The term comes only by ``POST`` (with CSRF) and the result is the answer to that very request,
    without a redirect: what the person typed never reaches the address bar, the browser history,
    the server log or the ``Referer`` of the click on a result. ``GET`` shows the empty form,
    whatever its query string, so no link can carry a term.
    """
    from skeleton.records.search import MAX_LIMIT, parse_page_request
    from skeleton.records.search import global_search as run_search

    context = {
        "title": gettext("Busca"),
        "organization_id": organization_id,
        "term": "",
        "searched": False,
        "error": "",
        "groups": [],
    }
    if request.method != "POST":
        return render(request, "skeleton/web/search.html", context)
    try:
        term, limit, only = parse_page_request(request.POST)
        found = run_search(user=request.user, term=term, limit=limit, only=only)
    except ValidationError as exc:
        context.update(term=request.POST.get("q", ""), error=exc.messages[0])
        return render(request, "skeleton/web/search.html", context, status=400)
    groups = []
    for group in found:
        # More of a group: the provider's own screen when it gave one; else the same page again by
        # POST with the largest limit; beyond that, only the table's list, opened without the term.
        capped = group.has_more and not group.more_url and limit >= MAX_LIMIT
        groups.append(
            {
                "key": group.key,
                "label": group.label,
                "hits": group.hits,
                "more_url": group.more_url,
                "expand": group.has_more and not group.more_url and limit < MAX_LIMIT,
                "capped": capped,
                "list_url": reverse("web:records", kwargs={"organization_id": organization_id, "table_key": group.key})
                if capped and group.table_key
                else "",
            }
        )
    context.update(term=term, searched=True, groups=groups, max_limit=MAX_LIMIT)
    return render(request, "skeleton/web/search.html", context)


@tenant_page()
@require_http_methods(["POST"])
def global_search_palette(request, organization_id):
    """The results of the command palette (Ctrl K, #1257): the groups of the search page, few per group.

    Only ``POST`` with CSRF, like the search page (#1245): the term never reaches an address, a log or a
    ``Referer``. The answer is a fragment (the list of options) that ``site.js`` puts in the dialog.
    """
    from skeleton.records.search import global_search as run_search
    from skeleton.records.search import parse_page_request

    context = {"organization_id": organization_id, "groups": [], "error": ""}
    try:
        term, _limit, _only = parse_page_request(request.POST)
        context["term"] = term
        context["groups"] = run_search(user=request.user, term=term, limit=PALETTE_LIMIT)
    except ValidationError as exc:
        context["error"] = exc.messages[0]
    return render(request, "skeleton/web/components/palette-results.html", context)


# Results per group in the palette: enough to choose, few enough for the arrow keys (#1257).
PALETTE_LIMIT = 5


def _recent_next_url(request, organization_id):
    from skeleton.common.links import is_local_path

    candidate = request.POST.get("next", "")
    if is_local_path(candidate):
        return candidate
    return reverse("web:search", kwargs={"organization_id": organization_id})


def _palette_recent_response(request, organization_id, *, items, undo_notice=None):
    from django.utils.cache import patch_cache_control

    response = render(
        request,
        "skeleton/web/components/palette-recent.html",
        {
            "organization_id": organization_id,
            "recent_items": items,
            "undo_notice": undo_notice,
        },
    )
    patch_cache_control(response, private=True, no_store=True)
    return response


@tenant_page()
@require_http_methods(["POST"])
def global_search_palette_recent(request, organization_id):
    """Recent accesses for the Ctrl K palette opened without a term (#1384): POST with CSRF only."""
    from skeleton.records.search import list_recent

    items = list_recent(request.user)
    return _palette_recent_response(request, organization_id, items=items)


@tenant_page()
@require_http_methods(["GET"])
def global_search_recent(request, organization_id):
    """Recent accesses for the search page's deferred region and no-JS fallback (#1384)."""
    from skeleton.records.search import list_recent
    from skeleton.web.fragments import is_fragment_request, render_fragment

    items = list_recent(request.user)
    search_url = reverse("web:search", kwargs={"organization_id": organization_id})
    next_url = search_url if is_fragment_request(request) else request.path
    return render_fragment(
        request,
        "skeleton/web/components/recent-list.html",
        {
            "organization_id": organization_id,
            "recent_items": items,
            "next_url": next_url,
        },
        title=gettext("Acessos recentes"),
        back_url=search_url,
    )


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_remove(request, organization_id):
    """Mark one recent access of the current user as cleared (#1384); never deletes rows by HTTP."""
    from uuid import UUID as _UUID

    from skeleton.records.search import list_recent
    from skeleton.system.recent_access import remove_recent
    from skeleton.web.undo import undo_message

    concept = request.POST.get("concept", "")
    raw_ref = request.POST.get("ref", "")
    try:
        ref = _UUID(raw_ref)
        removed = remove_recent(request.user, concept=concept, ref=ref)
    except (ValueError, TypeError, ValidationError):
        return HttpResponse(status=400)
    undo_url = reverse("web:search-recent-undo", kwargs={"organization_id": organization_id})
    fields = {"scope": "item", "concept": concept, "ref": str(ref)}
    if request.headers.get("X-Requested-With") == "fetch":
        notice = {"message": gettext("Removido dos recentes."), "url": undo_url, "fields": fields} if removed else None
        return _palette_recent_response(request, organization_id, items=list_recent(request.user), undo_notice=notice)
    next_url = _recent_next_url(request, organization_id)
    if removed:
        undo_message(request, gettext("Removido dos recentes."), undo_url, fields={**fields, "next": next_url})
    return redirect(next_url)


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_clear(request, organization_id):
    """Mark every live recent access of the current user in this organization as cleared (#1384)."""
    from skeleton.system.recent_access import clear_recent
    from skeleton.web.undo import undo_message

    batch = clear_recent(request.user)
    undo_url = reverse("web:search-recent-undo", kwargs={"organization_id": organization_id})
    if request.headers.get("X-Requested-With") == "fetch":
        notice = (
            {
                "message": gettext("Recentes limpos."),
                "url": undo_url,
                "fields": {"scope": "all", "batch": batch.isoformat()},
            }
            if batch is not None
            else None
        )
        return _palette_recent_response(request, organization_id, items=(), undo_notice=notice)
    next_url = _recent_next_url(request, organization_id)
    if batch is not None:
        undo_message(
            request,
            gettext("Recentes limpos."),
            undo_url,
            fields={"scope": "all", "batch": batch.isoformat(), "next": next_url},
        )
    return redirect(next_url)


@tenant_page()
@require_http_methods(["POST"])
def global_search_recent_undo(request, organization_id):
    """Restore ``cleared_at = None`` on one item or one clear batch of the current user (#1384)."""
    from datetime import datetime
    from uuid import UUID as _UUID

    from skeleton.records.search import list_recent
    from skeleton.system.recent_access import undo_recent

    scope = request.POST.get("scope", "")
    try:
        if scope == "item":
            concept = request.POST.get("concept", "")
            ref = _UUID(request.POST.get("ref", ""))
            undo_recent(request.user, scope="item", concept=concept, ref=ref)
        elif scope == "all":
            raw_batch = request.POST.get("batch", "")
            batch = datetime.fromisoformat(raw_batch)
            undo_recent(request.user, scope="all", batch=batch)
        else:
            return HttpResponse(status=400)
    except (ValueError, TypeError, ValidationError):
        return HttpResponse(status=400)
    if request.headers.get("X-Requested-With") == "fetch":
        return _palette_recent_response(request, organization_id, items=list_recent(request.user))
    return redirect(_recent_next_url(request, organization_id))


@tenant_page()
def audit(request, organization_id):
    from skeleton.access.policies import is_organization_admin
    from skeleton.audit.filters import operation_choices, parse_audit_filters
    from skeleton.service_api.audit import AuditLogService

    filters = parse_audit_filters(request.GET)
    rows = service_pagination(
        request,
        lambda **page: AuditLogService().events(actor=request.user, **filters, **page),
        validated_filters={name: value for name, value in request.GET.dict().items() if value != ""},
    )
    rows.object_list = audit_rows(rows)
    # Domain events of the same request, still retained, for the administrator (#184).
    related = ()
    if "request_id" in filters and is_organization_admin(request.user):
        related = AuditLogService().related_domain_events(actor=request.user, request_id=filters["request_id"])
    return render(
        request,
        "skeleton/web/audit.html",
        {
            "title": gettext("Auditoria"),
            "rows": rows,
            "organization_id": organization_id,
            "filters": request.GET,
            "operations": operation_choices(),
            "related_events": related,
            # Actors by name, one lookup for the page (#475).
            "people": people_labels((row.get("actor_sysid") for row in rows.object_list), actor=request.user),
            # The filtered audit as CSV, for the administrator (#186).
            "can_export_audit": is_organization_admin(request.user),
        },
    )


@tenant_page()
def records(request, organization_id, table_key, deleted=False):
    spec = exposed_spec(table_key)
    queryset = record_queryset(
        spec, user=request.user, action="restore" if deleted else "read", include_deleted=deleted
    ).order_by("created_at", "sysid")
    if deleted:
        queryset = queryset.filter(deleted_at__isnull=False)
    from skeleton.records.services import filter_records

    queryset = filter_records(queryset, spec, request.GET, ignore_empty=True)
    filters = {name: value for name, value in request.GET.items() if value != ""}
    queryset = queryset.only(*list_fields(spec))
    rows = pagination(request, queryset, validated_filters=filters, search_fields=spec.search_fields or ())
    presentation = list_context(spec, rows.object_list, user=request.user, params=filters)
    return render(
        request,
        "skeleton/web/records.html",
        {
            "title": spec.label or spec.model._meta.verbose_name_plural,
            "description": spec.description,
            "rows": rows,
            "organization_id": organization_id,
            "table_key": table_key,
            "can_create": not deleted and can_action(spec, request.user, "create"),
            "can_restore": can_action(spec, request.user, "restore"),
            # CSV export of the same filters, by job (#182).
            "can_export": not deleted,
            "export_filters": {name: value for name, value in filters.items() if name not in {"page", "page_size"}},
            "deleted": deleted,
            "breadcrumbs": record_breadcrumbs(spec, organization_id),
            **presentation,
        },
    )


def can_action(spec, user, action):
    """Whether to offer a table action; the list already authorized the table and its app (#302)."""
    from skeleton.access.policies import has_table_permission
    from skeleton.system.record_operations import require_operation

    try:
        require_operation(spec, action)
    except PermissionDenied:
        return False
    return has_table_permission(spec.model, user=user, action=action)


@tenant_page()
def record_detail(request, organization_id, table_key, sysid):
    spec = exposed_spec(table_key)
    item = record_queryset(spec, user=request.user).filter(pk=sysid).first()
    if item is None:
        raise Http404
    permissions = record_permissions(item, spec, user=request.user)
    from skeleton.web.icons import concept_icon

    # The colour of an action follows what it does (#769): editing is the main one, removing is red.
    names = {
        "update": ("web:record-edit", gettext("Editar"), "primary", "pencil"),
        "manage_access": ("web:record-access", gettext("Gerenciar acesso"), "secondary", concept_icon("roles")),
        "delete": ("web:record-delete", gettext("Remover"), "danger", "trash"),
    }
    actions = [
        {
            "url": reverse(
                route, kwargs={"organization_id": organization_id, "table_key": table_key, "sysid": item.pk}
            ),
            "label": label,
            "kind": kind,
            "icon": icon,
        }
        for action, (route, label, kind, icon) in names.items()
        if permissions[action]
    ]
    from skeleton.comments.views import panel_context as comments_panel
    from skeleton.files.views import panel_context
    from skeleton.records.timeline import timeline_for
    from skeleton.service_api.flows import FlowService

    timeline = timeline_for(request.user, spec, item)
    if request.method == "GET" and spec.global_search is not None:
        from skeleton.service_api.search import SearchService

        SearchService().record_recent_access(actor=request.user, concept=spec.model._meta.label_lower, ref=item.pk)
    return render(
        request,
        "skeleton/web/detail.html",
        {
            "processes": FlowService().subject_processes(actor=request.user, table_key=table_key, sysid=sysid),
            "attachments": panel_context(spec, item, user=request.user),
            "comments": comments_panel(spec, item, user=request.user),
            # Printable documents (#1188): only the placeholder; the list arrives in a deferred region.
            "documents": getattr(spec, "documents", None) is not None,
            # Audit and attachments of the record, each filtered for the reader (#185).
            "timeline": timeline,
            "timeline_people": people_labels((entry.actor_id for entry in timeline), actor=request.user),
            "record": {"sysid": item.sysid},
            "title": safe_record_label(item, spec),
            "actions": actions,
            "organization_id": organization_id,
            "breadcrumbs": record_breadcrumbs(spec, organization_id),
            "table_key": table_key,
            **detail_sections(item, spec, user=request.user),
        },
    )


def _form_record(request, queryset):
    """The record a form shows or writes: locked only when the request writes it (#288).

    A GET only renders the page; taking FOR UPDATE there would wait behind concurrent writes
    and, before the organization lock of a POST, break the documented lock order.
    """
    if request.method == "POST":
        queryset = queryset.select_for_update()
    return queryset.first()


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def record_edit(request, organization_id, table_key, sysid=None, operation="edit"):
    spec = exposed_spec(table_key)
    item = None
    action = {"edit": "update", "delete": "delete", "restore": "restore", "access": "manage_access"}[operation]
    if sysid:
        queryset = record_queryset(
            spec, user=request.user, action=action, include_deleted=operation == "restore"
        ).filter(pk=sysid)
        if operation == "restore":
            # Only a tombstone is restored; a live record answers like a missing one (#288).
            queryset = queryset.filter(deleted_at__isnull=False)
        item = _form_record(request, queryset)
        if item is None:
            raise Http404
        if operation == "access":
            require_access_management(item, user=request.user)
    else:
        record_queryset(spec, user=request.user, action="create")
    names = (
        ACCESS_FIELDS if operation == "access" else (() if operation in ("delete", "restore") else spec.write_fields)
    )
    if operation == "edit":
        form = record_form(
            spec, user=request.user, data=request.POST if request.method == "POST" else None, instance=item
        )
    else:
        form = explicit_form(
            spec.model,
            names,
            user=request.user,
            data=request.POST if request.method == "POST" else None,
            instance=item,
            revision=item is not None,
        )
    status = 200
    if request.method == "POST":
        if set(request.POST) - (set(form.fields) | {"csrfmiddlewaretoken"}):
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif form.is_valid():
            try:
                if item:
                    check_html_revision(form, item)
                values = wire_values(form.cleaned_data)
                if item is None:
                    item = create_record(
                        spec, user=request.user, data=values, image_draft=form.cleaned_data.get(IMAGE_DRAFT)
                    )
                elif operation == "access":
                    change_record_access(item, user=request.user, data=values)
                elif operation in ("delete", "restore"):
                    (delete_record if operation == "delete" else restore_record)(item, user=request.user)
                else:
                    update_record(item, spec, user=request.user, data=values)
                if operation == "delete":
                    if can_action(spec, request.user, "restore"):
                        # Reversible from the list: a toast with "Desfazer" posts the restore (#1260).
                        undo_message(
                            request,
                            gettext("Registro removido."),
                            reverse(
                                "web:record-restore",
                                kwargs={"organization_id": organization_id, "table_key": table_key, "sysid": item.pk},
                            ),
                            fields={"revision": item.revision},
                        )
                    return redirect("web:records", organization_id=organization_id, table_key=table_key)
                if operation == "access":
                    try:
                        require_record_action(item, user=request.user, action="read")
                    except PermissionDenied:
                        return redirect(
                            "web:record-access", organization_id=organization_id, table_key=table_key, sysid=item.pk
                        )
                return redirect("web:record", organization_id=organization_id, table_key=table_key, sysid=item.pk)
            except (
                ValidationError,
                IntegrityError,
                ConcurrentUpdate,
                LiveReferencesExist,
                RecordSealed,
                ManagedRecord,
            ) as exc:
                status = form_error(form, exc)
        else:
            status = 400
    cancel_kwargs = {"organization_id": organization_id, "table_key": table_key}
    cancel_route = "web:deleted-records" if operation == "restore" else "web:records"
    readable = False
    if item is not None and operation != "restore":
        try:
            require_record_action(item, user=request.user, action="read")
        except PermissionDenied:
            pass
        else:
            readable = True
            cancel_route = "web:record"
            cancel_kwargs["sysid"] = item.pk
    # The destructive action at the other end of the form bar (#1279), only where the detail
    # page would offer it too; the delete page still revalidates on its own.
    delete_url = None
    if operation == "edit" and item is not None and record_permissions(item, spec, user=request.user)["delete"]:
        delete_url = reverse(
            "web:record-delete", kwargs={"organization_id": organization_id, "table_key": table_key, "sysid": item.pk}
        )
    table_label = spec.label or spec.model._meta.verbose_name_plural
    # The record is named only to who may read it (a delete-only grant sees no title).
    record_label = f"“{safe_record_label(item, spec)}”" if readable else gettext("O registro")
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": {
                "edit": gettext("Editar registro") if item else gettext("Novo registro"),
                "delete": gettext("Remover registro"),
                "restore": gettext("Restaurar registro"),
                "access": gettext("Gerenciar acesso"),
            }[operation],
            "description": table_label,
            "form": form,
            "organization_id": organization_id,
            "table_key": table_key,
            "cancel_url": reverse(cancel_route, kwargs=cancel_kwargs),
            "delete_url": delete_url,
            "record": {"sysid": item.sysid} if item else None,
            "operation": operation,
            "submit_label": {
                "edit": gettext("Salvar alterações") if item else gettext("Criar registro"),
                "delete": gettext("Remover registro"),
                "restore": gettext("Restaurar registro"),
                "access": gettext("Salvar acesso"),
            }[operation],
            "confirmation": {
                "delete": gettext(
                    "%(record)s sai das listas de %(table)s. Quem pode restaurar registros desta tabela "
                    "consegue trazê-lo de volta, com os mesmos dados, na lista de removidos."
                ),
                "restore": gettext("%(record)s volta às listas de %(table)s, com os mesmos dados de antes."),
            }.get(operation, "")
            % {"record": record_label, "table": table_label}
            or None,
            "breadcrumbs": record_breadcrumbs(spec, organization_id),
            **form_sections(form, spec, instance=item, user=request.user, operation=operation),
        },
        status=status,
    )


@tenant_page()
@require_http_methods(["GET"])
def reference_picker(request, organization_id, table_key, field_name):
    from urllib.parse import urlencode

    from django.urls import reverse

    from skeleton.records.references import reference_request

    spec = exposed_spec(table_key)
    data, item, access = reference_request(spec, field_name, user=request.user, params=request.GET)
    if item is None:
        back_url = reverse("web:record-create", kwargs={"organization_id": organization_id, "table_key": table_key})
    else:
        back_url = reverse(
            "web:record-access" if access else "web:record-edit",
            kwargs={"organization_id": organization_id, "table_key": table_key, "sysid": item.pk},
        )
    params = request.GET.dict()

    def page_url(number):
        return "?" + urlencode({**params, "page": number})

    return render(
        request,
        "skeleton/web/reference_picker.html",
        {
            "title": gettext("Selecionar referência"),
            "organization_id": organization_id,
            "options": data["results"],
            "count": data["count"],
            "back_url": back_url,
            "previous_url": page_url(data["page"] - 1) if data["page"] > 1 else None,
            "next_url": page_url(data["page"] + 1) if data["page"] * data["page_size"] < data["count"] else None,
            "picker_context": {
                "table_key": table_key,
                "field_name": field_name,
                "record": str(item.pk) if item else None,
            },
        },
    )
