from django.http import Http404
from django.views.decorators.http import require_safe

from skeleton.accounts.platform import is_platform_admin
from skeleton.flows.catalog import platform_catalog
from skeleton.flows.catalog_views import render_catalog
from skeleton.flows.registry import flow_problems

from .guards import platform_page


@require_safe
def catalog(request, key=None):
    if request.user.is_authenticated and not is_platform_admin(request.user):
        raise Http404
    return _catalog(request, key)


@platform_page
def _catalog(request, key):
    return render_catalog(request, platform_catalog(key), key, platform=True, problems=flow_problems())
