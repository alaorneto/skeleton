"""Live search fields and the formatted text editor (Campos e escolhas).

Live search ("Busca ao vivo") is the field that asks the server while the person
types, like the Ctrl + K palette: the magnifier inside the field, no "Buscar"
button, results under the field, chosen with the arrows and Enter. It picks one
record or several (chips inside the field, a checkbox on each result). The list
filter ("Busca/Filtro da lista") is the same field without a floating list: the
table below is the result.

The formatted text editor is skeleton/web/markdown_widget.py (MarkdownTextarea)
with markdown_editor.js: the options bar, the two icon-only mode tabs and the
editing area.
"""

from __future__ import annotations

from components import box, comp_props, focus_ring, icon, shadow, style_layer
from figcraft_script import Ref, Script, var

FIELD_W = 400
EXAMPLES = (
    # (title, detail) of a generic record search
    ("Ana Exemplo", "Cliente · desde março de 2024"),
    ("Ana Demonstração", "Cliente · desde maio de 2025"),
    ("Anderson Fictício", "Fornecedor · desde janeiro de 2023"),
)


def checkbox(s: Script, icons, parent, on: bool) -> Ref:
    mark = box(
        s,
        parent,
        "Caixa",
        radius=4,
        main="center",
        sizing=("fixed", "fixed"),
        width=18,
        height=18,
        fill="tema/marca" if on else "base/card",
        stroke=None if on else "base/edge",
        stroke_weight=1.5,
    )
    if on:
        icon(s, icons, mark, "check", 14, "Sobre a marca")
    return mark


