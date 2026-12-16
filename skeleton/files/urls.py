from django.urls import path

from skeleton.tenancy.routing import ORG

from . import image_views, views

app_name = "files"
urlpatterns = [
    # The portal of external people (#534): download only, never upload, removal or restoration.
    path("portal/<uuid:organization_id>/files/<uuid:attachment_id>/", views.portal_download, name="portal-download"),
    # Images of formatted text (#1372): the address the Markdown cites, and the upload of the editor.
    path(f"{ORG}images/", image_views.image_upload, name="image-upload"),
    path(f"{ORG}images/<uuid:image_id>/", image_views.image_view, name="image"),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/attachments/",
        views.upload,
        name="upload",
    ),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/attachments/<uuid:attachment_id>/download/",
        views.download,
        name="download",
    ),
    path(
        f"{ORG}tables/<str:table_key>/<uuid:sysid>/attachments/<uuid:attachment_id>/remove/",
        views.remove,
        name="remove",
    ),
]
