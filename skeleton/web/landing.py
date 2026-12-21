"""Drawing a landing page and serving its files (#1471): real HTML and JavaScript, never the session's.

A landing page runs JavaScript written by whoever made the package, on an address where people sign
in. What makes that safe is the policy of this response, not the package: ``sandbox`` without
``allow-same-origin`` gives the document an opaque origin, so its script reads no cookie, no
``localStorage`` and no page of the system; ``connect-src 'none'`` and ``form-action 'none'`` leave
it nothing to call nor to post. Links still navigate as in any page, and the person's session goes
with that navigation, which is how "sign in" and "contract" work.

The document has no origin of its own, so ``'self'`` alone would depend on how each browser reads
it: the policy also names the address of the request. Fonts and modules are fetched with CORS,
hence ``Access-Control-Allow-Origin: *`` on the files, which are public by definition.

``/brand/landing/<tag>/<path>`` serves only files listed in a page that exists now, by the digest of
its content: another version is another address, so the browser keeps them for good.
"""

from __future__ import annotations

from typing import Any

from django.http import Http404, HttpResponse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext, ngettext
from django.views.decorators.http import require_safe

from skeleton.appearance.landings import Landing, effective_values, landing_asset, open_landing_asset
from skeleton.common.landing_template import render

__all__ = ["landing_file", "landing_policy", "landing_response"]

SANDBOX = "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
SYMBOLS = {"BRL": "R$", "USD": "US$", "EUR": "€", "GBP": "£"}


def landing_policy(request: Any) -> str:
    here = f"{request.scheme}://{request.get_host()}"  # Validated by ALLOWED_HOSTS.
    own = f"'self' {here}"
    return "; ".join(
        (
            "default-src 'none'",
            f"script-src {own}",
            f"style-src {own} 'unsafe-inline'",
            f"img-src {own} data:",
            f"font-src {own}",
            "connect-src 'none'",
            "form-action 'none'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
            SANDBOX,
        )
    )


def _price(amount: int, currency: str) -> tuple[str, str]:
    """``("R$", "199,00")``: the symbol (or the code) and the amount in the person's format."""
    from .templatetags.billing import money

    text = str(money(amount, currency)).removesuffix(f" {currency}")
    return SYMBOLS.get(currency, currency), text


def package_context(offer: Any, *, start_url: str) -> dict[str, Any]:
    """The names a page uses for one package of the signup."""
    from .signup_views import _mb

    symbol, amount = _price(offer.amount, offer.currency) if offer.amount else ("", "")
    base = offer.kind == "base"
    members = ""
    if offer.members is not None:
        members = ngettext("%(count)s usuário", "%(count)s usuários", offer.members) % {"count": offer.members}
        members = members if base else f"+{members}"
    storage = "" if offer.storage_bytes is None else ("" if base else "+") + _mb(offer.storage_bytes)
    return {
        "code": offer.code,
        "name": offer.label,
        "description": offer.description,
        "price": f"{symbol} {amount}" if amount else "",
        "price_symbol": symbol,
        "price_amount": amount,
        "free": offer.amount == 0,
        "members": members,
        "storage": storage,
        "is_default": offer.is_default,
        "signup_url": f"{start_url}?{'bundle' if base else 'addons'}={offer.code}",
        "apps": [{"app_name": name} for name in offer.apps],
    }


def _offers(scope: str) -> Any:
    """What the signup offers now; ``None`` on an organization's page or while it is off."""
    from skeleton.tenancy.signup_offers import offers

    return offers() if scope == "platform" else None


