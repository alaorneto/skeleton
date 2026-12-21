from django.urls import path

from skeleton.tenancy.routing import ORG

from . import views

app_name = "documents"
urlpatterns = [
    # The portal of external people (#1445): download only, decided by the table's external reader.
    path("portal/<uuid:organization_id>/documents/<uuid:document_id>/", views.portal_download, name="portal-download"),
    # Templates of documents, in the organization's settings area (#1185).
    path(f"{ORG}admin/documents/templates/", views.template_list, name="templates"),
    path(f"{ORG}admin/documents/templates/new/", views.template_create, name="template-create"),
    path(f"{ORG}admin/documents/templates/<uuid:template_id>/", views.template_detail, name="template"),
    path(
        f"{ORG}admin/documents/templates/<uuid:template_id>/duplicate/",
        views.template_duplicate,
        name="template-duplicate",
    ),
    path(
        f"{ORG}admin/documents/templates/<uuid:template_id>/images/<slug:image>/",
        views.template_image,
        name="template-image",
    ),
    # Images of the texts of a template (#1392): sent by its administrator, read by the members.
    path(
        f"{ORG}admin/documents/templates/<uuid:template_id>/text-images/",
        views.template_text_image_upload,
        name="template-text-image-upload",
    ),
    path(f"{ORG}documents/images/<uuid:image_id>/", views.template_text_image, name="template-text-image"),
    # Images of the texts of an app's model (#1393), while the app is effective in the organization.
    path(
        f"{ORG}documents/models/<str:model_id>/images/<slug:name>/",
        views.model_text_image,
        name="model-text-image",
    ),
    path(
        f"{ORG}admin/documents/templates/<uuid:template_id>/preview/",
        views.template_preview,
        name="template-preview",
    ),
    path(
        f"{ORG}admin/documents/templates/<uuid:template_id>/<slug:action>/",
        views.template_action,
        name="template-action",
    ),
    path(
        f"{ORG}admin/documents/app-templates/<str:model_id>/copy/",
        views.app_template_copy,
        name="app-template-copy",
    ),
    path(f"{ORG}admin/documents/previews/<uuid:preview_id>/", views.preview_page, name="preview"),
    path(f"{ORG}admin/documents/previews/<uuid:preview_id>/status/", views.preview_status, name="preview-status"),
    path(
        f"{ORG}admin/documents/previews/<uuid:preview_id>/download/",
        views.preview_download,
        name="preview-download",
    ),
    # Issued documents (#1186): the page, its status for operation_status and the download.
    path(f"{ORG}documents/<uuid:document_id>/", views.document_page, name="document"),
    path(f"{ORG}documents/<uuid:document_id>/status/", views.document_status, name="document-status"),
    path(f"{ORG}documents/<uuid:document_id>/download/", views.document_download, name="download"),
    # Documents of a record (#1188): the deferred panel of its page and the page to issue one.
    path(f"{ORG}tables/<str:table_key>/<uuid:sysid>/documents/", views.record_panel, name="record-panel"),
    path(f"{ORG}tables/<str:table_key>/<uuid:sysid>/documents/new/", views.issue_page, name="issue"),
]
