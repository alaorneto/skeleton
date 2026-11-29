"""Helpers shared by the platform administration views (#929)."""

from django.apps import apps


def _model(label):
    return apps.get_model(label)


def _search(request):
    query = request.GET.get("q", "").strip()[:200]
    return query, ({"q": query} if query else {})
