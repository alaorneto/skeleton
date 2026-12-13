"""Helpers shared by the platform administration views (#929)."""

from django.apps import apps


def _model(label):
    return apps.get_model(label)


def _search(request):
    query = request.GET.get("q", "").strip()[:200]
    return query, ({"q": query} if query else {})


def _show_chips(request, filters, options, *, requested=None):
    """The "Mostrar:" chips of a platform list (#1305): ``options`` is ``[(key, label), ...]``, the first
    with key ``""`` (all). Returns the chosen key, from a closed list, the chips for
    ``components/filter-chips.html`` and the filters to keep in the pagination links.
    """
    from urllib.parse import urlencode

    keys = {key for key, _label in options}
    show = request.GET.get("show", "") if requested is None else requested
    show = show if show in keys else ""
    chips = []
    for key, label in options:
        params = {**filters, **({"show": key} if key else {})}
        chips.append(
            {"key": key, "label": label, "url": "?" + urlencode(params) if params else "?", "current": key == show}
        )
    return show, chips, ({**filters, "show": show} if show else filters)
