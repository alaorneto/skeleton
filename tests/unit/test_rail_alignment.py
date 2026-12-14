"""The divider under the brand in the header is the rail's divider, at every width (#1276).

With a rail, the header's inner box drops its maximum width and its start padding from lg up, so
the 256px brand cell starts at the edge, like the rail. That rule lives in the components layer,
which loses to the element's own utilities (`max-w-7xl`, `lg:px-8`) unless it is important:
without `!important` the header stays centred above 1280px and the 32px padding pushes the brand,
so the two dividers drift apart.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPILED = (ROOT / "skeleton" / "web" / "static" / "skeleton" / "web" / "site.css").read_text(encoding="utf-8")
BASE = (ROOT / "skeleton" / "web" / "templates" / "skeleton" / "web" / "base.html").read_text(encoding="utf-8")


def _rule(selector: str) -> str:
    """The declarations of `selector` inside the lg media block that holds the rail's header rules."""
    block = re.search(r"@media \(min-width:64rem\)\{(body:has\(\.with-sidebar\)[^@]*)", COMPILED)
    assert block, "no lg block with the rail's header rules"
    match = re.search(re.escape(selector) + r"\{([^}]*)\}", block.group(1))
    assert match, f"{selector} has no lg rule"
    return match.group(1)


def test_the_header_with_a_rail_drops_its_width_cap_and_start_padding_over_its_utilities():
    inner = re.search(r'class="app-header-inner ([^"]*)"', BASE)
    assert inner and "max-w-7xl" in inner.group(1).split() and "lg:px-8" in inner.group(1).split()
    rule = _rule("body:has(.with-sidebar) .app-header-inner")
    assert "max-width:none!important" in rule
    assert "padding-inline-start:0!important" in rule


def test_the_brand_cell_and_the_rail_have_the_same_width_and_both_draw_the_divider():
    brand = _rule("body:has(.with-sidebar) .app-header .brand")
    assert "width:calc(var(--spacing) * 64)" in brand and "border-inline-end-width:1px" in brand
    # Square corners over the link's own `rounded-base`: the divider runs on into the rail's.
    assert "border-radius:0!important" in brand
    assert re.search(r"\.with-sidebar\{[^}]*grid-template-columns:16rem minmax\(0,1fr\)", COMPILED)


def test_the_open_drawer_is_a_full_height_panel_with_square_corners():
    """On the phone the open rail is a panel glued to the edge, not the rail's rounded card (#1276).

    `margin:0` must be important: the rail's own `max-lg:mb-6` utility would otherwise leave 24px
    empty under the drawer.
    """
    match = re.search(
        r"@media not all and \(min-width:64rem\)\{\.sidebar-wrapper>\.sidebar:not\(\.hidden\)\{([^}]*)\}", COMPILED
    )
    assert match, "no drawer rule"
    drawer = match.group(1)
    for declaration in (
        "position:fixed",
        "inset-block:0",
        "height:100dvh",
        "border-radius:0",
        "border-width:0",
        "border-inline-end-width:1px",
        "margin:0!important",
    ):
        assert declaration in drawer, declaration
