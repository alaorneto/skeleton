"""Language and time zone of each response and message (#170).

Precedence: the person's profile, then the defaults of the current organization
(``OrganizationSettings``, read through the provider ``skeleton.tenancy`` registers in
``ready()``, #976), then the instance (``SKELETON_DEFAULT_LANGUAGE`` and
``SKELETON_DEFAULT_TIMEZONE``). Before login only the browser's ``Accept-Language`` chooses,
among ``LANGUAGES``. A blank profile or organization value means "use the next level". The
organization always comes from the context the tenant middleware opened, never from a header
or parameter.

``LocaleMiddleware`` sits after ``TenantContextMiddleware`` so it reads the organization under
its RLS, and it renders lazy responses inside the overrides so templates see the same values.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.utils import timezone, translation
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext_lazy


@dataclass(frozen=True, slots=True)
class Preferences:
    language: str
    timezone: str


def supported_language(code: Any) -> str | None:
    return code if isinstance(code, str) and code in dict(settings.LANGUAGES) else None


def valid_timezone(name: Any) -> str | None:
    if not isinstance(name, str) or not name:
        return None
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None
    return name


def instance_preferences() -> Preferences:
    language = supported_language(getattr(settings, "SKELETON_DEFAULT_LANGUAGE", "")) or settings.LANGUAGE_CODE
    zone = valid_timezone(getattr(settings, "SKELETON_DEFAULT_TIMEZONE", "")) or "UTC"
    return Preferences(language, zone)


# The raw (language, time zone) defaults of the context organization, ``None`` while never written.
OrganizationDefaults = Callable[[], "tuple[Any, Any] | None"]

_organization_defaults: OrganizationDefaults | None = None


def register_organization_defaults(provider: OrganizationDefaults) -> None:
    """Register the single provider (``skeleton.tenancy`` in ``ready()``, #976); a different second one is refused.

    Without a provider no organization default applies: the instance language and time zone do.
    """
    global _organization_defaults
    if _organization_defaults is not None and _organization_defaults is not provider:
        raise ValueError("An organization defaults provider is already registered.")
    _organization_defaults = provider


def organization_preferences() -> tuple[str | None, str | None]:
    """Defaults of the context organization (RLS applies); ``(None, None)`` outside one."""
    from skeleton.common.context import current_context

    if _organization_defaults is None or current_context().organization_id is None:
        return None, None
    defaults = _organization_defaults()
    if defaults is None:
        return None, None
    language, zone = defaults
    return supported_language(language), valid_timezone(zone)


def preferences_for(user: Any) -> Preferences:
    """Effective language and time zone of ``user`` in the current context."""
    profile = None if user is None or getattr(user, "is_anonymous", False) else getattr(user, "profile", None)
    language = supported_language(getattr(profile, "language", None))
    zone = valid_timezone(getattr(profile, "timezone", None))
    if language is None or zone is None:
        org_language, org_zone = organization_preferences()
        language = language or org_language
        zone = zone or org_zone
    fallback = instance_preferences()
    return Preferences(language or fallback.language, zone or fallback.timezone)


_BRASILIA = gettext_lazy("Horário de Brasília")
_AMAZONAS = gettext_lazy("Horário do Amazonas")
_ACRE = gettext_lazy("Horário do Acre")
_UTC = gettext_lazy("UTC")

# Readable names of the zones of the default language (#1079). Any other zone shows its IANA
# name, which stays unambiguous; the names are interface text only, never stored or compared.
TIMEZONE_LABELS: dict[str, Any] = {
    "UTC": _UTC,
    "Etc/UTC": _UTC,
    "America/Sao_Paulo": _BRASILIA,
    "America/Bahia": _BRASILIA,
    "America/Fortaleza": _BRASILIA,
    "America/Recife": _BRASILIA,
    "America/Belem": _BRASILIA,
    "America/Maceio": _BRASILIA,
    "America/Araguaina": _BRASILIA,
    "America/Santarem": _BRASILIA,
    "America/Manaus": _AMAZONAS,
    "America/Cuiaba": _AMAZONAS,
    "America/Campo_Grande": _AMAZONAS,
    "America/Porto_Velho": _AMAZONAS,
    "America/Boa_Vista": _AMAZONAS,
    "America/Rio_Branco": _ACRE,
    "America/Eirunepe": _ACRE,
    "America/Noronha": gettext_lazy("Horário de Fernando de Noronha"),
    "Europe/Lisbon": gettext_lazy("Horário de Portugal continental"),
    "Atlantic/Madeira": gettext_lazy("Horário da Madeira"),
    "Atlantic/Azores": gettext_lazy("Horário dos Açores"),
}


def timezone_label(name: str) -> str:
    """Readable name of an IANA zone for interface text: ``America/Sao_Paulo`` is "Horário de Brasília".

    A zone without a curated name shows its IANA name with spaces (``America/New York``).
    """
    label = TIMEZONE_LABELS.get(name)
    return str(label) if label is not None else name.replace("_", " ")


def browser_language(request: Any) -> str | None:
    """The first ``Accept-Language`` entry among ``LANGUAGES``, or None (no cookie, no default)."""
    from django.utils.translation.trans_real import parse_accept_lang_header

    for code, _quality in parse_accept_lang_header(request.META.get("HTTP_ACCEPT_LANGUAGE", "")):
        if code == "*":
            continue
        try:
            return supported_language(translation.get_supported_language_variant(code))
        except LookupError:
            continue
    return None


def preferences_for_request(request: Any) -> Preferences:
    user = getattr(request, "user", None)
    if getattr(user, "is_authenticated", False):
        return preferences_for(user)
    fallback = instance_preferences()
    return Preferences(browser_language(request) or fallback.language, fallback.timezone)


class LocaleMiddleware:
    """Activate the effective language and time zone for the view and its lazy render."""

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response

    def __call__(self, request: Any) -> Any:
        preferences = preferences_for_request(request)
        request.LANGUAGE_CODE = preferences.language
        with translation.override(preferences.language), timezone.override(preferences.timezone):
            response = self.get_response(request)
            if hasattr(response, "render") and not response.is_rendered:
                response.render()
        response.headers.setdefault("Content-Language", preferences.language)
        if not getattr(getattr(request, "user", None), "is_authenticated", False):
            patch_vary_headers(response, ("Accept-Language",))
        return response
