"""The public page of a site for whoever has not signed in (#619, #1472): a landing page or blocks.

One rule for the root of the platform, the organization's own address and the two previews: the
landing page the document names while it is available; else the blocks; else nothing, and the
caller sends the person to the login.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpResponse
from django.shortcuts import render

from skeleton.common.page_blocks import PageState

__all__ = ["public_page"]

WIDE = frozenset({"features", "steps", "stats", "plans"})  # Blocks laid out in columns.


def _plans(blocks: list[dict[str, Any]], scope: str) -> dict[str, Any]:
    """The packages for the ``plans`` blocks, read only when the page has one."""
    if not any(block.get("type") == "plans" for block in blocks):
        return {}
    from .landing import _offers, _offers_context

    names, _by_code = _offers_context(_offers(scope))
    return {"packages": names["packages"], "addons": names["addons"]}


def public_page(
    request: Any,
    state: PageState,
    *,
    scope: str,
    organization_name: str = "",
    preview: tuple[bool, str] | None = None,
) -> HttpResponse | None:
    """The response of the page, or ``None`` when there is nothing to show.

    ``preview`` is ``(published, back_url)``: the editor's preview always shows something, even an
    empty page.
    """
    chosen = state.landing
    if chosen is not None:
        from skeleton.appearance.landings import get_landing

        from .landing import landing_response

        landing = get_landing(chosen["key"], scope)
        if landing is not None:
            return landing_response(
                request,
                landing,
                chosen.get("values"),
                scope=scope,
                organization_name=organization_name,
                preview=preview,
            )
    blocks = state.blocks
    if not blocks and preview is None:
        return None
    context: dict[str, Any] = {
        "blocks": blocks,
        "wide": any(block.get("type") in WIDE for block in blocks),
        "offers": _plans(blocks, scope),
    }
    if preview is not None:
        context.update(preview=True, published=preview[0], back_url=preview[1])
    return render(request, "skeleton/web/pages/public.html", context)
