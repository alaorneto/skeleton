"""Self signup of an external person to the organization's portal (#1423).

An app may open, per organization, an entrance to the portal for people it already knows: the
person creates the account, confirms the email and types the data the app declared (a birth date
and a document number, for example). The core hands them to the app's recognizer
(``register_external_signup``) in ``system_context(reason="external:signup")``, in the same
transaction as the admission, and admits the account only when the recognizer answers the
``subject_ref`` of one of its records; the app's admission handler then links the access, as in
an accepted invitation.

The signup is off unless the organization turned it on for that app (``ExternalSignupPolicy``)
and the portal is on: otherwise the page does not exist (404). Not recognized, already admitted
(an access of the account, live or revoked, in the organization), a record already linked to a
live access and a plan limit answer the same neutral refusal; the limits per person, IP and
organization a "too many attempts" one. Nothing the person typed is stored, logged or audited:
the audit keeps the access and the ``ExternalSignup`` row (who, which app, which record).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.utils.translation import gettext

from skeleton.tenancy.external import TooManyAttempts

# Attempts in an hour: few per person and per IP, and a ceiling per organization (#1423).
SIGNUP_ATTEMPTS_PER_PERSON = 5
SIGNUP_ATTEMPTS_PER_IP = 20
SIGNUP_ATTEMPTS_PER_ORGANIZATION = 200
REASON = "external:signup"

__all__ = [
    "ExternalSignupSpec",
    "NotRecognized",
    "TooManyAttempts",
    "configure_signup",
    "open_signup",
    "register_external_signup",
    "sign_up",
    "signup_policies",
    "signup_policy",
]


class NotRecognized(ValidationError):
    """The one neutral refusal of a signup: never says whether a record or an access exists."""

    def __init__(self) -> None:
        super().__init__(gettext("Não foi possível concluir a inscrição."), code="signup_refused")


@dataclass(frozen=True)
class ExternalSignupSpec:
    """What an app declared for its signup: the form the person fills and the recognizer of its records."""

    app_label: str
    form: type[forms.Form]
    recognizer: Callable[..., UUID | None]


_signups: dict[str, ExternalSignupSpec] = {}


def register_external_signup(app_label: str, *, form: type[forms.Form], recognizer: Callable[..., UUID | None]) -> None:
    """Declare the signup of ``app_label``: ``recognizer(user_id=..., email=..., data=...)`` answers a ``subject_ref`` or ``None``."""
    if not isinstance(app_label, str) or not app_label:
        raise ValueError("register_external_signup requires the app label.")
    if not (isinstance(form, type) and issubclass(form, forms.Form)) or not callable(recognizer):
        raise ValueError("register_external_signup requires a Form class and a callable recognizer.")
    spec = ExternalSignupSpec(app_label, form, recognizer)
    existing = _signups.get(app_label)
    if existing is not None and existing != spec:
        raise ValueError(f"{app_label} already registered an external signup.")
    _signups[app_label] = spec


def registered_apps() -> tuple[str, ...]:
    return tuple(sorted(_signups))


def _open(organization_id: Any, app_label: str) -> ExternalSignupSpec | None:
    """The app's signup when it is open in the organization of the current system context; else ``None``."""
    from skeleton.common.exceptions import ApplicationUnavailable
    from skeleton.system.applications import require_application_enabled
    from skeleton.tenancy import external
    from skeleton.tenancy.models import ExternalSignupPolicy, Organization

    spec = _signups.get(app_label) if isinstance(app_label, str) else None
    if spec is None or not Organization.objects.filter(pk=organization_id, is_active=True).exists():
        return None
    if not external.policy().enabled:
        return None
    if not ExternalSignupPolicy.objects.filter(app_label=app_label, enabled=True).exists():
        return None
    try:
        require_application_enabled(app_label)
    except (ApplicationUnavailable, PermissionDenied):
        return None
    return spec


def open_signup(organization_id: Any, app_label: str) -> ExternalSignupSpec:
    """The app's open signup in that organization; ``Http404`` when it is off, unknown or the app is off."""
    from skeleton.tenancy.context import system_context

    with system_context(reason=REASON, organization_id=organization_id):
        spec = _open(organization_id, app_label)
    if spec is None:
        raise Http404()
    return spec


def verified_email(user: Any) -> str | None:
    """The account's email when it is verified; the signup asks for it before the form."""
    from allauth.account.models import EmailAddress

    from skeleton.accounts.emails import normalize_email

    if not getattr(user, "is_authenticated", False) or not user.is_active or getattr(user, "deleted_at", None):
        return None
    email = normalize_email(user.email or "")
    if not email or not EmailAddress.objects.filter(user=user, email__iexact=email, verified=True).exists():
        return None
    return email


def _throttle(user: Any, organization_id: Any, ip: str | None) -> None:
    from skeleton.common.ratelimit import hit

    keys = [
        (f"external:signup:user:{user.pk}", SIGNUP_ATTEMPTS_PER_PERSON),
        (f"external:signup:org:{organization_id}", SIGNUP_ATTEMPTS_PER_ORGANIZATION),
    ]
    if ip:
        keys.append((f"external:signup:ip:{ip}", SIGNUP_ATTEMPTS_PER_IP))
    for key, limit in keys:
        if not hit(key, limit=limit, window_s=3600).allowed:
            raise TooManyAttempts()


