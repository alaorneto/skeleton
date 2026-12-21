"""Build design/skeleton.figcraft: the library, the screen blocks and one frame per page template.

Usage (from the repository root, with FigCraft installed):

    py -3 design/tools/build_screens.py              # everything; about 2 minutes
    py -3 design/tools/build_screens.py --screens    # reuse the library of the last build; seconds
    py -3 design/tools/build_screens.py --screens --only billing --out previa.figcraft

The screens are data: design/telas/*.jsonl, one page of the file each, one line per template. compose.py
turns a line into a frame made only of library instances. To change a screen, change its line; to change
what repeats, change the component (components.py, composites.py) or the block (pieces.py).

A product that extends Skeleton calls build() with its own Product, and build_linked() for a file that
only has screens and uses the product's file as a library.
"""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_library  # noqa: E402
import components  # noqa: E402
from compose import Composer  # noqa: E402
from figcraft_script import Ref, Script, run, var  # noqa: E402
from patterns import IconLib  # noqa: E402
from pieces import shared_pieces  # noqa: E402
from rails import ACCOUNT, PLATFORM, SETTINGS, SETTINGS_MEMBER, SKELETON_ORG, build_rails, rail_height  # noqa: E402
from theme import THEME, Theme  # noqa: E402

DESIGN = Path(__file__).resolve().parents[1]
RAILS = {
    "Organização": SKELETON_ORG,
    "Configuração": SETTINGS,
    "Configuração · Membro": SETTINGS_MEMBER,
    "Conta": ACCOUNT,
    "Plataforma": PLATFORM,
}
BLOCKS_PAGE = "Blocos de tela"
DESIGN_RULES = {"preset": "recommended", "grid": 2, "radii": [2, 4, 6, 8, 12, 16, 999]}
WRAPPED_LABELS = ("Campo de texto", "Área de texto", "Lista de escolha", "Editor de texto", "Registro selado")


@dataclass
class Product:
    """What a product file is made of; Skeleton is the default."""

    name: str = "skeleton"
    out: Path = DESIGN / "skeleton.figcraft"
    screens: Path = DESIGN / "telas"
    work: Path = DESIGN / "tools/.build"
    organization: str = "Organização Exemplo"
    rails: dict = field(default_factory=lambda: RAILS)
    theme: Theme | None = None
    # extra(s, lib, icons, pages): the product's own library page.
    extra: Callable | None = None
    # blocks(s, lib, icons, section): the screen blocks only this product has.
    blocks: Callable | None = None


# -- screens as data ------------------------------------------------------------------------------
def load(folder: Path) -> list[tuple[str, list[dict]]]:
    """[(page title, screens)] in file order."""
    groups = []
    for path in sorted(folder.glob("*.jsonl")):
        head, *rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for row in rows:
            row.setdefault("blocks", [])
        groups.append((head["page"], rows))
    return groups


