"""Small builder for FigCraft run scripts (`figcraft-cli run`).

Every call appends one command to a single `command.batch`, so later steps can
refer to earlier results with `{"$ref": name}`. Names are generated; the
builder keeps them so components, variants and instances can be wired after
they exist. Only the Python standard library is used.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterable
from pathlib import Path

FONT = "IBM Plex Sans"
MONO = "IBM Plex Mono"
TEXT_OVERRIDES = (
    "fontSize",
    "lineHeight",
    "fontWeight",
    "letterSpacing",
    "fontFamily",
    "textDecoration",
    "features",
    "textAutoResize",
)


class Ref(dict):
    """A `$ref` to a step result, usable directly as a command parameter."""

    def __init__(self, name: str):
        super().__init__({"$ref": name})
        self.name = name
        # An icon instance sits in a fixed frame that keeps its size when the
        # icon is swapped; visibility and size belong to that frame.
        self.wrapper: Ref | None = None


def var(name: str) -> dict:
    return {"$var": name}


# Spacing and radii that match a token are bound to it (collection Medidas).
SPACE_TOKENS = {v: f"espaço/{v}" for v in (2, 4, 6, 8, 12, 16, 24, 32, 48)}
RADIUS_TOKENS = {6: "raio/marcador", 8: "raio/controle", 12: "raio/cartão", 999: "raio/pílula"}
PADDING_SIDES = ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft")


class Script:
    def __init__(self) -> None:
        self.steps: list[dict] = []
        self._count = 0

    # -- raw commands -------------------------------------------------
    def cmd(self, command: str, params: dict | None = None, *, keep: bool = False) -> Ref | None:
        step: dict = {"command": command, "params": params or {}}
        ref = None
        if keep:
            self._count += 1
            name = f"s{self._count}"
            step["as"] = name
            ref = Ref(name)
        self.steps.append(step)
        return ref

    # -- layers -------------------------------------------------------
    def node(self, kind: str, parent: Ref | None = None, name: str | None = None, **props) -> Ref:
        params: dict = {"type": kind, "select": False}
        if parent is not None:
            params["parent"] = parent
        if name:
            params["name"] = name
        for key in ("x", "y", "width", "height", "text", "path"):
            if key in props:
                params[key] = props.pop(key)
        if props:
            params["props"] = props
        ref = self.cmd("node.create", params, keep=True)
        if kind in ("frame", "component", "rectangle"):
            self._bind_measures(ref, props)
        return ref

    def _bind_measures(self, ref: Ref, props: dict) -> None:
        gap = props.get("gap")
        if props.get("layout") and gap in SPACE_TOKENS:
            self.bind(ref, "gap", SPACE_TOKENS[gap])
        if props.get("layout") and props.get("crossGap") in SPACE_TOKENS:
            self.bind(ref, "crossGap", SPACE_TOKENS[props["crossGap"]])
        pad = props.get("padding")
        if props.get("layout") and pad is not None:
            sides = pad if isinstance(pad, list) else [pad] * 4
            for field, value in zip(PADDING_SIDES, sides, strict=False):
                if value in SPACE_TOKENS:
                    self.bind(ref, field, SPACE_TOKENS[value])
        radius = props.get("cornerRadius")
        if radius in RADIUS_TOKENS:
            self.bind(ref, "cornerRadius", RADIUS_TOKENS[radius])

    def frame(self, parent: Ref | None, name: str, **props) -> Ref:
        props.setdefault("fill", "none")
        return self.node("frame", parent, name, **props)

    def component(self, parent: Ref | None, name: str, description: str = "", **props) -> Ref:
        props.setdefault("fill", "none")
        if description:
            props["description"] = description
        return self.node("component", parent, name, **props)

    def text(
        self,
        parent: Ref | None,
        chars: str,
        style: str = "Texto/Corpo",
        color: str | None = "base/body",
        name: str | None = None,
        **props,
    ) -> Ref:
        if color:
            props["fill"] = var(color)
        # Overrides of the text style go after it, or applying the style undoes them.
        # Also re-apply textAutoResize after style.apply so FigCraft re-measures with
        # the applied font size and weight instead of clipping the last character.
        after = {k: props.pop(k) for k in TEXT_OVERRIDES if k in props}
        if "textAutoResize" not in after and "width" not in props and props.get("sizingH") != "fill":
            after["textAutoResize"] = "widthAndHeight"
        ref = self.node("text", parent, name or chars[:40], text=chars, **props)
        self.cmd("style.apply", {"ids": [ref], "style": style})
        if after:
            self.set(ref, **after)
        return ref

    def vector(self, parent: Ref, path: str, name: str = "Traço", **props) -> Ref:
        return self.node("vector", parent, name, path=path, **props)

    def instance(
        self,
        component: Ref,
        parent: Ref | None = None,
        name: str | None = None,
        props: dict | None = None,
        size: tuple[float, float] | None = None,
        modes: dict | None = None,
        **layer,
    ) -> Ref:
        params: dict = {"component": component}
        if parent is not None:
            params["parent"] = parent
        ref = self.cmd("instance.create", params, keep=True)
        if props:
            self.cmd("instance.setProperties", {"ids": [ref], "properties": props})
        if size:
            layer["width"], layer["height"] = size
        if name:
            layer["name"] = name
        if layer:
            self.set(ref, **layer)
        for collection, mode in (modes or {}).items():
            self.cmd("variable.setMode", {"ids": [ref], "collection": collection, "mode": mode})
        return ref

    def set(self, ref: Ref | Iterable[Ref], **props) -> None:
        refs = [ref] if isinstance(ref, Ref) else list(ref)
        ids = [r.wrapper if isinstance(r, Ref) and r.wrapper is not None else r for r in refs]
        self.cmd("node.set", {"ids": ids, "props": props})

    def bind(self, ref: Ref, field: str, variable: str) -> None:
        self.cmd("variable.bind", {"ids": [ref], "field": field, "variable": variable})

    def mode(self, ref: Ref, collection: str, mode: str) -> None:
        self.cmd("variable.setMode", {"ids": [ref], "collection": collection, "mode": mode})

    # -- components ---------------------------------------------------
    def variant_set(
        self,
        parent: Ref,
        name: str,
        variants: list[tuple[dict, Callable[[Ref], dict]]],
        description: str = "",
        columns: int | None = None,
        text_props: Iterable[str] = (),
        bool_props: dict[str, bool] | None = None,
        swap_props: Iterable[str] = (),
        **component_props,
    ) -> tuple[Ref, dict[str, Ref]]:
        """Build one component per variant and combine them.

        Each builder receives the variant component and returns a mapping
        from a property name to the layer it controls; every variant must
        return the same keys for the properties it shares.
        """
        mains: list[Ref] = []
        layers: list[dict] = []
        keyed: dict[str, Ref] = {}
        for values, build in variants:
            label = ", ".join(f"{k}={v}" for k, v in values.items())
            main = self.component(parent, label, **dict(component_props))
            mains.append(main)
            layers.append(build(main) or {})
            keyed[label] = main
        group = self.cmd("component.combineVariants", {"ids": mains}, keep=True)
        extra: dict = {"name": name}
        if description:
            extra["description"] = description
        if columns:
            extra.update(
                layout="grid",
                gridColumns=columns,
                gap=16,
                crossGap=16,
                padding=20,
                sizingH="hug",
                sizingV="hug",
            )
        extra["cornerRadius"] = 8
        self.set(group, **extra)
        self.bind(group, "cornerRadius", "raio/controle")
        if columns:
            self.bind_layout(group, gap=16, padding=20)
        self._wire_properties(group, layers, text_props, bool_props or {}, swap_props)
        return group, keyed

    def bind_layout(self, ref: Ref, gap=None, padding=None) -> None:
        """Bind a layout's gap and padding set by node.set to the spacing tokens they match."""
        if gap in SPACE_TOKENS:
            self.bind(ref, "gap", SPACE_TOKENS[gap])
            self.bind(ref, "crossGap", SPACE_TOKENS[gap])
        if padding in SPACE_TOKENS:
            for field in PADDING_SIDES:
                self.bind(ref, field, SPACE_TOKENS[padding])

    def single(
        self,
        parent: Ref,
        name: str,
        build: Callable[[Ref], dict],
        description: str = "",
        text_props: Iterable[str] = (),
        bool_props: dict[str, bool] | None = None,
        swap_props: Iterable[str] = (),
        **component_props,
    ) -> Ref:
        main = self.component(parent, name, description, **component_props)
        layers = build(main) or {}
        self._wire_properties(main, [layers], text_props, bool_props or {}, swap_props)
        return main

    def _wire_properties(self, owner, layers, text_props, bool_props, swap_props):
        for prop in text_props:
            self._add_property(owner, layers, prop, "text", None, "characters")
        for prop, default in bool_props.items():
            self._add_property(owner, layers, prop, "boolean", default, "visible")
        for prop in swap_props:
            self._add_property(owner, layers, prop, "instanceSwap", None, "mainComponent")

    def _add_property(self, owner, layers, prop, kind, default, field):
        holders = [layer[prop] for layer in layers if prop in layer]
        if field == "visible":
            holders = [h.wrapper if isinstance(h, Ref) and h.wrapper is not None else h for h in holders]
        if not holders:
            raise ValueError(f"property {prop!r} has no layer")
        params = {"id": owner, "name": prop, "type": kind, "layer": holders[0]}
        if default is not None:
            params["default"] = default
        self.cmd("component.addProperty", params)
        for layer in holders[1:]:
            self.cmd("component.bindProperty", {"layer": layer, "property": prop, "field": field})

    # -- output -------------------------------------------------------
    def dump(self, path: Path, prologue: list[dict] | None = None) -> None:
        script = list(prologue or [])
        script.append({"command": "command.batch", "params": {"label": "Gerar", "commands": self.steps}})
        path.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")


def run(script: Path, out: Path, source: Path | None = None) -> str:
    import shutil

    exe = shutil.which("figcraft-cli") or r"C:\Program Files\ArtCraft\FigCraft\figcraft-cli.exe"
    args = [exe, "run", str(script), "--out", str(out)]
    if source is not None:
        args[3:3] = ["--in", str(source)]
        if source.resolve() == out.resolve():
            args.append("--in-place")
    done = subprocess.run(args, capture_output=True, text=True, encoding="utf-8")  # noqa: S603 - figcraft-cli com argv fixo
    if done.returncode != 0:
        raise SystemExit(done.stdout[-4000:] + done.stderr[-4000:])
    return done.stdout
