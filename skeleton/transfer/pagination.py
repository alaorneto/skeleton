"""Bounded keyset pages shared by record and audit exports (#1438)."""


class TooManyRows(Exception):
    """The export cannot be published, including when the excess appeared mid-stream."""


def export_pages(rows, limit):
    # An unordered probe can stop after limit + 1 matches and avoids serializing
    # an already oversized export. READ COMMITTED may still see new rows later.
    if limit < 0 or rows.order_by()[limit : limit + 1].exists():
        raise TooManyRows
    remaining = limit
    ordered = rows.order_by("pk")
    while True:
        size = min(500, remaining + 1)
        page = list(ordered[:size])
        if len(page) > remaining:
            raise TooManyRows
        if page:
            yield page
        if len(page) < size:
            return
        remaining -= len(page)
        ordered = rows.filter(pk__gt=page[-1].pk).order_by("pk")
