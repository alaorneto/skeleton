"""The product a build draws: Skeleton by default, or a product that extends it.

A product changes only what docs/themes.md lets a theme change: the 12 tema/ colour
tokens, the logo and the product name. Everything else (base, states, categories,
type, spacing, components and screens) comes from this generator unchanged, so the
product's file is the Skeleton library in the product's theme plus its own domain
pages. See DESIGN.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Theme:
    name: str = "Skeleton"
    # tema/<token> -> (light, dark); only the 12 theme tokens may be given.
    colors: dict[str, tuple[str, str]] = field(default_factory=dict)
    logo_icon: str = "logo"
    # Extra icon paths (24 px viewBox, stroke), such as the product's logo mark.
    extra_icons: dict[str, list[str]] = field(default_factory=dict)
    description: str = "Sistema de design do Skeleton"
    generator: str = "design/tools/build_library.py"


THEME = Theme()
