"""Bounded reads of a projection, including with server-side cursors disabled."""


def iter_values(rows, *fields, size=1000):
    """Yield tuples in primary key order without caching the whole queryset."""
    if size < 1:
        raise ValueError("Page size must be positive.")
    projection = rows.order_by("pk").values_list("pk", *fields)
    remaining = projection
    while True:
        page = list(remaining[:size])
        for row in page:
            yield row[1:]
        if len(page) < size:
            return
        remaining = projection.filter(pk__gt=page[-1][0])