def _offers_context(found: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(core names, packages by code)`` of the ``Offers`` found, or of a closed signup (``None``)."""
    from django.urls import reverse

    if found is None:
        return {"signup": False, "signup_url": "", "packages": [], "addons": []}, {}
    start = reverse("web:organization-signup-start")
    bases = [package_context(item, start_url=start) for item in found.bases]
    addons = [package_context(item, start_url=start) for item in found.addons]
    names = {"signup": True, "signup_url": start, "packages": bases, "addons": addons}
    return names, {item["code"]: item for item in [*bases, *addons]}


def _brand_context(request: Any, scope: str, organization_name: str) -> dict[str, Any]:
    from skeleton.appearance.snapshot import current_appearance

    appearance = current_appearance()
    product = appearance.product_name or "Skeleton"
    logo = dark = ""
    if scope == "platform":
        if appearance.logo_version:
            logo = f"/brand/logo/?v={appearance.logo_version}"
            dark = f"/brand/logo-dark/?v={appearance.logo_dark_version}" if appearance.logo_dark_version else logo
    else:
        site = getattr(request, "organization_site", None)
        logo = dark = "/site/logo/" if site is not None and site.logo_key else ""
    return {
        "product_name": product,
        "organization_name": organization_name,
        "site_name": organization_name or product,
        "logo_url": logo,
        "logo_dark_url": dark,
    }


def landing_context(
    landing: Landing, values: Any, *, found: Any, site_url: str, brand: dict[str, Any]
) -> dict[str, Any]:
    """Every name a page may use."""
    from django.urls import reverse

    names, by_code = _offers_context(found)
    context = {
        "year": str(timezone.localdate().year),
        "site_url": site_url,
        "login_url": reverse("account_login"),
        **brand,
        **names,
    }
    for name, value in effective_values(landing, values).items():
        spec = next(item for item in landing.fields if item.name == name)
        if spec.kind == "package":
            # A code that is not offered now has no object: the page shows what it wrote for that case.
            context[f"{name}_code"], value = value, by_code.get(value, {})
        elif spec.kind == "phone":
            context[f"{name}_digits"] = "".join(char for char in value if char.isdigit())
        context[name] = value
    return context


def landing_html(
    landing: Landing, values: Any, *, found: Any, site_url: str, brand: dict[str, Any], preview: str = ""
) -> str:
    """The document alone, without the policy; ``skeleton.testing.appearance`` also draws pages with it."""
    context = landing_context(landing, values, found=found, site_url=site_url, brand=brand)
    return render(landing.nodes, context, raw={"preview": preview} if preview else {})


def _preview_bar(published: bool, back_url: str) -> str:
    text = (
        gettext("Pré-visualização da página publicada.")
        if published
        else gettext("Pré-visualização: esta página ainda não está publicada.")
    )
    return format_html(
        '<div role="status" style="position:sticky;top:0;z-index:2147483647;display:flex;flex-wrap:wrap;gap:4px 16px;'
        "justify-content:center;padding:10px 16px;background:#111827;color:#fff;font:14px/20px system-ui,sans-serif"
        '">{}<a href="{}" style="color:#fff;text-decoration:underline">{}</a></div>',
        text,
        back_url,
        gettext("Voltar"),
    )


def landing_response(
    request: Any,
    landing: Landing,
    values: Any,
    *,
    scope: str,
    organization_name: str = "",
    preview: tuple[bool, str] | None = None,
) -> HttpResponse:
    """The page of ``landing`` for this site; ``preview`` is ``(published, back_url)`` in the editor."""
    html = landing_html(
        landing,
        values,
        found=_offers(scope),
        site_url=f"{request.scheme}://{request.get_host()}",
        brand=_brand_context(request, scope, organization_name),
        preview=_preview_bar(*preview) if preview is not None else "",
    )
    response = HttpResponse(html)
    response["Content-Security-Policy"] = landing_policy(request)
    # A sandboxed document may not ask to be isolated from who opened it: the browser refuses the page.
    response["Cross-Origin-Opener-Policy"] = "unsafe-none"
    return response


@require_safe
def landing_file(request: Any, tag: str, path: str) -> HttpResponse:
    """``/brand/landing/<tag>/<path>``: one file of a landing page that exists now."""
    from .brand_views import IMMUTABLE, asset_response

    asset = landing_asset(tag, path)
    if asset is None:
        raise Http404
    response = asset_response(
        request, open_landing_asset(asset), asset.mime, asset.sha256[:16], cache_control=IMMUTABLE
    )
    response["Access-Control-Allow-Origin"] = "*"
    response["Cross-Origin-Resource-Policy"] = "cross-origin"
    return response
