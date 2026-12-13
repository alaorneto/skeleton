"""The CSS tokens are the colours of the design library (#1275).

``design/tools/tokens.py`` holds the colours of ``design/skeleton.figcraft`` in the light and dark
modes, each with the CSS property that carries it. ``frontend/src/tokens.css`` must give every one of
those properties the same value in both modes: a colour changed on one side only fails here.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOKENS_CSS = ROOT / "frontend" / "src" / "tokens.css"
DESIGN_TOKENS = ROOT / "design" / "tools" / "tokens.py"
_DECLARATION = re.compile(r"(--[\w-]+)\s*:\s*([^;]+);")


def _design_colors() -> dict[str, tuple[str, str, str, str]]:
    spec = importlib.util.spec_from_file_location("design_tokens", DESIGN_TOKENS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.COLORS


def _blocks() -> tuple[dict[str, str], dict[str, str]]:
    """The light declarations (``@theme`` blocks and ``:root``) and the dark ones (``@variant dark``)."""
    source = re.sub(r"/\*.*?\*/", "", TOKENS_CSS.read_text(encoding="utf-8"), flags=re.S)
    start = source.index("@variant dark")
    dark_source = source[start : source.index("\n  }\n}", start)]
    light = dict(_DECLARATION.findall(source[:start]))
    dark = {**light, **dict(_DECLARATION.findall(dark_source))}
    return light, dark


def _resolve(value: str, tokens: dict[str, str]) -> str:
    """Follow ``var(--x)`` until a literal colour; the first six hex digits, lower case."""
    for _ in range(10):
        match = re.fullmatch(r"var\((--[\w-]+)\)", value.strip())
        if not match:
            break
        value = tokens[match.group(1)]
    return value.strip().lower()[:7]


def test_every_design_colour_has_its_value_in_tokens_css(subtests):
    light, dark = _blocks()
    for name, (light_value, dark_value, prop, _description) in _design_colors().items():
        if not prop:
            continue
        for mode, expected, tokens in (("claro", light_value, light), ("escuro", dark_value, dark)):
            with subtests.test(token=name, mode=mode):
                assert prop in tokens, f"{prop} não está em tokens.css"
                assert _resolve(tokens[prop], tokens) == expected.lower()[:7]


def test_only_white_on_brand_has_no_css_property():
    missing = [name for name, (_l, _d, prop, _desc) in _design_colors().items() if not prop]
    assert missing == ["base/on-primary"]
