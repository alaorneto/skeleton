"""A focused field reinforces its own border; the "Mais ações" menu keeps each item on one line (#1502)."""

import re
from pathlib import Path

COMPILED = (
    Path(__file__).resolve().parents[2] / "skeleton" / "web" / "static" / "skeleton" / "web" / "site.css"
).read_text(encoding="utf-8")
FIELDS = ":is(input,select,textarea)"


def _rule(selector):
    found = re.search(r"(?:^|[{}])" + re.escape(selector) + r"\{([^{}]*)\}", COMPILED)
    assert found, f"{selector} is not in the compiled CSS"
    return dict(part.split(":", 1) for part in found[1].split(";") if ":" in part)


def test_a_focused_field_has_one_border_in_the_focus_colour(subtests):
    for selector, colour in (
        (f"{FIELDS}:focus-visible", "var(--color-focus)"),
        (f"{FIELDS}[aria-invalid=true]:focus-visible", "var(--color-danger)"),
        (".combobox-control:focus-within", "var(--color-focus)"),
    ):
        with subtests.test(selector=selector):
            rule = _rule(selector)
            assert rule["border-color"] == colour
            # One pixel against the border, with no gap: a second ring would read as a second border.
            assert rule["box-shadow"] == f"0 0 0 1px {colour}"


def test_a_control_without_a_border_keeps_the_ring():
    ring = _rule("input:is([type=checkbox],[type=radio],[type=range],[type=color]):focus-visible")
    assert ring["box-shadow"].endswith("0 0 0 4px var(--color-focus)")


def test_the_more_menu_is_as_wide_as_its_longest_item():
    panel = _rule(".more-menu-panel")
    assert panel["width"] == "max-content"
    assert panel["max-width"] == "calc(100vw - 2rem)"


def test_on_a_phone_the_menu_hangs_from_the_whole_toolbar():
    # The button may be anywhere in the bar: anchored to it, the panel would leave the screen.
    for part in (r"\{position:relative\}", r">\.more-menu\{position:static\}", r">\.more-menu>\.more-menu-panel\{"):
        assert re.search(r"\.toolbar:has\(>\.more-menu\)" + part, COMPILED), part
