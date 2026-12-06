"""Template tags of the interface slots (#1052).

``{% render_slot "orders.customer_highlights" customer_id=customer.sysid %}`` draws the slot with
the core's component of its kind; ``{% slot_items "orders.customer_tabs" customer_id=customer.sysid
as tabs %}`` hands the ``SlotItem`` tuple to a screen with its own layout. Both run each
contribution once per request (``skeleton.web.slots``), with its failures isolated. A deferred
panel among those items (``item.deferred_url``, #1166) is drawn with ``{% slot_panel_region item %}``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django import template
from django.utils.safestring import SafeString

from skeleton.system.slots import SlotItem
from skeleton.web.slots import render_slot_html, resolve_slot

register = template.Library()


def _request(context: Any) -> Any:
    request = context.get("request")
    if request is None:
        raise template.TemplateSyntaxError("Slot tags need the request in the template context.")
    return request


@register.simple_tag(takes_context=True)
def render_slot(context: Any, slot_name: str, **subject: UUID) -> SafeString:
    """The slot drawn with the core's components; nothing when no contribution is visible."""
    return render_slot_html(_request(context), slot_name, **subject)


@register.simple_tag(takes_context=True)
def slot_panel_region(context: Any, item: SlotItem) -> SafeString:
    """The deferred region of a deferred panel item (#1166); nothing for any other item."""
    from django.utils.translation import gettext

    from skeleton.web.fragments import deferred_region_html

    if not isinstance(item, SlotItem) or not item.deferred_url:
        return SafeString("")
    return deferred_region_html(
        item.deferred_url, request=_request(context), label=gettext("Carregando…"), title=item.contribution.label
    )


@register.simple_tag(takes_context=True)
def slot_items(context: Any, slot_name: str, **subject: UUID) -> tuple[SlotItem, ...]:
    """The visible contributions with their data and links, for ``{% slot_items ... as name %}``."""
    return resolve_slot(_request(context), slot_name, **subject)
