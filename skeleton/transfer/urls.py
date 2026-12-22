from django.urls import path

from skeleton.tenancy.routing import ORG

from . import views

app_name = "transfer"
urlpatterns = [
    path(f"{ORG}transfers/", views.transfer_list, name="list"),
    path(f"{ORG}transfers/import/", views.import_start, name="import-start"),
    path(f"{ORG}transfers/<uuid:sysid>/", views.transfer_detail, name="detail"),
    path(f"{ORG}transfers/<uuid:sysid>/status/", views.transfer_status, name="status"),
    path(f"{ORG}transfers/<uuid:sysid>/lines/", views.import_lines, name="lines"),
    path(f"{ORG}transfers/<uuid:sysid>/errors/", views.import_problems, name="errors"),
    path(f"{ORG}transfers/<uuid:sysid>/download/", views.transfer_download, name="download"),
    path(f"{ORG}transfers/<uuid:sysid>/report/", views.report_download, name="report"),
    path(f"{ORG}transfers/<uuid:sysid>/apply/", views.import_confirm, name="apply"),
    path(f"{ORG}tables/<str:table_key>/export/", views.export_request, name="export"),
    path(f"{ORG}audit/export/", views.audit_export_request, name="audit-export"),
    path(f"{ORG}tables/<str:table_key>/import/", views.import_request, name="import"),
    path(f"{ORG}tables/<str:table_key>/import/example/", views.import_example, name="import-example"),
]
