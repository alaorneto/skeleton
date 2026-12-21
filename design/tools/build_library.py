"""The Skeleton design system library: variables, icons, components, patterns, interactions and themes.

Variables come from tokens.py, icons from skeleton/web/templates/skeleton/web/components/icon.html.
build_screens.py draws this library, adds the screen blocks and every screen of the product, and
publishes design/skeleton.figcraft. Never edit that file by hand: the next build replaces it.

A product that extends Skeleton calls build_screens.build() with its Theme (theme.py): the same library
in the product's 12 theme colours, logo and name, plus the product's own page and screens. See DESIGN.md.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from composites import build_components  # noqa: E402
from figcraft_script import FONT, MONO, Script  # noqa: E402
from patterns import build_cover, build_foundations, build_icon_page, build_patterns  # noqa: E402
from screens import build_interactions  # noqa: E402
from theme import THEME, Theme  # noqa: E402
from tokens import COLORS, ICON_TONES, MODES, NUMBERS, TEXT_STYLE_EXTRAS, TEXT_STYLES  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ICON_TEMPLATE = ROOT / "skeleton/web/templates/skeleton/web/components/icon.html"


def read_icons() -> dict[str, list[str]]:
    """Name -> SVG path data, in the order icon.html declares them."""
    source = ICON_TEMPLATE.read_text(encoding="utf-8")
    icons: dict[str, list[str]] = {}
    for match in re.finditer(r'name == "([a-z0-9-]+)" %\}(.*?)(?=\{% (?:elif|endif|else))', source, re.S):
        name, body = match.groups()
        if name in icons:
            continue
        icons[name] = re.findall(r'<path d="([^"]+)"', body)
    return icons


def define_tokens(s: Script) -> None:
    s.cmd("variable.createCollection", {"name": "Cores", "modes": list(MODES)})
    for name, (light, dark, web, description) in COLORS.items():
        s.cmd(
            "variable.create",
            {
                "collection": "Cores",
                "name": name,
                "type": "color",
                "values": {"Claro": light, "Escuro": dark},
                "description": description,
            },
        )
        if web:
            s.cmd("variable.update", {"variable": name, "codeSyntax": {"WEB": f"var({web})"}})
    s.cmd("variable.createCollection", {"name": "Ícone", "modes": list(ICON_TONES)})
    s.cmd(
        "variable.create",
        {
            "collection": "Ícone",
            "name": "ícone/traço",
            "type": "color",
            "values": {mode: {"alias": token} for mode, token in ICON_TONES.items()},
            "description": "Cor do traço dos ícones: escolha o modo da coleção Ícone na instância",
        },
    )
    s.cmd("variable.createCollection", {"name": "Medidas", "modes": ["Padrão"]})
    for name, (value, description) in NUMBERS.items():
        s.cmd(
            "variable.create",
            {
                "collection": "Medidas",
                "name": name,
                "type": "number",
                "value": value,
                "description": description,
            },
        )


def define_styles(s: Script, page) -> None:
    """Text and effect styles, defined from sample layers on the foundations page."""
    holder = s.frame(page, "Amostras de estilo", x=-2000, y=0, layout="vertical", gap=8, sizingH="hug", sizingV="hug")
    for name, (size, line, weight, tracking, family) in TEXT_STYLES.items():
        sample = s.node(
            "text",
            holder,
            name,
            text=name,
            fontFamily=MONO if family == "mono" else FONT,
            fontSize=size,
            lineHeight=line,
            fontWeight=weight,
            letterSpacing=tracking,
        )
        if name in TEXT_STYLE_EXTRAS:
            s.set(sample, **TEXT_STYLE_EXTRAS[name])
        s.cmd("style.create", {"type": "text", "name": name, "from": sample})
    shadows = {
        "Sombra/Cartão": [
            {"type": "dropShadow", "color": "#0000000A", "offset": [0, 1], "radius": 2},
            {"type": "dropShadow", "color": "#00000008", "offset": [0, 2], "radius": 6, "spread": -1},
        ],
        "Sombra/Barra fixa": [
            {"type": "dropShadow", "color": "#0000000F", "offset": [0, -4], "radius": 14, "spread": -2},
            {"type": "dropShadow", "color": "#00000008", "offset": [0, -1], "radius": 3},
        ],
        "Sombra/Flutuante": [
            {"type": "dropShadow", "color": "#00000024", "offset": [0, 16], "radius": 36, "spread": -8},
            {"type": "dropShadow", "color": "#00000014", "offset": [0, 6], "radius": 14, "spread": -4},
            {"type": "dropShadow", "color": "#0000000A", "offset": [0, 1], "radius": 3},
        ],
    }
    for name, effects in shadows.items():
        sample = s.frame(holder, name, width=40, height=40, fill="#FFFFFF", effects=effects)
        s.cmd("style.create", {"type": "effect", "name": name, "from": sample})
    s.cmd("edit.delete", {"ids": [holder]})


def apply_theme(theme: Theme) -> None:
    """Make the generator draw the product: its theme colours, name and logo."""
    unknown = [name for name in theme.colors if not name.startswith("tema/") or name not in COLORS]
    if unknown:
        raise ValueError(f"a product theme changes only the 12 tema/ tokens, not {unknown}")
    for name, (light, dark) in theme.colors.items():
        _old_light, _old_dark, web, description = COLORS[name]
        COLORS[name] = (light, dark, web, description)
    for key, value in vars(theme).items():
        setattr(THEME, key, value)


def draw_library(s: Script, extra=None) -> dict:
    """The library pages on `s`; returns its components by key. `extra(s, lib, icons, pages)` adds a product's page."""
    icons = read_icons()
    icons.update(THEME.extra_icons)
    define_tokens(s)
    s.cmd("page.rename", {"name": "Capa"})
    titles = ("Fundamentos", "Ícones", "Componentes", "Padrões de tela", "Interações", "Temas")
    pages = {title: s.cmd("page.add", {"name": title}, keep=True) for title in titles}
    s.cmd("page.select", {"id": pages["Fundamentos"]})
    define_styles(s, None)
    build_foundations(s)
    s.cmd("page.select", {"id": pages["Ícones"]})
    icon_refs = build_icon_page(s, icons)
    s.cmd("page.select", {"id": pages["Componentes"]})
    lib = build_components(s, icon_refs)
    s.cmd("page.select", {"id": pages["Padrões de tela"]})
    patterns = build_patterns(s, lib, icon_refs)
    s.cmd("page.select", {"id": pages["Interações"]})
    build_interactions(s, lib, icon_refs)
    s.cmd("page.select", {"id": pages["Temas"]})
    build_patterns(s, lib, icon_refs, themes=True, only=patterns)
    if extra is not None:
        extra(s, lib, icon_refs, pages)
    s.cmd("page.select", {"index": 0})
    build_cover(s, None)
    s.cmd(
        "design.configure",
        {"preset": "recommended", "grid": 2, "radii": [2, 4, 6, 8, 12, 16, 999], "brand": [COLORS["tema/marca"][0]]},
    )
    return lib
