"""Single-use public links of apps (#1204), on the model of the external invitation (#532).

``issue`` stores only the SHA-256 of a random token and returns the text once. ``/l/<org>/<token>/``
validates it in ``system_context(reason="public_link:validated")`` of the organization named in
the path: a link that is unknown, expired, used up, revoked, of another organization or of an app
that is disabled gets the same neutral refusal. A GET shows the page without consuming a use, so
a mail scanner that opens the link never spends it; a POST locks the row (``select_for_update``),
checks it again, calls the handler and counts the use in the same transaction when the answer is
not an error (a form the handler refuses with 4xx spends nothing): two concurrent POSTs of a
single-use link never both succeed; a handler that raises rolls everything back. Both are rate limited per address and per link.
The handler gets a ``PublicLinkVisit`` (organization, scope, record, method, form data), never the
request, the session or a member.

A link of a permanent scope (#1404) has no validity and answers only GET (and HEAD): a POST gets the
neutral refusal without calling the handler, unless the scope declares ``accepts_post`` (#1453, a
kiosk): then the POST reaches the handler without spending a use, and each refused answer (4xx)
counts one failure of the link; with ``failure_limit`` failures in the hour, the link answers 429
without calling the handler until the window passes. A GET hands the handler the query parameters the scope
declares (``runtime.public_links[].query``), the first value of each, cut at ``QUERY_VALUE_LENGTH``.
A handler that answers ``PublicLinkDocument`` gets the document of the core attached to the link
(``attach``), checked against its seal; without one, the neutral refusal.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from skeleton.system.packaging.limits import INTEGRATION_NAME

REASON = "public_link:validated"
MAX_USES = 100
MAX_DAYS = 90
ATTEMPTS_PER_MINUTE = 30
FAILURE_WINDOW_S = 3600
QUERY_VALUE_LENGTH = 256
SAFE_METHODS = ("GET", "HEAD")


class InvalidPublicLink(Exception):  # noqa: N818 - one neutral refusal for every case
    pass


class TooManyAttempts(Exception):  # noqa: N818
    pass


@dataclass(frozen=True)
class PublicLinkRegistration:
    app_label: str
    scope: str
    handler: Callable[..., Any]


_handlers: dict[tuple[str, str], PublicLinkRegistration] = {}


def split_scope(qualified: Any) -> tuple[str, str]:
    if not isinstance(qualified, str) or qualified.count(".") != 1:
        raise ValueError("Public link scopes are registered as '<app_label>.<scope>'.")
    app_label, scope = qualified.split(".")
    if not app_label or not INTEGRATION_NAME.fullmatch(scope):
        raise ValueError("Public link scopes are registered as '<app_label>.<scope>'.")
    return app_label, scope


def register(qualified: str, handler: Callable[..., Any]) -> None:
    app_label, scope = split_scope(qualified)
    if not callable(handler):
        raise TypeError("A public link handler is callable.")
    existing = _handlers.get((app_label, scope))
    if existing is not None and existing.handler is not handler:
        raise ValueError(f"Public link scope {qualified} is already registered.")
    _handlers[(app_label, scope)] = PublicLinkRegistration(app_label, scope, handler)


def unregister(qualified: str) -> None:
    _handlers.pop(split_scope(qualified), None)


def get_registration(app_label: str, scope: str) -> PublicLinkRegistration | None:
    return _handlers.get((app_label, scope))


def all_registrations() -> tuple[PublicLinkRegistration, ...]:
    return tuple(_handlers.values())


def digest(token: Any) -> str:
    if not isinstance(token, str) or not 32 <= len(token) <= 128:
        raise InvalidPublicLink()
    return hashlib.sha256(token.encode()).hexdigest()


def issue(
    *,
    app_label: str,
    scope: str,
    table_key: str,
    record_id: UUID,
    expires_at: datetime | None,
    max_uses: int,
    permanent: bool = False,
):
    """Store a new link in the current organization; ``(record, token text)``."""
    from skeleton.tenancy.context import current_context

    from .models import PublicLink

    token = secrets.token_urlsafe(32)
    link = PublicLink(
        organization_id=current_context().organization_id,
        app_label=app_label,
        scope=scope,
        table_key=table_key,
        record_id=record_id,
        token_digest=digest(token),
        expires_at=expires_at,
        max_uses=max_uses,
        permanent=permanent,
    )
    link.save()
    return link, token


class AlreadyAttached(Exception):  # noqa: N818
    pass


def attach(*, app_label: str, link_id: UUID, document_id: UUID) -> bool:
    """Attach ``document_id`` to the link, once; False when it already holds that one (#1404)."""
    from .models import PublicLink

    link = PublicLink.objects.select_for_update().filter(pk=link_id, app_label=app_label).first()
    if link is None or link.revoked_at is not None:
        raise InvalidPublicLink()
    if link.document_id is not None:
        if link.document_id == document_id:
            return False
        raise AlreadyAttached()
    link.document_id = document_id
    link.save()
    return True


def revoke(*, app_label: str, link_id: UUID) -> bool:
    from .models import PublicLink

    link = PublicLink.objects.select_for_update().filter(pk=link_id, app_label=app_label).first()
    if link is None or link.revoked_at is not None:
        return False
    link.revoked_at = timezone.now()
    link.save()
    return True


def throttle(organization_id: Any, token: Any, ip: str | None) -> None:
    from skeleton.common.ratelimit import hit

    keys = [f"public_link:org:{organization_id}:{hashlib.sha256(str(token).encode()).hexdigest()[:16]}"]
    if ip:
        keys.append(f"public_link:ip:{ip}")
    for key in keys:
        if not hit(key, limit=ATTEMPTS_PER_MINUTE, window_s=60).allowed:
            raise TooManyAttempts()


def _failure_key(link: Any) -> str:
    return f"public_link:failures:{link.pk}"


def posting_limit(link: Any) -> int | None:
    """The refused answers an hour a permanent link of a scope with ``accepts_post`` takes; ``None`` otherwise."""
    from skeleton.system.app_registry import get_app

    if not link.permanent:
        return None
    try:
        return dict(get_app(link.app_label).posting_public_links).get(link.scope)
    except KeyError:
        return None


def _usable(link: Any, now: datetime) -> PublicLinkRegistration:
    from skeleton.system.app_registry import get_app
    from skeleton.system.applications import require_application_enabled

    if link is None or link.revoked_at is not None:
        raise InvalidPublicLink()
    if not link.permanent and (link.expires_at is None or link.expires_at <= now or link.uses >= link.max_uses):
        raise InvalidPublicLink()
    registration = get_registration(link.app_label, link.scope)
    try:
        declared = link.scope in get_app(link.app_label).public_links
    except KeyError:
        declared = False
    if registration is None or not declared:
        raise InvalidPublicLink()
    try:
        require_application_enabled(link.app_label)
    except PermissionDenied:  # A disabled or unavailable app answers like an unknown link.
        raise InvalidPublicLink() from None
    return registration


def declared_query(link: Any, query: dict[str, str]) -> dict[str, str]:
    """The parameters of ``query`` the link's scope declares, each cut at ``QUERY_VALUE_LENGTH``."""
    from skeleton.system.app_registry import get_app

    try:
        names = dict(get_app(link.app_label).public_link_query).get(link.scope, ())
    except KeyError:
        names = ()
    return {name: str(query[name])[:QUERY_VALUE_LENGTH] for name in names if name in query}


def document_response(link: Any) -> Any:
    """The PDF attached to the link, exactly as sealed; ``InvalidPublicLink`` otherwise (#1404)."""
    from django.http import HttpResponse

    from skeleton.documents.models import Document
    from skeleton.documents.services import DocumentChanged, sealed_content

    document = (
        Document.objects.filter(pk=link.document_id, organization_id=link.organization_id).first()
        if link.document_id
        else None
    )
    if document is None or document.state != Document.State.AVAILABLE or not document.storage_key:
        raise InvalidPublicLink()
    try:
        content = sealed_content(document)
    except DocumentChanged:
        raise InvalidPublicLink() from None
    response = HttpResponse(content, content_type="application/pdf")
    # A neutral name: the title of the document may carry personal data.
    response["Content-Disposition"] = 'inline; filename="documento.pdf"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def visit(
    *, organization_id: Any, token: Any, method: str, form: dict[str, str], query: dict[str, str] | None = None
) -> Any:
    """Validate and, for a POST, consume one use; the handler's answer. Inside ``system_context``."""
    from skeleton.tenancy.models import Organization

    from .models import PublicLink

    token_digest = digest(token)
    now = timezone.now()
    if not Organization.objects.filter(pk=organization_id, is_active=True).exists():
        raise InvalidPublicLink()
    links = PublicLink.objects.filter(token_digest=token_digest)
    if method == "POST":
        links = links.select_for_update()
    link = links.first()
    registration = _usable(link, now)
    posted = method == "POST"
    failures_left = 0
    limit = posting_limit(link)
    if posted and link.permanent:
        if limit is None:
            # A permanent link has no uses to spend: it only shows (#1404).
            raise InvalidPublicLink()
        from skeleton.common.ratelimit import peek

        failures_left = limit - peek(_failure_key(link), window_s=FAILURE_WINDOW_S)
        if failures_left <= 0:
            # A kiosk tried too many times (#1453): the same 429 as the address limit, without the handler.
            raise TooManyAttempts()
    from skeleton.service_api.public_links import PublicLinkDocument, PublicLinkVisit
    from skeleton.tenancy.site import shareable_url

    answer = registration.handler(
        PublicLinkVisit(
            organization_id=link.organization_id,
            link_id=link.pk,
            scope=link.scope,
            table_key=link.table_key,
            record_id=link.record_id,
            method=method,
            form=form,
            uses_left=link.max_uses - link.uses - (1 if posted else 0),
            expires_at=link.expires_at,
            query=declared_query(link, query or {}) if method in SAFE_METHODS else {},
            permanent=link.permanent,
            has_document=link.document_id is not None,
            url=shareable_url(None, link.organization_id, f"/l/{link.organization_id}/{token}/") or "",
            failures_left=failures_left,
        )
    )
    if isinstance(answer, PublicLinkDocument):
        answer = document_response(link)
    status = getattr(answer, "status_code", None) or getattr(answer, "status", 200)
    if posted and link.permanent:
        if 400 <= int(status) < 500:
            from skeleton.common.ratelimit import hit

            hit(_failure_key(link), limit=limit or 1, window_s=FAILURE_WINDOW_S)
        return answer
    if posted and int(status) < 400:
        # Counted under the row lock taken above; a refused form (4xx) spends nothing.
        link.uses += 1
        link.last_used_at = now
        link.save()
    return answer
