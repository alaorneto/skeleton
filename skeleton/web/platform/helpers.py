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


def list_search(rows, term, fields=()):
    """Listas por GET preservam os filtros e a paginação atuais."""
    from django.core.exceptions import ValidationError

    from skeleton.common.text_query import parse_query
    from skeleton.system.search import filter_text, search_people_rows

    try:
        if not fields:
            return search_people_rows(rows, term)
        return filter_text(rows, fields, parse_query(term, config="simple"))
    except ValidationError:
        return rows.none()


def memory_filter(term):
    from django.core.exceptions import ValidationError

    from skeleton.common.text_match import match_text
    from skeleton.common.text_query import parse_query

    if not term:
        return lambda *fields: True
    try:
        query = parse_query(term)
    except ValidationError:
        return lambda *fields: False
    return lambda *fields: match_text(query, tuple(map(str, fields))).score > 0