def _subject_taken(app_label: str, subject: UUID) -> bool:
    """Whether the app's record is already linked to a live access, by a signup or an accepted invitation."""
    from skeleton.tenancy.models import ExternalInvitation, ExternalSignup

    return (
        ExternalSignup.objects.filter(app_label=app_label, subject_ref=subject, access__is_active=True).exists()
        or ExternalInvitation.objects.filter(
            app_label=app_label, subject_ref=subject, accepted_at__isnull=False, access__is_active=True
        ).exists()
    )


def _refused(reason: str) -> NotRecognized:
    from skeleton.common.logging import security_event

    security_event("external.signup", outcome="refused", reason_code=reason)
    return NotRecognized()


def sign_up(*, user: Any, organization_id: Any, app_label: str, data: Mapping[str, Any], ip: str | None = None) -> Any:
    """Admit the account if the app recognizes it by ``data`` (the cleaned form); else ``NotRecognized``.

    ``Http404`` when the signup is not open; ``TooManyAttempts`` past the limits. ``data`` goes
    only to the recognizer, never to the database, the log or the audit.
    """
    from skeleton.common.entitlements import check_limit
    from skeleton.common.logging import security_event
    from skeleton.tenancy import external
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import ExternalAccess, ExternalSignup, Organization

    open_signup(organization_id, app_label)
    email = verified_email(user)
    if email is None:
        raise _refused("unverified")
    try:
        _throttle(user, organization_id, ip)
    except TooManyAttempts:
        security_event("external.signup", outcome="throttled", reason_code="rate_limited")
        raise
    refusal: str | None = None
    subject: UUID | None = None
    with system_context(reason=REASON, organization_id=organization_id):
        with transaction.atomic():
            organization = Organization.objects.select_for_update(no_key=True).filter(pk=organization_id).first()
            spec = _open(organization_id, app_label) if organization is not None else None
            if spec is None:
                raise Http404()
            if ExternalAccess.objects.filter(user=user).exists():
                refusal = "already_admitted"  # A revoked access stays revoked: only an invitation brings it back.
            else:
                answer = spec.recognizer(user_id=user.pk, email=email, data=dict(data))
                if not isinstance(answer, UUID):
                    refusal = "not_recognized"
                elif _subject_taken(app_label, answer):
                    refusal = "subject_taken"
                else:
                    subject = answer
            if refusal is None:
                try:
                    check_limit(organization.pk, "external_people", 1)
                except ValidationError:
                    refusal = "limit"
            if refusal is None and subject is not None:
                access = ExternalAccess(organization=organization, user=user, app_label=app_label)
                access.save()
                ExternalSignup(
                    organization=organization,
                    app_label=app_label,
                    subject_ref=subject,
                    access=access,
                    accepted_by=user.pk,
                ).save()
                handler = external._handlers.get(app_label)
                if handler is not None:
                    handler(access.pk, user.pk, subject)
    if refusal is not None or subject is None:
        raise _refused(refusal or "not_recognized")
    security_event("external.signup", target_sysid=str(access.pk), outcome="success")
    return access


def signup_policy(app_label: str) -> Any:
    """The current organization's signup policy of an app (a default, off and unsaved, without a row)."""
    from skeleton.common.exceptions import MissingTenantContext
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import ExternalSignupPolicy

    found = ExternalSignupPolicy.objects.filter(app_label=app_label).first()
    if found is not None:
        return found
    organization_id = current_context().organization_id
    if organization_id is None:
        raise MissingTenantContext("The signup policy belongs to an organization.")
    return ExternalSignupPolicy(organization_id=organization_id, app_label=app_label)


def _enabled_in_organization(app_label: str) -> bool:
    from skeleton.common.exceptions import ApplicationUnavailable
    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except (ApplicationUnavailable, PermissionDenied):
        return False
    return True


def signup_policies() -> list[Any]:
    """The signup policy of every app that declared a signup and is enabled in the current organization."""
    return [signup_policy(label) for label in registered_apps() if _enabled_in_organization(label)]


def configure_signup(*, user: Any, app_label: str, enabled: bool, expected_revision: int) -> Any:
    """Open or close an app's signup in the organization, with CAS from the virtual revision 0."""
    from skeleton.access.capabilities import EXTERNAL_MANAGE, require_capability
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy.models import ExternalSignupPolicy

    require_capability(user, EXTERNAL_MANAGE)
    if type(enabled) is not bool or type(expected_revision) is not int:
        raise ValidationError({"enabled": gettext("Informe se a inscrição fica ligada.")})
    if app_label not in _signups or not _enabled_in_organization(app_label):
        raise ValidationError({"app_label": gettext("Este aplicativo não oferece inscrição no portal.")})
    with transaction.atomic():
        current = ExternalSignupPolicy.objects.select_for_update().filter(app_label=app_label).first()
        revision = current.revision if current else 0
        if expected_revision != revision:
            raise ConcurrentUpdate("The signup policy changed.")
        current = current or signup_policy(app_label)
        current.enabled = enabled
        current.save()
        return current
