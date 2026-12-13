from django.urls import path

from . import views

app_name = "skeleton_support"
urlpatterns = [
    path("", views.home, name="home"),
    path("new/", views.new, name="new"),
    path("tickets/<uuid:ticket_id>/", views.ticket, name="ticket"),
    path("tickets/<uuid:ticket_id>/<slug:action>/", views.action, name="action"),
]