def draw(s: Script, lib, icons, screens, title, product, *, mobile=False, mode="Claro") -> None:
    s.cmd("page.select", {"id": s.cmd("page.add", {"name": title}, keep=True)})
    heights = {k: rail_height(v) for k, v in product.rails.items()}
    composer = Composer(s, lib, icons, org=product.organization, mobile=mobile, product=THEME.name, heights=heights)
    width, per_row = (375, 10) if mobile else (1440, 5)
    for i, d in enumerate(screens):
        composer.screen(json.loads(json.dumps(d)), (i % per_row) * (width + 120), (i // per_row) * 3000, mode)


def draw_all(s: Script, lib, icons, product: Product, only: str | None) -> int:
    total, chosen = 0, []
    for title, screens in load(product.screens):
        mine = [d for d in screens if only is None or only in d["t"]]
        if mine:
            draw(s, lib, icons, mine, title, product)
            total += len(mine)
            chosen += mine
    # A line says in "also" when its screen is drawn on a phone or in the dark mode too.
    for title, key, options in (
        ("Celular", "celular", {"mobile": True}),
        ("Modo escuro", "escuro", {"mode": "Escuro"}),
    ):
        mine = [d for d in chosen if key in d.get("also", ())]
        draw(s, lib, icons, mine, title, product, **options)
    return total


# -- the FigCraft file ----------------------------------------------------------------------------
def read_nodes(path: Path) -> tuple[list[int], dict]:
    with zipfile.ZipFile(path) as archive:
        document = json.loads(archive.read("document.json"))
    return document["pages"], document["nodes"]


def results(output: str) -> list[dict]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def execute(product: Product, label: str, steps: list[dict], out: Path, source: Path | None = None) -> list[dict]:
    script = product.work / f"{product.name}-{label}.json"
    script.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
    return results(run(script, out, source=source))


def catalogue(listed: list[dict], keys: dict[str, str]):
    """The library as ids of an existing file: components by generator key, icons by name and size."""
    by_name = {c["name"]: c["id"] for c in listed}
    icons = IconLib()
    for c in listed:
        folder = c.get("folder") or []
        if c["name"].startswith("Tamanho=") and folder and folder[-1].startswith("Ícone/"):
            icons[folder[-1].removeprefix("Ícone/"), int(c["name"].removeprefix("Tamanho="))] = c["id"]
    return {key: by_name[name] for key, name in keys.items() if name in by_name}, icons


class Recorder(Script):
    """A script that remembers the layer name of every component, to find it again in the saved file."""

    def __init__(self) -> None:
        super().__init__()
        self.names: dict[str, str] = {}

    def variant_set(self, parent, name, *args, **kwargs):
        made = super().variant_set(parent, name, *args, **kwargs)
        self.names[made[0].name] = name
        return made

    def single(self, parent, name, *args, **kwargs):
        made = super().single(parent, name, *args, **kwargs)
        self.names[made.name] = name
        return made

    def set(self, ref, **props):
        if isinstance(ref, Ref) and "name" in props:
            self.names[ref.name] = props["name"]
        return super().set(ref, **props)

    def keys(self, lib) -> dict[str, str]:
        return {k: self.names[v.name] for k, v in lib.items() if isinstance(v, Ref) and v.name in self.names}


def optional_choice_layers(s: Script, nodes: dict) -> None:
    """The choice card may hide its icon and its description: an icon that says nothing is noise."""
    card = next(n for n in nodes.values() if n.get("type") == "componentSet" and n.get("name") == "Cartão de escolha")

    def layer(parent, name):
        return next(c for c in nodes[str(parent)]["children"] if nodes[str(c)].get("name") == name)

    for prop, layers in (
        ("Mostrar ícone", [layer(v, "Ícone") for v in card["children"]]),
        ("Mostrar descrição", [layer(layer(v, "Textos"), "Descrição") for v in card["children"]]),
    ):
        s.cmd(
            "component.addProperty",
            {"id": card["id"], "name": prop, "type": "boolean", "layer": layers[0], "default": True},
        )
        for other in layers[1:]:
            s.cmd("component.bindProperty", {"layer": other, "property": prop})


def wrap_labels(s: Script, nodes: dict) -> None:
    """Field labels wrap instead of being cut at the edge of a narrow column."""
    labels, checks = [], []
    for node in nodes.values():
        if node.get("type") not in ("component", "componentSet"):
            continue
        if node["type"] == "componentSet" and node.get("name") == "Caixa de seleção":
            checks += node["children"]
        if node.get("name", "").split("/")[-1] in WRAPPED_LABELS:
            stack = list(node["children"])
            while stack:
                child = nodes[str(stack.pop())]
                stack += child.get("children", [])
                if child.get("type") == "text" and child.get("name") in ("Rótulo", "Autoria"):
                    labels.append(child["id"])
    s.cmd("node.set", {"ids": checks, "props": {"sizingV": "hug", "minHeight": 32}})
    s.cmd("node.set", {"ids": labels, "props": {"sizingH": "fill", "textAutoResize": "height"}})


def draw_blocks(s: Script, lib, icons, product: Product) -> None:
    s.cmd("page.select", {"id": s.cmd("page.add", {"name": BLOCKS_PAGE}, keep=True)})
    root = s.frame(
        None,
        BLOCKS_PAGE,
        x=0,
        y=0,
        layout="vertical",
        gap=96,
        padding=80,
        crossAlign="min",
        sizingH="hug",
        sizingV="hug",
        fill=var("base/ground"),
    )
    s.text(root, BLOCKS_PAGE, "Título/Página", "base/heading", name="Título")
    note = "Cada bloco que se repete nas telas, com áreas de conteúdo livre. Toda tela é montada só com eles."
    shared_pieces(s, lib, icons, components.section(s, root, "Blocos compartilhados", note))
    if product.blocks is not None:
        note = f"O que só o {THEME.name} usa."
        product.blocks(s, lib, icons, components.section(s, root, f"Blocos do {THEME.name}", note))
    rails = components.section(s, root, "Trilho por contexto", "Os itens reais de cada contexto.")
    build_rails(s, lib, icons, rails, product.rails, product.organization)


def build_blocks(product: Product, library: Path, keys_file: Path) -> None:
    """The library file: the generator's library, then the screen blocks on top of it."""
    base = product.work / f"{product.name}-base.figcraft"
    s = Recorder()
    keys = s.keys(build_library.draw_library(s, product.extra))
    execute(product, "base", s.script(), base)
    listed = execute(
        product, "list", [{"command": "component.list", "params": {}}], product.work / "tmp.figcraft", source=base
    )
    lib, icons = catalogue(listed[-1]["result"], keys)
    s = Recorder()
    _pages, nodes = read_nodes(base)
    optional_choice_layers(s, nodes)
    wrap_labels(s, nodes)
    draw_blocks(s, lib, icons, product)
    keys.update(s.keys(lib))
    keys_file.write_text(json.dumps(keys, ensure_ascii=False), encoding="utf-8")
    execute(product, "blocks", s.script(), library, source=base)


def arrange(path: Path) -> list[dict]:
    """Rows of screens follow the real height of their frames."""
    steps = []
    pages, nodes = read_nodes(path)
    for page_id in pages:
        page = nodes[str(page_id)]
        if not page["name"].startswith(("Telas ·", "Celular", "Modo escuro")):
            continue
        rows: dict[int, list[tuple[int, float]]] = {}
        for frame_id in page.get("children", []):
            frame = nodes[str(frame_id)]
            main = [nodes[str(c)]["height"] for c in frame["children"] if nodes[str(c)].get("name") == "Principal"]
            phone = frame["width"] < 500
            height = max([812 if phone else frame.get("min_height") or 900, *(main or [frame["height"]])])
            if abs(height - frame["height"]) > 0.5:
                steps.append(
                    {
                        "command": "node.set",
                        "params": {"ids": [frame_id], "props": {"sizingV": "fixed", "height": height}},
                    }
                )
            rows.setdefault(round((frame.get("transform") or [1, 0, 0, 1, 0, 0])[5]), []).append((frame_id, height))
        y = 0
        for key in sorted(rows):
            ids = [frame_id for frame_id, _ in rows[key]]
            steps.append({"command": "node.set", "params": {"ids": ids, "props": {"y": y}}})
            y += max(height for _, height in rows[key]) + 160
    return steps


def add_screens(product: Product, base: Path, listed, keys, only, *, publish: bool, prologue=()) -> None:
    lib, icons = catalogue(listed, keys)
    s = Script()
    for command, params in prologue:
        s.cmd(command, params)
    total = draw_all(s, lib, icons, product, only)
    s.cmd("page.select", {"index": 0})
    execute(product, "screens", s.script(), product.out, source=base)
    post = arrange(product.out)
    if publish:
        post.append({"command": "library.publish", "params": {"description": THEME.description}})
    execute(product, "arrange", post, product.out, source=product.out)
    print(product.out.name, total, "telas", product.out.stat().st_size // 1024, "KB")


def build(product: Product | None = None, *, screens_only: bool = False, only: str | None = None) -> None:
    """Library, blocks and screens in one file, published as a FigCraft library."""
    product = product or Product()
    if product.theme is not None:
        build_library.apply_theme(product.theme)
    product.work.mkdir(parents=True, exist_ok=True)
    library = product.work / f"{product.name}-library.figcraft"
    keys_file = product.work / f"{product.name}-keys.json"
    if not screens_only or not library.exists():
        build_blocks(product, library, keys_file)
    listed = execute(
        product, "list", [{"command": "component.list", "params": {}}], product.work / "tmp.figcraft", source=library
    )
    keys = json.loads(keys_file.read_text(encoding="utf-8"))
    add_screens(product, library, listed[-1]["result"], keys, only, publish=True)


def build_linked(product: Product, owner: Product, *, only: str | None = None) -> None:
    """A file with only screens, using the owner's published file as its library (same folder)."""
    if owner.theme is not None and THEME.name != owner.theme.name:
        build_library.apply_theme(owner.theme)
    base = product.work / f"{product.name}-base.figcraft"
    add = [{"command": "library.add", "params": {"path": owner.out.as_posix()}}]
    info = execute(product, "link", add, base)[0]["result"]
    name = info["name"]
    steps = [
        {"command": "library.importVariable", "params": {"library": name, "variable": v["id"]}}
        for v in info["variables"]
    ]
    steps += [
        {"command": "library.import", "params": {"library": name, "component": c["id"]}} for c in info["components"]
    ]
    steps.append({"command": "component.list", "params": {}})
    listed = execute(product, "import", steps, base, source=base)[-1]["result"]
    keys = json.loads((owner.work / f"{owner.name}-keys.json").read_text(encoding="utf-8"))
    brand = [build_library.COLORS["tema/marca"][0]]
    prologue = (("page.rename", {"name": "Capa"}), ("design.configure", {**DESIGN_RULES, "brand": brand}))
    add_screens(product, base, listed, keys, only, publish=False, prologue=prologue)


def arguments(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--screens", action="store_true", help="reuse the library of the last build")
    parser.add_argument("--only", help="draw only the templates whose path contains this text; needs --out")
    parser.add_argument("--out", type=Path, help="write another file instead of the versioned one")
    return parser


def main() -> None:
    args = arguments(__doc__.splitlines()[0]).parse_args()
    if args.only and not args.out:
        raise SystemExit("--only draws a partial file: give it another --out")
    product = Product() if args.out is None else Product(out=args.out)
    build(product, screens_only=args.screens, only=args.only)


if __name__ == "__main__":
    main()
