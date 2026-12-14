"""The answer of a live search route (#1348), public to apps (``skeleton.system.import_boundary``).

A field that searches its options on the server (``LiveSearch``/``LiveSearchMultiple`` in
``skeleton.web.form_widgets``) sends the term to a route of the app while the person types. The
route is the app's own view: it authorizes like any other view of the app and calls
``live_search_response`` with the function that searches through the app's services.

The term only travels in the body of a ``POST`` with the CSRF token, never in the URL, and it is
never written to a log (docs/privacy.md). The answer is data, never HTML: the browser inserts each
text with ``textContent``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice

from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.utils.cache import add_never_cache_headers
from django.utils.translation import gettext as _

__all__ = ["TERM_MAX_LENGTH", "LiveOption", "live_search_response"]

#: The longest term a route accepts; the field sends at most this much.
TERM_MAX_LENGTH = 100
#: The fewest characters searched; a shorter term answers an empty list without calling ``search``.
TERM_MIN_LENGTH = 2


@dataclass(frozen=True, slots=True)
class LiveOption:
    """One option of a live search: the value sent by the form, its label and an optional detail line.

    The detail is a short second line under the label ("CPF ···.456.789-··", a code, a date): never a
    secret, because it is shown to whoever may read the option.
    """

    value: str
    label: str
    detail: str = ""

    def as_json(self) -> dict[str, str]:
        return {"value": str(self.value), "label": str(self.label), "detail": str(self.detail)}


def live_search_response(
    request: HttpRequest,
    search: Callable[[str], Iterable[LiveOption]],
    *,
    limit: int = 20,
    min_length: int = TERM_MIN_LENGTH,
) -> HttpResponse:
    """Answer a live search: ``{"results": [...], "more": bool}``.

    - Only ``POST`` (405 otherwise): the CSRF middleware checks the token, so the view must not be
      ``csrf_exempt``.
    - The term is ``q`` in the body, trimmed. Longer than ``TERM_MAX_LENGTH``: 400. Shorter than
      ``min_length``: an empty list, without calling ``search``.
    - ``search(term)`` is called once and read up to ``limit + 1`` options; ``more`` says there were
      more than ``limit``. It runs in the request's context, with the app's authorization.
    - The answer is never cached and never echoes the term.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    term = (request.POST.get("q") or "").strip()
    if len(term) > TERM_MAX_LENGTH:
        response: HttpResponse = JsonResponse(
            {"error": _("Digite no máximo %(max)d caracteres.") % {"max": TERM_MAX_LENGTH}}, status=400
        )
        add_never_cache_headers(response)
        return response
    found: list[LiveOption] = []
    if len(term) >= min_length:
        found = list(islice(search(term), max(limit, 0) + 1))
    more = len(found) > limit
    response = JsonResponse({"results": [option.as_json() for option in found[:limit]], "more": more})
    add_never_cache_headers(response)
    return response
