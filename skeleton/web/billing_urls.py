from django.urls import path

from skeleton.tenancy.routing import ORG
from skeleton.web.billing import billing_action, billing_overview, billing_package, billing_pay
from skeleton.web.consumption import consumption, consumption_action

urlpatterns = [
    path(f"{ORG}billing/", billing_overview, name="billing-overview"),
    # Before the actions: "package" and "consumption" would match an action slug.
    path(f"{ORG}billing/package/", billing_package, name="billing-package"),
    path(f"{ORG}billing/consumption/", consumption, name="billing-consumption"),
    path(f"{ORG}billing/consumption/<slug:action>/", consumption_action, name="consumption-action"),
    path(f"{ORG}billing/<slug:action>/", billing_action, name="billing-action"),
    path(f"{ORG}billing/invoices/<uuid:invoice_id>/pay/", billing_pay, name="billing-pay"),
]
