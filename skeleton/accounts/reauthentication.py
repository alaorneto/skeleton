"""Recent-authentication rule for sensitive actions.

The core counts the latest login or reauthentication recorded in this session, for the same
user, within ``ACCOUNT_REAUTHENTICATION_TIMEOUT``. allauth 65.21 changed its own check to count
only explicit reauthentication, so sensitive views use these helpers instead of allauth's
``reauthentication_required`` decorator. Raising ``ReauthenticationRequired`` still hands the
request to allauth's reauthentication flow.

Returning from the confirmation (#1116): allauth replays the suspended POST inside the request that
confirms the code, so a long action held the confirmation page until it finished. The core's
reauthentication views never run it there: they keep it as a pending action of single use (token,
path, person, short deadline, only in the session) and send the person back to the page the action
came from. That page shows the action is under way and sends a form carrying only the token, under
CSRF; ``ResumeAfterReauthenticationMiddleware`` puts the kept fields back in place of that body.
"""

import json
import secrets
import time
from functools import wraps
from urllib.parse import urlsplit

from allauth.account import app_settings as account_settings
from allauth.account.authentication import get_authentication_records
from allauth.core.exceptions import ReauthenticationRequired
from django.conf import settings
from django.contrib import messages
from django.http import HttpResponseRedirect, QueryDict
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext

__all__ = [
    "PENDING_SESSION_KEY",
    "RESUME_FIELD",
    "ResumeAfterReauthenticationMiddleware",
    "continue_after_reauthentication",
    "has_recent_authentication",
    "pending_action",
    "reauthentication_resume",
    "reauthentication_url",
    "recent_authentication_required",
    "require_recent_authentication",
    "take_suspended_request",
]

PENDING_SESSION_KEY = "skeleton_reauthentication_pending"
RESUME_FIELD = "_skeleton_resume"
PENDING_MAX_AGE = 300


def has_recent_authentication(request, *, allow_without_reauthentication_flow=False):
    """Whether the session authenticated this user recently.

    ``allow_without_reauthentication_flow`` keeps allauth's fallback for accounts that have no
    way to reauthenticate locally (SSO-only, no MFA). Use it only where a dead-end redirect to
    the reauthentication page would be worse than accepting an older login.
    """
    user = request.user
    if not user.is_authenticated or not user.is_active:
        return False
    if allow_without_reauthentication_flow:
        from allauth.account.internal.flows.reauthentication import get_reauthentication_flows

        if not get_reauthentication_flows(user):
            return True
    records = get_authentication_records(request, user)
    return bool(records) and time.time() - records[-1]["at"] < account_settings.REAUTHENTICATION_TIMEOUT


def reauthentication_url(user):
    """Where this person reauthenticates: MFA when enrolled, else the password (#818)."""
    from allauth.account.adapter import get_adapter
    from django.urls import reverse

    methods = get_adapter().get_reauthentication_methods(user)
    return methods[0]["url"] if methods else reverse("account_reauthenticate")


def require_recent_authentication(request):
    if not has_recent_authentication(request):
        raise ReauthenticationRequired()


def recent_authentication_required(view=None, *, allow_get=False):
    """Require recent authentication; ``allow_get`` lets safe GET requests render the form."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not (allow_get and request.method == "GET"):
                require_recent_authentication(request)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator(view) if view is not None else decorator


# --------------------------------------------------------------------------- return after it (#1116)


def _pending_max_age():
    return min(PENDING_MAX_AGE, account_settings.REAUTHENTICATION_TIMEOUT)


def _same_site_path(request, url):
    """The path (and query) of ``url`` when it points at this host; else ``None``."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        return None
    if not url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return None
    parts = urlsplit(url)
    if not parts.path.startswith("/"):
        return None
    return parts.path + (f"?{parts.query}" if parts.query else "")


def take_suspended_request(request):
    """Remove and return the POST allauth suspended, so allauth's own resume never replays it."""
    from allauth.account.internal.flows.reauthentication import STATE_SESSION_KEY

    state = request.session.get(STATE_SESSION_KEY)
    if isinstance(state, dict) and "request" in state:
        request.session.pop(STATE_SESSION_KEY, None)
        return state["request"]
    return None


