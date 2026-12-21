"""Test helpers for apps that ship instance themes (#645) or landing pages (#1471): only for test suites.

``assert_app_themes_valid(app_label)`` fails, listing every problem, when a theme the app declares
in ``runtime.instance_themes`` would be refused by the core: the package format, the AA contrast,
the core range or the ``<app_id>.theme.<slug>`` id rule. It runs the same checks as E047.
``assert_app_landing_pages_valid(app_label)`` does the same for ``runtime.landing_pages`` (E078).
``render_app_landing_page(app_label, slug, ...)`` draws one of them as the site does, with the packages
the test gives (``landing_offer``), so an app proves its buttons and prices without a database.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "assert_app_landing_pages_valid",
    "assert_app_themes_valid",
    "landing_offer",
    "render_app_landing_page",
]


def _manifest(app_label: str) -> Any:
    from skeleton.system.app_registry import all_apps

    manifest = next((item for item in all_apps() if item.app_label == app_label), None)
    if manifest is None:
        raise AssertionError(f"The app {app_label} is not registered.")
    return manifest


def assert_app_landing_pages_valid(app_label: str) -> None:
    """Raise ``AssertionError`` with every problem of the landing pages of ``app_label``."""
    from skeleton.appearance.landings import declared_landing_problems

    manifest = _manifest(app_label)
    if not manifest.landing_pages:
        raise AssertionError(f"The app {app_label} declares no landing page (runtime.landing_pages).")
    problems = declared_landing_problems(manifest)
    if problems:
        details = "; ".join(f"{slug}: {message}" for slug, message in problems)
        raise AssertionError(f"Invalid landing pages of {app_label}: {details}")


def landing_offer(
    code: str,
    label: str,
    *,
    addon: bool = False,
    amount: int | None = None,
    currency: str = "BRL",
    members: int | None = None,
    storage_bytes: int | None = None,
    description: str = "",
    apps: Iterable[str] = (),
    is_default: bool = False,
) -> Any:
    """A package as the signup offers it; ``amount`` in the minor unit, ``None`` without a price."""
    from skeleton.tenancy.signup_offers import Offer

    return Offer(
        code=code,
        kind="addon" if addon else "base",
        label=label,
        description=description,
        amount=amount,
        currency=currency,
        apps=tuple(apps),
        members=members,
        storage_bytes=storage_bytes,
        is_default=is_default,
    )


def render_app_landing_page(
    app_label: str,
    slug: str,
    *,
    values: Mapping[str, Any] | None = None,
    offers: Iterable[Any] = (),
    signup: bool = True,
    product_name: str = "Skeleton",
    organization_name: str = "",
) -> str:
    """The HTML of a landing page of ``app_label``, drawn by the same code as the public address.

    ``offers`` are the packages of the signup (``landing_offer``) and ``signup=False`` is a closed one.
    ``values`` are the fields the administrator filled in: as in the site, one that does not fit its
    field gives way to the default. ``organization_name`` draws the page of an organization, which
    never offers the signup.
    """
    from skeleton.appearance.landings import get_landing
    from skeleton.tenancy.signup_offers import Offers
    from skeleton.web.landing import landing_html

    scope = "organization" if organization_name else "platform"
    landing = get_landing(f"app:{app_label}:{slug}", scope)
    if landing is None:
        raise AssertionError(f"The app {app_label} has no valid landing page {slug} for the {scope}.")
    found = None
    if signup and scope == "platform":
        listed = tuple(offers)
        found = Offers(
            True,
            tuple(item for item in listed if item.kind == "base"),
            tuple(item for item in listed if item.kind == "addon"),
        )
    brand = {
        "product_name": product_name,
        "organization_name": organization_name,
        "site_name": organization_name or product_name,
        "logo_url": "",
        "logo_dark_url": "",
    }
    return landing_html(landing, values or {}, found=found, site_url="https://example.test", brand=brand)


def assert_app_themes_valid(app_label: str) -> None:
    """Raise ``AssertionError`` with every problem of the themes of ``app_label``."""
    from skeleton.appearance.app_themes import declared_theme_problems

    manifest = _manifest(app_label)
    if not manifest.instance_themes:
        raise AssertionError(f"The app {app_label} declares no instance theme (runtime.instance_themes).")
    problems = declared_theme_problems(manifest)
    if problems:
        details = "; ".join(f"{slug}: {message}" for slug, message in problems)
        raise AssertionError(f"Invalid instance themes of {app_label}: {details}")
