"""The confirmation step of an irreversible action (#769).

An action that cannot be undone, or that affects other people, is never one click away. The
button on the screen is a link to the action's own URL; a GET there shows what is about to
happen (the target, the consequence, a red button and "Cancelar"), and the red button POSTs to
the same URL, exactly as before. The POST is unchanged: same view, same CSRF, same revision.

    @platform_page
    @confirmation_step(_describe_restart)
    @require_POST
    @recent_authentication_required
    def instance_restart(request): ...

``describe(request, *args, **kwargs)`` runs under the same decorators as the POST (the
authorization ones go above ``confirmation_step``) and finds the target with the same authorized
lookup as the view, so a target that does not exist or that the person cannot reach answers the
same neutral 404 on the GET as on the POST. It returns a :class:`Confirmation`, or ``None`` when
the action needs no confirmation (the GET then falls through to the view, which refuses it).

Four levels (#1279): a reversible action does not ask (it offers "Desfazer"); one costly to redo
asks in a short dialog; one that cannot be undone has this page, with ``consequences`` in the box
"O que muda, e não se desfaz"; one that destroys someone's data also asks the person to type
``confirm_word`` (``ELIMINAR``…). The word is checked on the server on every POST, never only in
the browser: with ``@confirmation_step(describe, word=True)``, ``describe`` runs again on every
POST and a missing or different word shows the confirmation again with status 400 and the error on
the field. Level 4 always goes with recent authentication.

When the confirmation asks for a reason, the POST runs ``describe`` again and checks the reason
before the view: a missing required reason, or one longer than ``reason_max_length``, shows the
confirmation again with status 400, the error on the field and what was typed. The reason is
never cut short in silence. A view whose service refuses the action shows the confirmation again
the same way: ``confirmation_page(request, confirmation, status=400, error=..., reason=...)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import wraps
from typing import Any

from django.shortcuts import render
from django.utils.translation import gettext

PLATFORM_TEMPLATE = "skeleton/web/platform/confirm.html"
ORGANIZATION_TEMPLATE = "skeleton/web/confirm.html"
REASON_MAX_LENGTH = 500


@dataclass(frozen=True)
class Confirmation:
    """What the confirmation page says and sends back."""

    title: Any
    message: Any
    submit_label: Any
    cancel_url: str
    subject: Any = ""
    eyebrow: Any = ""
    # Hidden fields the POST needs (the revision read now, the item of a list…); a list or tuple
    # value goes back as one input per item (a multiple choice).
    hidden: dict[str, Any] = field(default_factory=dict)
    # A visible reason field, when the action asks for one (voiding an invoice…).
    reason_label: Any = ""
    reason_required: bool = False
    # The longest reason the action keeps; a longer one is refused, never cut (since 0.11.0).
    reason_max_length: int = REASON_MAX_LENGTH
    # The help below the reason (#966). Empty: "Até N caracteres." when the limit is not the
    # default one, so a service with a shorter limit says it before the person types.
    reason_help: Any = ""
    # What changes and cannot be undone, one item per line, in the amber box (#1279).
    consequences: tuple[Any, ...] = ()
    # Another title of that box, when it lists something else than changes (since 0.44.0).
    consequences_title: Any = ""
    # The same box without "e não se desfaz", for an action the person may do again or put back.
    reversible: bool = False
    # Level 4 (#1279): the word the person types to confirm; checked on the server on every POST.
    confirm_word: Any = ""
    # "Conferência" (#1279): what the server checked before offering the action, as (text, ok)
    # pairs. A failed check disables the button; the action itself still refuses on the POST.
    checks: tuple[tuple[Any, bool], ...] = ()
    # A short note in the side column (recent authentication, who asked…), title and lines.
    aside_title: Any = ""
    aside_lines: tuple[Any, ...] = ()
    template: str = ORGANIZATION_TEMPLATE
    context: dict[str, Any] = field(default_factory=dict)


def confirmation_page(
    request,
    confirmation: Confirmation,
    *,
    error: Any = "",
    status: int = 200,
    reason: str = "",
    reason_error: Any = "",
    word_error: Any = "",
):
    context = page_context(confirmation, error=error, reason=reason, reason_error=reason_error, word_error=word_error)
    return render(request, confirmation.template, context, status=status)


def page_context(
    confirmation: Confirmation, *, error: Any = "", reason: str = "", reason_error: Any = "", word_error: Any = ""
) -> dict:
    """What ``confirm.html`` and ``components/confirm-card.html`` read of one confirmation."""
    return {
        "title": confirmation.title,
        "message": confirmation.message,
        "submit_label": confirmation.submit_label,
        "cancel_url": confirmation.cancel_url,
        "subject_label": confirmation.subject,
        "eyebrow": confirmation.eyebrow,
        "hidden": _hidden_pairs(confirmation.hidden),
        "reason_label": confirmation.reason_label,
        "reason_required": confirmation.reason_required,
        "reason_max_length": confirmation.reason_max_length,
        "reason_help": _reason_help(confirmation),
        "reason_value": reason,
        "reason_error": reason_error,
        "consequences": confirmation.consequences,
        "consequences_title": confirmation.consequences_title,
        "reversible": confirmation.reversible,
        "confirm_word": confirmation.confirm_word,
        "checks": confirmation.checks,
        "checks_failed": any(not ok for _, ok in confirmation.checks),
        "aside_title": confirmation.aside_title,
        "aside_lines": confirmation.aside_lines,
        "word_error": word_error,
        "error": error,
        **confirmation.context,
    }


def _reason_help(confirmation: Confirmation) -> Any:
    if confirmation.reason_help or not confirmation.reason_label:
        return confirmation.reason_help
    if confirmation.reason_max_length != REASON_MAX_LENGTH:
        return gettext("Até %(limit)s caracteres.") % {"limit": confirmation.reason_max_length}
    return ""


def _hidden_pairs(hidden: dict[str, Any]) -> list[tuple[str, Any]]:
    pairs = []
    for name, value in sorted(hidden.items()):
        for item in value if isinstance(value, list | tuple) else (value,):
            pairs.append((name, item))
    return pairs


def reason_error(confirmation: Confirmation, reason: str) -> Any:
    """Why the reason typed on the confirmation cannot be accepted, or an empty string."""
    if not confirmation.reason_label:
        return ""
    if confirmation.reason_required and not reason.strip():
        return gettext("Informe o motivo.")
    if len(reason.strip()) > confirmation.reason_max_length:
        return gettext("Use um texto de até %(limit)s caracteres (você digitou %(length)s).") % {
            "limit": confirmation.reason_max_length,
            "length": len(reason.strip()),
        }
    return ""


def word_error(confirmation: Confirmation, typed: str) -> Any:
    """Why the word typed on a level-4 confirmation does not confirm it, or an empty string."""
    if not confirmation.confirm_word:
        return ""
    if typed.strip().casefold() != str(confirmation.confirm_word).strip().casefold():
        return gettext("Digite %(word)s para confirmar.") % {"word": confirmation.confirm_word}
    return ""


def confirmation_step(describe, *, word: bool = False):
    """On GET, show the confirmation of the POST of this same URL; the POST goes through unchanged.

    ``word=True`` marks a level-4 action (#1279): ``describe`` runs again on every POST, so a
    ``confirm_word`` missing from the POST is refused like a wrong one. Without it, the POST is
    described again only when it carries a reason, as before.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method in ("GET", "HEAD"):
                confirmation = describe(request, *args, **kwargs)
                if confirmation is not None:
                    return confirmation_page(request, confirmation)
            elif request.method == "POST" and (word or "reason" in request.POST):
                confirmation = describe(request, *args, **kwargs)
                if confirmation is not None:
                    reason = request.POST.get("reason", "")
                    problem = reason_error(confirmation, reason) if "reason" in request.POST else ""
                    wrong_word = word_error(confirmation, request.POST.get("confirm_word", ""))
                    if problem or wrong_word:
                        return confirmation_page(
                            request,
                            confirmation,
                            status=400,
                            reason=reason,
                            reason_error=problem,
                            word_error=wrong_word,
                        )
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
