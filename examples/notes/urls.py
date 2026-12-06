from django.urls import path

from .views import home, note, request_publication, summary

app_name = "example_notes"
urlpatterns = [
    path("", home, name="home"),
    path("summary/", summary, name="summary"),
    path("notes/<uuid:note_id>/", note, name="note"),
    path("notes/<uuid:note_id>/publication/", request_publication, name="request-publication"),
]
