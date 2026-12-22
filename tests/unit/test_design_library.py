"""Check the actual FigCraft instances and layout after publication (#1354)."""

from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZipFile

import pytest


@pytest.fixture(scope="module")
def document():
    library = Path(__file__).resolve().parents[2] / "design" / "skeleton.figcraft"
    with ZipFile(library) as archive:
        return json.loads(archive.read("document.json"))


@pytest.fixture(scope="module")
def nodes(document):
    return {int(k): v for k, v in document["nodes"].items()}


def _master(nodes, name):
    return next(
        n
        for n in nodes.values()
        if n.get("name") == name and not n.get("mirror") and n["type"] in {"component", "componentSet", "page"}
    )


def _children(nodes, node):
    return [nodes[i] for i in node.get("children", [])]


def _tree(nodes, node):
    yield node
    for child in _children(nodes, node):
        yield from _tree(nodes, child)


def _resolved(nodes, node):
    """FigCraft saves only the overrides on mirrors of nested instances."""
    result = node.copy()
    while "source" in node:
        node = nodes[node["source"]]
        result = node | result
    return result


def test_native_component_links(document, nodes):
    assert document["next_id"] > max(nodes)
    for node in nodes.values():
        for child in _children(nodes, node):
            assert child["parent"] == node["id"]
        if "source" in node:
            assert node["source"] in nodes
        kind = node.get("kind", {})
        if kind.get("type") == "instance":
            assert nodes[kind["component"]]["type"] == "component"


def test_rail_and_brand_share_width_and_origin(nodes):
    brand = _master(nodes, "Casco/Marca")
    for rail in _children(nodes, _master(nodes, "Casco/Trilho")):
        assert rail["width"] == brand["width"] == 256
        assert rail["bound"]["width"] == brand["bound"]["width"]
        logo = _children(nodes, rail)[0]
        assert logo["source"] == brand["id"]
        assert logo["transform"][-2:] == [0, 0]


def test_theme_buttons_and_selector_spacing(nodes, document):
    for variant in _children(nodes, _master(nodes, "Preferências/Tema")):
        options = _children(nodes, variant)
        assert [n["name"] for n in options] == ["Claro", "Escuro", "Sistema"]
        for i, n in enumerate(options):
            assert (n["width"], n["height"]) == (88, 60)
            assert n["transform"][-2:] == [4 + i * 92, 4]
            assert n["layout"]["main_align"] == n["layout"]["cross_align"] == "center"
    space = next(v for v in document["variables"]["variables"] if v["name"] == "espaço/16")
    for variant in _children(nodes, _master(nodes, "Lista de escolha")):
        control = next(n for n in _children(nodes, variant) if n.get("name") == "Controle")
        assert control["layout"]["padding"][1] == 16
        assert control["bound"]["paddingRight"] == space["id"]


def test_keycaps_and_combinations(nodes):
    for name, height in (("Atalho/Tecla compacta", 20), ("Atalho/Tecla", 26)):
        cap = _master(nodes, name)
        assert cap["height"] == height
        assert cap["layout"]["padding"][2] == 2
    for name in ("Busca/Cabeçalho", "Aviso desfazer"):
        group = _master(nodes, name)
        for component in _children(nodes, group) if group["type"] == "componentSet" else [group]:
            assert any(n.get("characters") == "+" for n in _tree(nodes, component))


def test_scenes_in_both_modes_and_popup_origin(document, nodes):
    scenes = _children(nodes, _master(nodes, "Interações"))
    colors = next(c for c in document["variables"]["collections"] if c["name"] == "Cores")
    modes = {m["name"]: m["id"] for m in colors["modes"]}
    review = (Path(__file__).resolve().parents[2] / "design/revisao-ui.md").read_text(encoding="utf-8")
    section = review.split("## Interações na biblioteca revisada")[1].split("## Acervo")[0]
    examples = [line.split("|")[1].strip() for line in section.splitlines() if line.startswith("| ")][1:]
    expected = {f"{name} · {mode}" for name in examples for mode in ("Claro", "Escuro")}
    assert len(scenes) == len(expected) > 0
    assert {frame["name"] for frame in scenes} == expected
    for scene in scenes:
        mode = scene["name"].rsplit(" · ", 1)[1]
        assert scene["var_modes"][colors["id"]] == modes[mode]
        if scene["name"].startswith("Referência · "):
            panel = _children(nodes, scene)[0]
            assert panel.get("transform", [0, 0])[-2:] == [0, 0]


