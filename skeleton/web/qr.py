"""The QR code of a link, drawn as inline SVG for the apps (#1410).

``qr_svg`` turns a value (in practice a link the app built) into one ``<svg>`` made of a single
path: no script, no ``style``, no ``id``, no external resource and nothing of the value in text,
so it goes inside any page under the core's CSP. Dark modules on a light square in every theme,
because a reader needs that contrast; the size comes from the CSS (``.qr-code``), never from the
markup. A QR code carries the same as the link it encodes: only what may already be on the screen.
"""

from __future__ import annotations

from django.utils.html import format_html
from django.utils.safestring import SafeString

# Error correction M (15%) and the quiet zone of 4 modules the standard asks for around the code.
BORDER = 4
# The most a QR code holds (version 40, numeric). Longer values are refused before encoding.
MAX_LENGTH = 7089
LABEL_MAX_LENGTH = 200


def qr_svg(data: str, *, label: str) -> SafeString:
    """The QR code of ``data`` as inline SVG, announced by ``label`` (``role="img"``).

    ``ValueError`` for an empty value, an empty or too long label, or a value that does not fit
    in a QR code; the message never repeats the value.
    """
    if not isinstance(data, str) or not data:
        raise ValueError("A QR code needs a value.")
    if not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX_LENGTH:
        raise ValueError(f"A QR code needs a label of 1 to {LABEL_MAX_LENGTH} characters.")
    matrix = _matrix(data)
    size = len(matrix)
    return format_html(
        '<svg class="qr-code" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {} {}" role="img" '
        'aria-label="{}" shape-rendering="crispEdges">'
        '<rect width="{}" height="{}" fill="#ffffff"/><path fill="#000000" d="{}"/></svg>',
        size,
        size,
        label.strip(),
        size,
        size,
        _path(matrix),
    )


def _matrix(data: str) -> list[list[bool]]:
    """The modules of the code with its quiet zone, ``True`` for a dark one."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M
    from qrcode.exceptions import DataOverflowError

    if len(data) > MAX_LENGTH:
        raise ValueError("The value does not fit in a QR code.")
    code = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=BORDER)
    code.add_data(data)
    try:
        code.make(fit=True)
    except (DataOverflowError, ValueError):
        # qrcode 8.2 says "Invalid version (was 41 ...)" for text past version 40; never chain it.
        raise ValueError("The value does not fit in a QR code.") from None
    return code.get_matrix()


def _path(matrix: list[list[bool]]) -> str:
    """One rectangle per run of dark modules in a row: ``M x y h n v 1 h -n z``."""
    parts = []
    for y, row in enumerate(matrix):
        x = 0
        while x < len(row):
            if not row[x]:
                x += 1
                continue
            start = x
            while x < len(row) and row[x]:
                x += 1
            parts.append(f"M{start} {y}h{x - start}v1h-{x - start}z")
    return "".join(parts)
