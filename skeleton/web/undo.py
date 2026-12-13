"""A short notice with "Desfazer" after a reversible action (#1260).

``undo_message(request, text, url, fields=...)`` adds a success message and keeps, in the session,
where the undo goes: a local path of this site and a few hidden fields (a revision, an id). The
page shows the message with a ``POST`` form to that path, CSRF included; ``site.js`` turns it into
a toast that leaves after 6 seconds. Without JavaScript the same message and button stay in the
messages area. The view at ``url`` authorizes and validates again: the notice grants nothing.

Only for actions the person can take back from the same screen; irreversible actions keep the
confirmation page (``skeleton.web.confirm``).
"""

from __future__ import annotations

import secrets

from django.contrib import messages
from django.utils.translation import gettext

from skeleton.common.links import has_unsafe_characters

__all__ = ["pop_undo", "undo_message"]

SESSION_KEY = "_skeleton_undo"
TAG = "undo-"
KEEP = 5
MAX_FIELDS = 4
MAX_VALUE = 200


def _local_path(url: object) -> bool:
    return (
        isinstance(url, str)
        and url.startswith("/")
        and not url.startswith("//")
        and not has_unsafe_characters(url)
        and not any(character.isspace() for character in url)
        and len(url) <= 2000
    )


def undo_message(request, text, url, *, fields=None, label=None, level=messages.SUCCESS) -> None:
    """Add ``text`` with an undo that posts ``fields`` to the local path ``url``.

    ``ValueError`` for a path outside this site (``//host``, ``https://…``, a backslash or a control
    character) or for more than four fields, or a value longer than 200 characters.
    """
    if not _local_path(url):
        raise ValueError("The undo goes only to a local path of this site.")
    values = {str(name): str(value) for name, value in (fields or {}).items()}
    if len(values) > MAX_FIELDS or any(len(value) > MAX_VALUE or len(name) > 60 for name, value in values.items()):
        raise ValueError("An undo carries at most four short hidden fields.")
    token = secrets.token_urlsafe(9)
    store = dict(request.session.get(SESSION_KEY) or {})
    store[token] = {"url": url, "fields": values, "label": str(label or gettext("Desfazer"))}
    request.session[SESSION_KEY] = dict(list(store.items())[-KEEP:])
    messages.add_message(request, level, text, extra_tags=f"undo {TAG}{token}")


def pop_undo(request, message) -> dict | None:
    """The undo of a message being shown, once; ``None`` for a message without one or already shown."""
    session = getattr(request, "session", None)
    tags = str(getattr(message, "extra_tags", "") or "").split()
    token = next((tag[len(TAG) :] for tag in tags if tag.startswith(TAG)), None)
    if session is None or not token:
        return None
    store = dict(session.get(SESSION_KEY) or {})
    action = store.pop(token, None)
    if action is None:
        return None
    session[SESSION_KEY] = store
    if not _local_path(action.get("url")):
        return None
    return action
