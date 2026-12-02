from django.urls import path

from skeleton.api.billing import BillingActionAPI, BillingAPI, ConsumptionAPI

urlpatterns = [
    path("api/v1/o/<uuid:organization_id>/billing/", BillingAPI.as_view(), name="api-billing"),
    # Before the actions: "consumption" is a reading, not an action (#1087).
    path(
        "api/v1/o/<uuid:organization_id>/billing/consumption/",
        ConsumptionAPI.as_view(),
        name="api-billing-consumption",
    ),
    path(
        "api/v1/o/<uuid:organization_id>/billing/<slug:action>/", BillingActionAPI.as_view(), name="api-billing-action"
    ),
]
