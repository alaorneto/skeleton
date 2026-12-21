from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache

from skeleton.access import services as access_services
from skeleton.access.capabilities import has_any_capability, require_admin_surface, require_resource_capability
from skeleton.accounts.mfa import mfa_required
from skeleton.service_api import errors as service_errors
from skeleton.tenancy.context import current_context
from skeleton.web.errors import error_response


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