def _goes_back(label):
    """ "Voltar" and "Voltar para/ao/à …" leave the screen; "Voltar o agente para 3.0.0" is an action on it."""
    return label == "Voltar" or label.startswith(("Voltar para", "Voltar ao", "Voltar à"))


def test_back_navigation_includes_breadcrumbs(nodes):
    crumbs = {_master(nodes, name)["id"] for name in ("Navegação/Trilha", "Navegação/Trilha curta")}
    entrance = _master(nodes, "Casco/Cabeçalho público")["id"]
    for page in nodes.values():
        # The sheet of screen blocks is a catalogue, not a screen: its settings rail goes back on its own.
        if page.get("type") != "page" or page["name"] == "Blocos de tela":
            continue
        for frame in _children(nodes, page):
            parts = list(_tree(nodes, frame))
            if any(n.get("source") == entrance for n in parts):
                continue  # an entrance, setup or portal page has no level above it
            if any(_goes_back(str(n.get("kind", {}).get("props", {}).get("Rótulo", ""))) for n in parts):
                assert any(n.get("source") in crumbs for n in parts), frame["name"]


@pytest.mark.parametrize("name", ["Campo de texto", "Área de texto"])
def test_focused_text_field_has_one_outline(nodes, name):
    variants = _children(nodes, _master(nodes, name))
    focused = next(n for n in variants if n["name"] == "Estado=Foco")
    control = next(n for n in _children(nodes, focused) if n.get("name") == "Controle")
    assert len(control["strokes"]) == 1
    assert control["stroke"]["weight"] == 2
    assert control["stroke"]["align"] == "inside"
    assert not control.get("effects")


@pytest.mark.parametrize("mode", ["Claro", "Escuro"])
def test_registration_arrow_in_rendered_layout(nodes, mode):
    scenes = {n["name"]: n for n in _children(nodes, _master(nodes, "Interações"))}
    for name in ("Cadastro", "Cadastro com erro", "Escolha de armazenamento", "Cadastro no celular"):
        frame = scenes[f"{name} · {mode}"]
        (selector,) = [
            n
            for n in _tree(nodes, frame)
            if _resolved(nodes, n).get("kind", {}).get("props", {}).get("Rótulo") == "Local de armazenamento (opcional)"
        ]
        control = next(
            _resolved(nodes, n) for n in _children(nodes, selector) if _resolved(nodes, n).get("name") == "Controle"
        )
        arrow = _resolved(nodes, _children(nodes, control)[-1])
        assert arrow["name"] == "Ícone"
        border = control.get("stroke", {}).get("weight", 1)
        assert control["width"] - border - arrow["transform"][-2] - arrow["width"] == 16, frame["name"]


@pytest.mark.parametrize("mode", ["Claro", "Escuro"])
def test_context_and_list_states(nodes, mode):
    scenes = {n["name"]: n for n in _children(nodes, _master(nodes, "Interações"))}
    for title, context, component, state in (
        ("Primeiro uso", "Plataforma", "Tabela", "Conteúdo=Vazia"),
        ("Busca sem resultados", "Plataforma", "Tabela", "Conteúdo=Sem resultados"),
        ("Painel de menu", "Organização", "Menu/Painel", "Contexto=Lista"),
        ("Cadastro", "Plataforma", "Formulário/Cadastro de organização", "Estado=Preenchido"),
    ):
        frame = scenes[f"{title} · {mode}"]
        variants = {
            n.get("name"): nodes[n["source"]].get("name")
            for n in _tree(nodes, frame)
            if n.get("kind", {}).get("type") == "instance"
        }
        assert variants["Casco/Trilho"].startswith(f"Contexto={context},")
        assert variants[component] == state
