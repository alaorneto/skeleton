"""The QR code of a link in a template (#1410): ``{% load skeleton_qr %}``.

``{% qr_code url label="Abrir no celular" %}`` draws ``skeleton.web.qr.qr_svg(url, label=...)``:
inline SVG sized by the ``.qr-code`` class. An empty value is a programming error and raises.
"""

from __future__ import annotations

from django import template
from django.utils.safestring import SafeString

from skeleton.web.qr import qr_svg

register = template.Library()


@register.simple_tag
def qr_code(data: str, *, label: str) -> SafeString:
    """The QR code of ``data``, announced to screen readers by ``label``."""
    return qr_svg(str(data) if data is not None else "", label=str(label))
