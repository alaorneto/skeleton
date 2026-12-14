"""The base's fixed colours stay put whatever the brand (#1275).

The theme and the organization's brand colour change only the brand tokens; the neutrals, the
five status tones and the categorical palette belong to the base. So the "Em andamento" pill keeps
the base's blue under a green brand, and every category dot stays legible next to the surfaces.
"""

import re
from pathlib import Path

import pytest

from skeleton.tenancy.branding import _rgb, contrast, palette
from skeleton.web.templatetags.skeleton_format import status_badge

ROOT = Path(__file__).resolve().parents[2]
TOKENS = (ROOT / "frontend" / "src" / "tokens.css").read_text(encoding="utf-8")
COMPILED = (ROOT / "skeleton" / "web" / "static" / "skeleton" / "web" / "site.css").read_text(encoding="utf-8")
FIXED = ("--color-neutral", "--color-fg-neutral", "--color-category-") + tuple(
    prefix for tone in ("info", "success", "warning", "danger") for prefix in (f"--color-{tone}", f"--color-fg-{tone}")
)
GREEN = "#15803d"  # A green brand that passes the AA check of the brand colour.
NON_TEXT = 3.0  # WCAG 1.4.11: graphical objects next to their background.


def _declarations(block: str) -> dict[str, str]:
    return dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block))


def _light_and_dark() -> tuple[dict[str, str], dict[str, str]]:
    dark_at = TOKENS.index("@variant dark {")
    return _declarations(TOKENS[:dark_at]), _declarations(TOKENS[dark_at:])


def test_a_green_brand_redefines_no_fixed_token():
    css = palette(GREEN).css()
    names = set(re.findall(r"(--[\w-]+)\s*:", css))
    assert names, css
    assert not [name for name in names if name.startswith(FIXED)]


def test_the_in_progress_pill_uses_the_base_blue_not_the_brand():
    pill = str(status_badge("running"))
    assert "Em andamento" in pill and "badge-brand" in pill
    rule = re.search(r"\.badge-brand,\.badge-info\{([^}]*)\}", COMPILED)
    assert rule, "the running pill shares the info tone"
    assert "--color-info" in rule.group(1) and "--color-brand" not in rule.group(1)
    assert "--color-info" not in palette(GREEN).css()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_categorical_palette_has_non_text_contrast_on_every_surface(scheme, subtests):
    light, dark = _light_and_dark()
    tokens = light if scheme == "light" else dark
    categories = {name: value.strip() for name, value in tokens.items() if name.startswith("--color-category-")}
    assert len(categories) == 8
    # Where a category dot is drawn: the page, cards, table rows and the hover tint of a row.
    surfaces = [
        tokens["--color-canvas"].strip(),
        tokens["--color-neutral-primary-soft"].strip(),
        tokens["--color-neutral-primary"].strip(),
        tokens["--color-neutral-secondary-soft"].strip(),
    ]
    # A dot whose fill falls short on a surface draws a darker edge there (site.css): the edge is
    # what touches the background, so it is the colour measured.
    edges = dict(re.findall(r"\.category-dot\.category-(\w+)\{box-shadow:0 0 0 1px (#[0-9a-f]{6})\}", COMPILED))
    for name, value in categories.items():
        edge = edges.get(name.removeprefix("--color-category-")) if scheme == "light" else None
        for surface in surfaces:
            with subtests.test(category=name, surface=surface):
                best = max(contrast(_rgb(value), _rgb(surface)), contrast(_rgb(edge), _rgb(surface)) if edge else 0)
                assert best >= NON_TEXT