def continue_after_reauthentication(request, suspended):
    """Keep the suspended POST as a pending action and go back to where it was asked (#1116).

    ``suspended`` is what ``take_suspended_request`` returned. Answers ``None`` when it is not a
    POST to the ``next`` of this confirmation (allauth's own redirect then applies). A form with a
    file is not kept (the session holds no files): the page asks for it to be sent again.
    """
    from allauth.account.utils import get_next_redirect_url

    try:
        data = json.loads(suspended)
        path, method, body, meta = data["path"], data["method"], data["POST"], data["META"]
    except (TypeError, ValueError, KeyError):
        return None
    if method != "POST" or not isinstance(path, str) or path != get_next_redirect_url(request):
        return None
    meta = meta if isinstance(meta, dict) else {}
    back = _same_site_path(request, meta.get("HTTP_REFERER"))
    if back is not None and urlsplit(back).path in _reauthentication_paths():
        back = None
    if str(meta.get("CONTENT_TYPE", "")).startswith("multipart/"):
        messages.info(request, gettext("Identidade confirmada. Envie o formulário de novo para concluir."))
        return HttpResponseRedirect(back or settings.LOGIN_REDIRECT_URL)
    fields = QueryDict(body if isinstance(body, str) else "", mutable=True)
    fields.pop("csrfmiddlewaretoken", None)
    fields.pop(RESUME_FIELD, None)
    request.session[PENDING_SESSION_KEY] = {
        "token": secrets.token_urlsafe(32),
        "path": path,
        "post": fields.urlencode(),
        "user": str(request.user.pk),
        "at": time.time(),
        "back": back or reverse("account_reauthenticate_continue"),
    }
    return HttpResponseRedirect(request.session[PENDING_SESSION_KEY]["back"])


def _reauthentication_paths():
    return {reverse("account_reauthenticate"), reverse("mfa_reauthenticate"), reverse("account_login")}


def pending_action(request):
    """The pending action of this session for this person, still within its deadline; else ``None``.

    An expired or malformed one is dropped.
    """
    session = getattr(request, "session", None)
    user = getattr(request, "user", None)
    if session is None or user is None or not user.is_authenticated:
        return None
    pending = session.get(PENDING_SESSION_KEY)
    if pending is None:
        return None
    try:
        valid = (
            isinstance(pending["token"], str)
            and isinstance(pending["path"], str)
            and isinstance(pending["post"], str)
            and isinstance(pending["back"], str)
            and pending["user"] == str(user.pk)
            and 0 <= time.time() - float(pending["at"]) <= _pending_max_age()
        )
    except (TypeError, KeyError, ValueError):
        valid = False
    if not valid:
        session.pop(PENDING_SESSION_KEY, None)
        return None
    return pending


def reauthentication_resume(request):
    """Context processor: the action to send again on the page it came from (``messages.html``)."""
    pending = pending_action(request)
    if pending is None or pending["back"] != request.get_full_path():
        return {}
    return {"reauthentication_resume": {"action": pending["path"], "token": pending["token"]}}


class ResumeAfterReauthenticationMiddleware:
    """Put the kept fields of a pending action in place of the body that carries its token (#1116).

    Runs after ``CsrfViewMiddleware`` (the resume form is checked like any other) and acts only on a
    form-encoded POST carrying ``RESUME_FIELD``. The pending action is used once: a token that is
    missing, different, of another person or path, expired, or aimed at a view without CSRF runs
    nothing and asks for the action again.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != "POST" or request.content_type != "application/x-www-form-urlencoded":
            return None
        if RESUME_FIELD not in request.POST:
            return None
        token = request.POST.get(RESUME_FIELD, "")
        pending = pending_action(request)
        if getattr(request, "session", None) is not None:
            request.session.pop(PENDING_SESSION_KEY, None)
        if (
            pending is None
            or getattr(view_func, "csrf_exempt", False)
            or pending["path"] != request.path
            or not secrets.compare_digest(token.encode(), pending["token"].encode())
        ):
            messages.warning(request, gettext("A confirmação de identidade expirou. Repita a ação."))
            return HttpResponseRedirect(pending["back"] if pending else settings.LOGIN_REDIRECT_URL)
        request.POST = QueryDict(pending["post"])
        return None
