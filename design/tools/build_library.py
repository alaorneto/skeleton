"""Build design/skeleton.figcraft, the Skeleton design system library.

Usage (from the repository root, with figcraft-cli on PATH):

    py -3 design/tools/build_library.py

The file is rebuilt from scratch: variables from tokens.py, icons from
skeleton/web/templates/skeleton/web/components/icon.html, components, screen
patterns and the theme page. It is then published as a FigCraft library. Never
edit skeleton.figcraft by hand without porting the change here: the next build
replaces it.

A product that extends Skeleton calls build() with its Theme (theme.py): the same
library in the product's 12 theme colours, logo and name, plus the product's own
pages through `extra`. See DESIGN.md.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from composites import build_components  # noqa: E402
from figcraft_script import FONT, MONO, Script, run  # noqa: E402
from patterns import build_cover, build_foundations, build_icon_page, build_patterns  # noqa: E402
from screens import (  # noqa: E402
    ACCOUNT_PLATFORM_SCREENS,
    ENTRY_SCREENS,
    ORG_SCREENS,
    build_interactions,
    build_screen_group,
    screen_login,
    screen_org_home,
)
from theme import THEME, Theme  # noqa: E402
from tokens import COLORS, ICON_TONES, MODES, NUMBERS, TEXT_STYLE_EXTRAS, TEXT_STYLES  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ICON_TEMPLATE = ROOT / "skeleton/web/templates/skeleton/web/components/icon.html"
OUT = ROOT / "design/skeleton.figcraft"
SCRIPT = ROOT / "design/tools/.build/skeleton.json"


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


def build(theme: Theme | None = None, out: Path = OUT, script: Path = SCRIPT, extra=None) -> None:
    """Build and publish the library; `extra(s, lib, icons, pages)` adds a product's own pages."""
    if theme is not None:
        apply_theme(theme)
    icons = read_icons()
    icons.update(THEME.extra_icons)
    s = Script()
    define_tokens(s)
    s.cmd("page.rename", {"name": "Capa"})
    cover = None  # the first page; filled by build_cover through the current page
    pages = {}
    for title in (
        "Fundamentos",
        "Ícones",
        "Componentes",
        "Padrões de tela",
        "Telas · Entrada e Sistema",
        "Telas · Organização",
        "Telas · Conta e Plataforma",
        "Interações",
        "Temas",
    ):
        pages[title] = s.cmd("page.add", {"name": title}, keep=True)
    s.cmd("page.select", {"id": pages["Fundamentos"]})
    define_styles(s, None)
    build_foundations(s)
    s.cmd("page.select", {"id": pages["Ícones"]})
    icon_refs = build_icon_page(s, icons)
    s.cmd("page.select", {"id": pages["Componentes"]})
    lib = build_components(s, icon_refs)
    s.cmd("page.select", {"id": pages["Padrões de tela"]})
    screens = build_patterns(s, lib, icon_refs)
    s.cmd("page.select", {"id": pages["Telas · Entrada e Sistema"]})
    build_screen_group(s, lib, icon_refs, ENTRY_SCREENS)
    s.cmd("page.select", {"id": pages["Telas · Organização"]})
    build_screen_group(s, lib, icon_refs, ORG_SCREENS)
    s.cmd("page.select", {"id": pages["Telas · Conta e Plataforma"]})
    build_screen_group(s, lib, icon_refs, ACCOUNT_PLATFORM_SCREENS)
    s.cmd("page.select", {"id": pages["Interações"]})
    build_interactions(s, lib, icon_refs)
    s.cmd("page.select", {"id": pages["Temas"]})
    build_patterns(s, lib, icon_refs, themes=True, only=screens)
    # Also show Entry Login and Organization Home in Light vs Dark on Temas.
    base_y = 4 * (900 + 160)
    for idx, (label, fn) in enumerate((("Entrada · Login", screen_login), ("Organização · Início", screen_org_home))):
        y = base_y + idx * (900 + 160)
        fn(s, lib, icon_refs, 0, y, "Claro")
        dark = fn(s, lib, icon_refs, 1440 + 160, y, "Escuro")
        s.set(dark, name=f"{label} · Escuro")
    if extra is not None:
        extra(s, lib, icon_refs, pages)
    s.cmd("page.select", {"index": 0})
    build_cover(s, cover)
    s.cmd(
        "design.configure",
        {"preset": "recommended", "grid": 2, "radii": [2, 4, 6, 8, 12, 16, 999], "brand": [COLORS["tema/marca"][0]]},
    )
    script.parent.mkdir(parents=True, exist_ok=True)
    s.dump(script)
    print(run(script, out)[-600:])
    publish = script.with_name("publish.json")
    publish.write_text(
        json.dumps([{"command": "library.publish", "params": {"description": THEME.description}}], ensure_ascii=False),
        encoding="utf-8",
    )
    print(run(publish, out, source=out)[-300:])


if __name__ == "__main__":
    build()