def live_search(s: Script, icons, parent, atoms) -> dict:
    out = {}

    # -- one result ------------------------------------------------------------------------
    def option(kind, state):
        many = kind == "Várias"

        def build(main):
            style_layer(
                s,
                main,
                fill={"Ativa": "base/wash", "Escolhida": "" if many else "tema/marca-névoa"}.get(state, ""),
            )
            if many:
                checkbox(s, icons, main, state == "Escolhida")
            texts = box(s, main, "Textos", layout="vertical", gap=0, align="min", sizing=("fill", "hug"))
            chosen = state == "Escolhida" and not many
            title = s.text(
                texts,
                "Ana Exemplo",
                "Texto/Corpo médio",
                "tema/marca-tinta" if chosen else "base/heading",
                name="Título",
                sizingH="fill",
                textAutoResize="height",
            )
            detail = s.text(
                texts,
                "Cliente · desde março de 2024",
                "Texto/Legenda",
                "base/secondary",
                name="Detalhe",
                sizingH="fill",
                textAutoResize="height",
            )
            check = icon(s, icons, main, "check", 16, "Marca tinta")
            if not chosen:
                s.set(check, visible=False)
            enter = s.instance(atoms["Tecla"], main, props={"Tecla": "Enter"})
            if state != "Ativa":
                s.set(enter, visible=False)
            return {"Título": title, "Detalhe": detail}

        return ({"Tipo": kind, "Estado": state}, build)

    out["Busca ao vivo/Opção"], _ = s.variant_set(
        parent,
        "Busca ao vivo/Opção",
        [option(k, st) for k in ("Uma", "Várias") for st in ("Padrão", "Ativa", "Escolhida")],
        columns=3,
        text_props=["Título", "Detalhe"],
        description="role=option do combobox (site.js, .combobox-option); Ativa é a do teclado "
        "(aria-activedescendant). Em Várias, a marca diz o que já está escolhido. Rótulo e detalhe "
        "(data-detail) entram por textContent.",
        **comp_props(radius=6, gap=10, pad=[6, 10, 6, 10], sizing=("fixed", "hug"), width=FIELD_W - 12),
    )

    # -- a chosen record inside the field (Várias) -----------------------------------------
    def chosen(state):
        def build(main):
            if state == "Foco":
                focus_ring(s, main)
            label = s.text(main, "Ana Exemplo", "Texto/Legenda média", "tema/marca-tinta", name="Rótulo")
            icon(s, icons, main, "close", 14, "Marca tinta", layer="Remover")
            return {"Rótulo": label}

        return ({"Estado": state}, build)

    out["Busca ao vivo/Escolhido"], _ = s.variant_set(
        parent,
        "Busca ao vivo/Escolhido",
        [chosen("Padrão"), chosen("Foco")],
        columns=2,
        text_props=["Rótulo"],
        description='Escolhido dentro do campo de várias escolhas (.combobox-chip): o "×" (aria-label '
        '"Remover …") tira; Backspace no campo vazio tira o último. Cada um é uma option selected do select.',
        **comp_props(
            fill="tema/marca-névoa",
            stroke="tema/marca-névoa-linha",
            radius=6,
            gap=4,
            pad=[0, 4, 0, 8],
            height=26,
            sizing=("hug", "fixed"),
        ),
    )

    # -- the open list ---------------------------------------------------------------------
    def panel(kind):
        def build(main):
            body = box(s, main, "Resultados", layout="vertical", gap=2, pad=6, align="min", sizing=("fill", "hug"))
            if kind in ("Uma", "Várias"):
                many = kind == "Várias"
                states = ("Escolhida", "Ativa", "Padrão") if many else ("Ativa", "Padrão", "Padrão")
                for (title, detail), state in zip(EXAMPLES, states, strict=True):
                    s.instance(
                        out["Busca ao vivo/Opção"],
                        body,
                        props={"Tipo": kind, "Estado": state, "Título": title, "Detalhe": detail},
                        sizingH="fill",
                    )
                more = box(s, body, "Mais", pad=[4, 10, 2, 10], sizing=("fill", "hug"))
                s.text(
                    more,
                    "Mais 9 resultados: continue digitando para chegar a eles.",
                    "Texto/Legenda",
                    "base/secondary",
                    name="Texto",
                )
            elif kind == "Sem resultado":
                empty = box(
                    s,
                    body,
                    "Vazio",
                    layout="vertical",
                    gap=2,
                    pad=[10, 10, 10, 10],
                    align="min",
                    sizing=("fill", "hug"),
                )
                s.text(empty, "Nada encontrado.", "Texto/Corpo médio", "base/heading", name="Título")
                s.text(
                    empty,
                    "Confira a grafia ou busque por outra parte do nome.",
                    "Texto/Legenda",
                    "base/secondary",
                    name="Dica",
                )
            else:  # Carregando
                for width in (260, 200, 230):
                    row = box(
                        s,
                        body,
                        "Linha carregando",
                        layout="vertical",
                        gap=6,
                        pad=[8, 10, 8, 10],
                        align="min",
                        sizing=("fill", "hug"),
                    )
                    s.node("rectangle", row, "Título", width=width, height=10, fill=var("base/wash"), cornerRadius=4)
                    s.node(
                        "rectangle", row, "Detalhe", width=width - 90, height=8, fill=var("base/wash"), cornerRadius=4
                    )
            foot = box(s, main, "Rodapé", gap=16, pad=[8, 12, 8, 12], sizing=("fill", "hug"), fill="base/wash")
            if kind == "Carregando":
                s.text(foot, "Buscando…", "Texto/Legenda", "base/secondary", name="Progresso")
                return
            shortcuts = [(("Esc",), "Fechar")]
            if kind in ("Uma", "Várias"):
                shortcuts = [
                    (("↑", "↓"), "Navegar"),
                    (("Enter",), "Marcar" if kind == "Várias" else "Escolher"),
                    *shortcuts,
                ]
            for keys, label in shortcuts:
                group = box(s, foot, label, gap=4)
                for i, key in enumerate(keys):
                    if i:
                        s.text(group, "ou", "Texto/Legenda", "base/secondary", name="Alternativa")
                    s.instance(atoms["Tecla"], group, props={"Tecla": key})
                s.text(group, label, "Texto/Legenda", "base/strong", name="Ação")

        return ({"Tipo": kind}, build)

    out["Busca ao vivo/Painel"], _ = s.variant_set(
        parent,
        "Busca ao vivo/Painel",
        [panel(k) for k in ("Uma", "Várias", "Sem resultado", "Carregando")],
        columns=4,
        description="role=listbox sob o campo (aria-multiselectable em Várias). As opções vêm da rota da app "
        "(live_search_response, JSON por POST com CSRF) a cada pausa de 250 ms; a contagem vai para aria-live.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=8,
            layout="vertical",
            align="min",
            clip=True,
            sizing=("fixed", "hug"),
            width=FIELD_W,
        ),
    )
    shadow(s, out["Busca ao vivo/Painel"])

    # -- the field -------------------------------------------------------------------------
    def field(kind, state):
        many = kind == "Várias"
        focused = state in ("Digitando", "Escolhendo")

        def build(main):
            label = s.text(main, "Cliente" if not many else "Participantes", "Texto/Rótulo", "base/body", name="Rótulo")
            control = box(
                s,
                main,
                "Controle",
                fill="base/card",
                stroke="tema/foco" if focused else ("estado/falha/sólido" if state == "Erro" else "base/edge"),
                stroke_weight=2 if focused else 1,
                radius=8,
                gap=6,
                crossGap=6,
                wrap=many,
                pad=([8, 12, 8, 12] if state in ("Escolhidos", "Escolhendo") else [10, 12, 10, 12])
                if many
                else [0, 12, 0, 12],
                sizing=("fixed", "hug") if many else ("fill", "fixed"),
                width=FIELD_W,
                height=40,
            )
            if focused:
                focus_ring(s, control)
            icon(s, icons, control, "search", 16, "Secundário", layer="Lupa")
            if many and state in ("Escolhidos", "Escolhendo"):
                for name in ("Ana Exemplo", "Bruno Demonstração"):
                    s.instance(out["Busca ao vivo/Escolhido"], control, props={"Rótulo": name})
            term_text, ink = {
                "Vazio": ("Digite o nome, o código ou o email", "base/secondary"),
                "Digitando": ("an", "base/body"),
                "Escolhido": ("Ana Exemplo", "base/body"),
                "Erro": ("Digite o nome, o código ou o email", "base/secondary"),
                "Escolhidos": ("Adicionar outro", "base/secondary"),
                "Escolhendo": ("an", "base/body"),
            }[state]
            term = s.text(control, term_text, "Texto/Corpo", ink, name="Termo", textAutoResize="height")
            s.set(term, sizingH="fill") if not many else s.set(term, width=120)
            clear = icon(s, icons, control, "close", 16, "Secundário", layer="Limpar")
            if state in ("Vazio", "Erro", "Escolhidos"):
                s.set(clear, visible=False)
            if state in ("Digitando", "Escolhendo"):
                s.instance(
                    out["Busca ao vivo/Painel"], main, props={"Tipo": "Várias" if many else "Uma"}, sizingH="fill"
                )
            if state == "Erro":
                row = box(s, main, "Erro", gap=6, sizing=("fill", "hug"))
                icon(s, icons, row, "error", 16, "Falha")
                helper = s.text(
                    row,
                    "Escolha um cliente da lista.",
                    "Texto/Legenda",
                    "estado/falha/texto",
                    name="Ajuda",
                    sizingH="fill",
                    textAutoResize="height",
                )
                return {"Rótulo": label, "Ajuda": helper}
            helper = s.text(
                main,
                "Digite duas letras para ver os resultados." if not many else "Escolha quantos precisar.",
                "Texto/Legenda",
                "base/secondary",
                name="Ajuda",
                sizingH="fill",
                textAutoResize="height",
            )
            return {"Rótulo": label, "Ajuda": helper}

        return ({"Tipo": kind, "Estado": state}, build)

    variants = [field("Uma", st) for st in ("Vazio", "Digitando", "Escolhido", "Erro")]
    variants += [field("Várias", st) for st in ("Vazio", "Escolhidos", "Escolhendo")]
    out["Busca ao vivo"], _ = s.variant_set(
        parent,
        "Busca ao vivo",
        variants,
        columns=4,
        text_props=["Rótulo", "Ajuda"],
        description="skeleton.web.form_widgets.LiveSearch / LiveSearchMultiple (data-combobox-source, site.js): "
        "a lupa dentro do campo, sem botão Buscar; resultados do servidor enquanto se digita (POST com CSRF, "
        "nunca na URL). Sem script: o select com a escolha atual e as sugestões.",
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=FIELD_W),
    )

    # -- the list filter: the table below is the result -----------------------------------
    def list_filter(state):
        def build(main):
            control = box(
                s,
                main,
                "Controle",
                fill="base/card",
                stroke="base/edge",
                radius=8,
                gap=8,
                pad=[0, 10, 0, 12],
                sizing=("fixed", "fixed"),
                width=320,
                height=36,
            )
            icon(s, icons, control, "search", 16, "Secundário", layer="Lupa")
            term = s.text(
                control,
                "Buscar clientes" if state == "Vazio" else "ana",
                "Texto/Corpo",
                "base/secondary" if state == "Vazio" else "base/body",
                name="Termo",
                sizingH="fill",
                textAutoResize="height",
            )
            clear = icon(s, icons, control, "close", 16, "Secundário", layer="Limpar")
            count = s.text(main, "12 de 240", "Texto/Legenda", "base/secondary", name="Contagem")
            if state == "Vazio":
                s.set([clear, count], visible=False)
            return {"Termo": term, "Contagem": count}

        return ({"Estado": state}, build)

    out["Filtro da lista"], _ = s.variant_set(
        parent,
        "Busca/Filtro da lista",
        [list_filter("Vazio"), list_filter("Filtrando")],
        columns=2,
        text_props=["Termo", "Contagem"],
        description="components/search-field.html com data-live-search no form: a mesma lupa sem lista "
        "flutuante; a região abaixo é trocada a cada pausa (a página da mesma view, por POST) e o status vai "
        "para aria-live. Sem script, Enter envia.",
        **comp_props(gap=12, sizing=("hug", "hug")),
    )
    return out


