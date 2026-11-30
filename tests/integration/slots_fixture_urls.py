"""A test URLconf for the interface slots (#1052): a screen of the owner app and routes of the contributor.

``slots_orders`` owns a customer screen with one slot of each kind (and a portal screen with an
external slot); ``slots_crm`` contributes to them and owns the routes its links point to. Mounted
like ``app_routing`` mounts a manifest: ``<ORG>apps/<label>/`` with the app's label as namespace,
and the portal routes through ``portal_urlpatterns``. Loaded only by tests marked
``needs_example_app`` (the panel template belongs to the example app).
"""

from types import SimpleNamespace

from django.http import HttpResponse
from django.template import engines
from django.urls import include, path

from config.urls import urlpatterns as core_urlpatterns
from skeleton.tenancy.routing import ORG
from skeleton.web.app_routing import portal_urlpatterns
from skeleton.web.views import portal_page, tenant_page

ORDERS, CRM = "slots_orders", "slots_crm"

MEMBER_PAGE = """{% extends "skeleton/web/base.html" %}{% load skeleton_slots %}
{% block title %}Cliente · {{ site_name }}{% endblock %}
{% block content %}
{% slot_items "slots_orders.customer_highlights" customer_id=customer_id as found %}
<div class="page-header"><div class="min-w-0"><p class="page-eyebrow">Pedidos</p><h1>Cliente</h1><p class="page-description" id="found">{{ found|length }} destaque(s) de outras apps.</p></div>
<nav class="toolbar" aria-label="Ações">{% render_slot "slots_orders.customer_actions" customer_id=customer_id %}</nav></div>
<nav class="link-tabs" aria-label="Seções do cliente"><a href="{{ request.path }}" aria-current="page">Resumo</a>{% render_slot "slots_orders.customer_tabs" customer_id=customer_id %}</nav>
{% render_slot "slots_orders.customer_notices" customer_id=customer_id %}
{% render_slot "slots_orders.customer_highlights" customer_id=customer_id %}
{% render_slot "slots_orders.customer_panels" customer_id=customer_id %}
{% endblock %}"""

PORTAL_PAGE = """{% extends "skeleton/portal/base.html" %}{% load skeleton_slots %}
{% block title %}Seu cadastro{% endblock %}
{% block content %}<h1>Seu cadastro</h1>{% render_slot "slots_orders.portal_notices" customer_id=customer_id %}{% endblock %}"""


def _render(source, request, customer_id):
    return HttpResponse(engines["django"].from_string(source).render({"customer_id": customer_id}, request))


@tenant_page()
def customer(request, organization_id, customer_id):
    return _render(MEMBER_PAGE, request, customer_id)


@portal_page
def portal_customer(request, organization_id, customer_id):
    return _render(PORTAL_PAGE, request, customer_id)


def target(request, organization_id, customer_id=None):
    return HttpResponse("ok")


ORDERS_ROUTES = [path("customers/<uuid:customer_id>/", customer, name="customer")]
CRM_ROUTES = [
    path("customers/<uuid:customer_id>/loyalty/", target, name="loyalty"),
    path("customers/<uuid:customer_id>/history/", target, name="history"),
    path("summary/", target, name="summary"),
]
urlpatterns = [
    path(f"{ORG}apps/{ORDERS}/", include((ORDERS_ROUTES, ORDERS), namespace=ORDERS)),
    path(f"{ORG}apps/{CRM}/", include((CRM_ROUTES, CRM), namespace=CRM)),
    *portal_urlpatterns(
        SimpleNamespace(
            app_label=ORDERS,
            portal_urls=[path("customers/<uuid:customer_id>/", portal_customer, name="customer")],
            portal_api_urls=None,
        )
    ),
    *portal_urlpatterns(
        SimpleNamespace(
            app_label=CRM,
            portal_urls=[path("customers/<uuid:customer_id>/", target, name="customer")],
            portal_api_urls=None,
        )
    ),
    *core_urlpatterns,
]
