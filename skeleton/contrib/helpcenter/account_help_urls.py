"""Routes of the help center outside any organization: the core mounts them at ``/help/`` (#1328)."""

from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", views.search, name="search"),
    path("c/<slug:category_id>/", views.category, name="category"),
    path("a/<slug:app_label>/<slug:slug>/", views.article, name="article"),
]