TOOL_GROUPS = (
    ("format-bold", "format-italic", "format-underline", "format-strike"),
    ("format-code", "format-heading"),
    ("format-list-bullet", "format-list-number", "format-quote"),
    ("format-link",),
)
BASIC_GROUPS = (("format-bold", "format-italic"), ("format-list-bullet", "format-list-number"), ("format-link",))
# A field with the image feature (#1374): "Imagem" sits next to "Link".
IMAGE_GROUPS = (*TOOL_GROUPS[:-1], ("format-link", "format-image"))
# The image states of the editor (#1374, #1375): the marker in the text while an image is
# reduced or sent, the image once inserted, and the server's refusal under the field. "Na margem"
# is the header or the footer of a document template (#1392): its images print at the logo's height.
IMAGE_STATES = ("Reduzindo", "Enviando", "Com imagem", "Erro de envio", "Na margem")


def markdown_editor(s: Script, icons, parent, atoms) -> dict:
    out = {}

    def editor(features, state):
        def build(main):
            margin = state == "Na margem"
            label = s.text(main, "Rodapé" if margin else "Observações", "Texto/Rótulo", "base/body", name="Rótulo")
            control = box(
                s,
                main,
                "Controle",
                fill="base/card",
                stroke={"Foco": "tema/foco", "Erro": "estado/falha/sólido"}.get(state, "base/edge"),
                stroke_weight=2 if state == "Foco" else 1,
                radius=8,
                layout="vertical",
                align="min",
                clip=True,
                sizing=("fill", "hug"),
            )
            if state == "Foco":
                focus_ring(s, control)
            bar = box(
                s,
                control,
                "Barra de opções",
                gap=2,
                pad=[4, 4, 4, 6],
                sizing=("fill", "hug"),
                fill="base/wash",
                stroke="base/line",
                strokeBottomWeight=1,
                strokeTopWeight=0,
                strokeLeftWeight=0,
                strokeRightWeight=0,
            )
            groups = {"Todos": TOOL_GROUPS, "Básicos": BASIC_GROUPS, "Com imagens": IMAGE_GROUPS}[features]
            for index, group in enumerate(groups):
                if index:
                    s.node("rectangle", bar, "Divisória", width=1, height=18, fill=var("base/line"))
                for name in group:
                    button = box(
                        s,
                        bar,
                        name,
                        radius=6,
                        main="center",
                        sizing=("fixed", "fixed"),
                        width=30,
                        height=30,
                        fill="base/card" if name == "format-bold" and state == "Foco" else None,
                    )
                    icon(
                        s,
                        icons,
                        button,
                        name,
                        16,
                        "Corpo" if name == "format-bold" and state == "Foco" else "Secundário",
                    )
            s.frame(bar, "Espaço", sizingH="fill", height=1)
            tabs = box(s, bar, "Modos", gap=2, radius=6, pad=2, fill="base/line")
            for name, active in (("eye", True), ("format-markdown", False)):
                tab = box(
                    s,
                    tabs,
                    "Visual" if name == "eye" else "Markdown",
                    radius=4,
                    main="center",
                    sizing=("fixed", "fixed"),
                    width=28,
                    height=26,
                    fill="base/card" if active else None,
                )
                icon(s, icons, tab, name, 16, "Corpo" if active else "Secundário")
            area = box(
                s, control, "Área", layout="vertical", gap=6, pad=[10, 12, 12, 12], align="min", sizing=("fill", "hug")
            )
            para = s.text(
                area,
                "Emitido por {organizacao} em {data}." if margin else "Prefere contato por mensagem depois das 18 h.",
                "Texto/Corpo",
                "base/body",
                name="Parágrafo",
                sizingH="fill",
                textAutoResize="height",
            )
            items = box(s, area, "Lista", layout="vertical", gap=4, align="min", sizing=("fill", "hug"))
            first = s.text(
                items,
                "•  Confirmar o retorno dois dias antes",
                "Texto/Corpo",
                "base/body",
                name="Item 1",
                sizingH="fill",
                textAutoResize="height",
            )
            second = s.text(
                items,
                "•  Enviar o recibo por email",
                "Texto/Corpo",
                "base/body",
                name="Item 2",
                sizingH="fill",
                textAutoResize="height",
            )
            shown = {"Texto": para, "Item 1": first, "Item 2": second, "Mostrar lista": items}
            if state in ("Reduzindo", "Enviando"):
                # The marker sits at the cursor; typing elsewhere never moves it (#1374).
                marker = box(
                    s,
                    area,
                    "Marcador da imagem",
                    gap=6,
                    pad=[4, 8, 4, 8],
                    radius=6,
                    fill="base/wash",
                    stroke="base/line",
                )
                icon(s, icons, marker, "arrow-up-tray" if state == "Enviando" else "format-image", 16, "Secundário")
                shown["Andamento"] = s.text(
                    marker,
                    "Enviando imagem…" if state == "Enviando" else "Reduzindo imagem…",
                    "Texto/Legenda",
                    "base/secondary",
                    name="Andamento",
                )
            elif margin:
                # A seal or a signature of the template: as tall as the logo in the PDF (#1392).
                picture = box(
                    s,
                    area,
                    "Imagem",
                    radius=4,
                    main="center",
                    sizing=("fixed", "fixed"),
                    width=120,
                    height=40,
                    fill="tema/marca-névoa",
                    stroke="base/line",
                )
                icon(s, icons, picture, "format-image", 16, "Secundário")
            elif state == "Com imagem":
                picture = box(
                    s,
                    area,
                    "Imagem",
                    radius=4,
                    main="center",
                    sizing=("fixed", "fixed"),
                    width=320,
                    height=160,
                    fill="tema/marca-névoa",
                    stroke="tema/marca",
                    stroke_weight=2,
                )
                icon(s, icons, picture, "format-image", 24, "Secundário")
            if state == "Erro de envio":
                row = box(s, main, "Erro", gap=6, sizing=("fill", "hug"))
                icon(s, icons, row, "error", 16, "Falha")
                helper = s.text(
                    row,
                    "A imagem excede o limite de 10 MB.",
                    "Texto/Legenda",
                    "estado/falha/texto",
                    name="Ajuda",
                    sizingH="fill",
                    textAutoResize="height",
                )
                return {"Rótulo": label, "Ajuda": helper, **shown}
            if state == "Erro":
                row = box(s, main, "Erro", gap=6, sizing=("fill", "hug"))
                icon(s, icons, row, "error", 16, "Falha")
                helper = s.text(
                    row,
                    "Escreva até 2.000 caracteres.",
                    "Texto/Legenda",
                    "estado/falha/texto",
                    name="Ajuda",
                    sizingH="fill",
                    textAutoResize="height",
                )
                return {"Rótulo": label, "Ajuda": helper, **shown}
            helper = s.text(
                main,
                "Repetido em todas as páginas. As imagens saem com a altura do logo."
                if margin
                else "Visível só para a equipe.",
                "Texto/Legenda",
                "base/secondary",
                name="Ajuda",
                sizingH="fill",
                textAutoResize="height",
            )
            return {"Rótulo": label, "Ajuda": helper, **shown}

        return ({"Recursos": features, "Estado": state}, build)

    out["Editor de texto"], _ = s.variant_set(
        parent,
        "Editor de texto formatado",
        [editor("Todos", st) for st in ("Padrão", "Foco", "Erro")]
        + [editor("Básicos", "Padrão")]
        + [editor("Com imagens", st) for st in IMAGE_STATES],
        columns=2,  # 560 px each: four would pass the 1760 px of the section
        text_props=["Rótulo", "Ajuda", "Texto", "Item 1", "Item 2"],
        bool_props={"Mostrar lista": True},
        description="skeleton.web.markdown_widget.MarkdownTextarea (markdown_editor.js): barra só com os recursos "
        "do campo, abas de modo só com ícone (Visual, Markdown). Grava só Markdown; o HTML vem de render_html "
        "no servidor. Sem script, o textarea. Com imagens (#1374): botão Imagem, colar e soltar no cursor, "
        "marcador Reduzindo/Enviando imagem… anunciado por aria-live, recusa do servidor sob o campo. "
        "Na margem (#1392): cabeçalho ou rodapé de um template de documento, imagem na altura do logo.",
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=560),
    )

    def alt_dialog(main):
        title = s.text(
            main, "Imagem", "Título/Bloco", "base/heading", name="Título", sizingH="fill", textAutoResize="height"
        )
        s.instance(
            atoms["Campo de texto"],
            main,
            sizingH="fill",
            props={
                "Rótulo": "Texto alternativo",
                "Valor": "Gráfico de atendimentos",
                "Estado": "Preenchido",
                "Ajuda": "Descreva a imagem para quem não a vê.",
            },
        )
        row = box(s, main, "Ações", gap=12, main="max", sizing=("fill", "hug"))
        for label, kind, ic in (
            ("Remover imagem", "Perigo contorno", "trash"),
            ("Cancelar", "Secundário", "close"),
            ("Aplicar", "Primário", "check"),
        ):
            s.instance(
                atoms["Botão"], row, props={"Tipo": kind, "Rótulo": label, "Mostrar ícone": True, "Ícone": icons[ic]}
            )
        return {"Título": title}

    out["Diálogo da imagem"] = s.single(
        parent,
        "Editor de texto formatado/Diálogo da imagem",
        alt_dialog,
        text_props=["Título"],
        description="O texto alternativo de uma imagem do texto (#1374): abre com a imagem selecionada e o botão "
        "Imagem; prende o foco como o diálogo do link. Padrão: o nome do arquivo sem a extensão.",
        **comp_props(
            fill="base/card",
            stroke="base/line",
            radius=12,
            layout="vertical",
            gap=16,
            pad=24,
            align="min",
            sizing=("fixed", "hug"),
            width=520,
        ),
    )
    shadow(s, out["Diálogo da imagem"])
    return out
