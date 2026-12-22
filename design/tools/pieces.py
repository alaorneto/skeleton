"""Shared pieces proposed for the Skeleton library: every block a screen repeats, as one component.

A piece whose content varies has a slot (the instance takes any other component there), so a screen
is only instances. Names follow the library; `lib` gets one entry per piece.
"""

from __future__ import annotations

from components import box, comp_props, icon, shadow
from figcraft_script import var

BOTTOM = {"strokeBottomWeight": 1, "strokeTopWeight": 0, "strokeLeftWeight": 0, "strokeRightWeight": 0}
TOP = {"strokeTopWeight": 1, "strokeBottomWeight": 0, "strokeLeftWeight": 0, "strokeRightWeight": 0}
W = 1120
FILLTXT = {"sizingH": "fill", "textAutoResize": "height"}


def slot(s, parent, name, **kw):
    ref = box(s, parent, name, **kw)
    s.cmd("component.makeSlot", {"id": ref, "name": name})
    return ref


def card(**kw):
    base = dict(fill="base/card", stroke="base/line", radius=12, layout="vertical", align="min")
    base.update(kw)
    return comp_props(**base)


def shared_pieces(s, lib, icons, parent):
    def add(key, name, build, desc, text=(), flags=None, swap=(), elevation=False, **props):
        lib[key] = s.single(parent, name, build, desc, text_props=text, bool_props=flags, swap_props=swap, **props)
        if elevation:
            shadow(s, lib[key], "Sombra/Cartão")

    # -- page structure ---------------------------------------------------------------
    def page_head(main):
        left = box(s, main, "Títulos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
        row = box(s, left, "Linha do título", gap=12, sizing=("fill", "hug"))
        title = s.text(row, "Título da tela", "Título/Página", "base/heading", name="Título")
        status = slot(s, row, "Situação", gap=8)
        desc = s.text(
            left,
            "Uma frase que diz para que serve a tela.",
            "Texto/Descrição",
            "base/secondary",
            name="Descrição",
            **FILLTXT,
        )
        acts = slot(s, main, "Ações", gap=12)
        return {
            "Título": title,
            "Descrição": desc,
            "Mostrar situação": status,
            "Mostrar descrição": desc,
            "Mostrar ações": acts,
        }

    add(
        "Cabeçalho de tela",
        "Página/Cabeçalho de tela",
        page_head,
        "Título, situação ao lado, uma frase e a barra de ações à direita: até 2 secundárias, a primária por último. "
        "Substitui Cabeçalho de página e Cabeçalho do registro.",
        ("Título", "Descrição"),
        {"Mostrar situação": True, "Mostrar descrição": True, "Mostrar ações": True},
        **comp_props(gap=24, align="min", sizing=("fixed", "hug"), width=W),
    )

    def page_head_mobile(main):
        t = s.text(main, "Título da tela", "Título/Página celular", "base/heading", name="Título", **FILLTXT)
        st = slot(s, main, "Situação", gap=8)
        d = s.text(main, "Uma frase de apoio.", "Texto/Corpo", "base/secondary", name="Descrição", **FILLTXT)
        return {"Título": t, "Descrição": d, "Mostrar situação": st, "Mostrar descrição": d}

    add(
        "Cabeçalho de tela móvel",
        "Página/Cabeçalho de tela no celular",
        page_head_mobile,
        "No celular o título quebra linha, a situação desce e a ação primária ocupa a largura toda.",
        ("Título", "Descrição"),
        {"Mostrar situação": True, "Mostrar descrição": True},
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=343),
    )

    def section_head(main):
        t = s.text(main, "Título da seção", "Título/Seção", "base/heading", name="Título", **FILLTXT)
        a = slot(s, main, "Ação", gap=8)
        return {"Título": t, "Mostrar ação": a}

    add(
        "Cabeçalho de seção",
        "Página/Cabeçalho de seção",
        section_head,
        "section-heading: título de um bloco fora do cartão (tabelas) e, à direita, a ação só daquele bloco.",
        ("Título",),
        {"Mostrar ação": True},
        **comp_props(gap=12, sizing=("fixed", "hug"), width=W),
    )

    add(
        "Faixa de abas",
        "Página/Faixa de abas",
        lambda m: slot(s, m, "Abas", gap=4) and {},
        "tabs (nível 1): telas irmãs da área; aceita qualquer número de Aba.",
        **comp_props(stroke="base/line", sizing=("fixed", "hug"), width=W, **BOTTOM),
    )
    add(
        "Faixa segmentada",
        "Página/Faixa segmentada",
        lambda m: slot(s, m, "Opções", gap=2) and {},
        "segmented (nível 2): visões da mesma aba.",
        **comp_props(fill="base/wash", radius=8, pad=4),
    )

    def steps(main):
        slot(s, main, "Etapas", gap=20, sizing=("fill", "hug"), wrap=True, crossGap=8)
        return {"Progresso": s.text(main, "Etapa 1 de 3", "Texto/Apoio", "base/secondary", name="Progresso")}

    add(
        "Faixa de etapas",
        "Página/Faixa de etapas",
        steps,
        "flow-steps com qualquer número de etapas. Substitui Etapas.",
        ("Progresso",),
        **card(layout="horizontal", align="center", gap=16, pad=[12, 20, 12, 20], sizing=("fixed", "hug"), width=W),
    )

    def filters(main):
        search = box(
            s,
            main,
            "Busca",
            fill="base/card",
            stroke="base/edge",
            radius=8,
            gap=8,
            pad=[0, 12, 0, 12],
            sizing=("fixed", "fixed"),
            width=320,
            height=36,
        )
        icon(s, icons, search, "search", 16, "Secundário")
        term = s.text(search, "Buscar", "Texto/Corpo", "base/secondary", name="Termo", **FILLTXT)
        slot(s, main, "Filtros", gap=8, wrap=True, crossGap=8, main="max", sizing=("fill", "hug"))
        return {"Termo": term, "Mostrar busca": search}

    add(
        "Barra de filtros",
        "Página/Barra de filtros",
        filters,
        "Busca à esquerda, listas de escolha e chips à direita, 16 px acima da tabela. Substitui Barra de lista.",
        ("Termo",),
        {"Mostrar busca": True},
        **comp_props(gap=12, sizing=("fixed", "hug"), width=W),
    )

    def filter_select(main):
        t = s.text(main, "Situação: todas", "Texto/Corpo", "base/body", name="Rótulo")
        icon(s, icons, main, "chevron-down", 16, "Secundário")
        return {"Rótulo": t}

    add(
        "Filtro de escolha",
        "Página/Filtro de escolha",
        filter_select,
        "Lista de escolha de 36 px na barra de filtros: o rótulo diz o filtro e o valor.",
        ("Rótulo",),
        **comp_props(
            fill="base/card",
            stroke="base/edge",
            radius=8,
            gap=8,
            pad=[0, 12, 0, 12],
            height=36,
            sizing=("hug", "fixed"),
        ),
    )

    add(
        "Barra de ações livre",
        "Formulário/Barra de ações livre",
        lambda m: (
            (slot(s, m, "Destrutiva", gap=12), slot(s, m, "Ações", gap=12, main="max", sizing=("fill", "hug"))) and {}
        ),
        "form-actions: a destrutiva isolada à esquerda; grupo à direita, Cancelar ou Voltar antes e a ação primária por último, em todos os produtos.",
        **comp_props(stroke="base/line", pad=[16, 0, 0, 0], sizing=("fixed", "hug"), width=880, **TOP),
    )

    # -- panels -----------------------------------------------------------------------
    def panel(grid):
        def build(main):
            head = box(
                s,
                main,
                "Cabeçalho",
                layout="vertical",
                gap=4,
                align="min",
                sizing=("fill", "hug"),
                pad=0 if grid else [18, 24, 14, 24],
            )
            line = box(s, head, "Linha do título", gap=12, sizing=("fill", "hug"))
            t = s.text(line, "Título do bloco", "Título/Seção", "base/heading", name="Título", **FILLTXT)
            act = slot(s, line, "Ação", gap=8)
            h = s.text(head, "Ajuda curta do bloco.", "Texto/Apoio", "base/secondary", name="Ajuda", **FILLTXT)
            if grid:
                slot(s, main, "Conteúdo", gap=16, crossGap=16, wrap=True, align="min", sizing=("fill", "hug"))
            else:
                slot(s, main, "Conteúdo", layout="vertical", align="min", sizing=("fill", "hug"))
            return {"Título": t, "Ajuda": h, "Mostrar título": head, "Mostrar ajuda": h, "Mostrar ação": act}

        return build

    flags = {"Mostrar título": True, "Mostrar ajuda": False, "Mostrar ação": False}
    add(
        "Painel",
        "Painel/Grade",
        panel(True),
        "O cartão de conteúdo: campos na grade de 12 colunas (form-grid), valores em leitura, gráficos.",
        ("Título", "Ajuda"),
        flags,
        elevation=True,
        **card(gap=16, pad=24, sizing=("fixed", "hug"), width=880),
    )
    add(
        "Painel de linhas",
        "Painel/Linhas",
        panel(False),
        "O cartão de lista: linhas de borda a borda, separadas por divisória. Substitui Lista.",
        ("Título", "Ajuda"),
        flags,
        elevation=True,
        **card(clip=True, sizing=("fixed", "hug"), width=880),
    )

    def panel_row(main):
        texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
        t = s.text(texts, "Título da linha", "Texto/Corpo médio", "base/heading", name="Título", **FILLTXT)
        d = s.text(texts, "Detalhe em uma frase", "Texto/Apoio", "base/secondary", name="Detalhe", **FILLTXT)
        e = slot(s, main, "Fim", gap=8)
        ch = icon(s, icons, main, "chevron-right", 16, "Secundário")
        return {"Título": t, "Detalhe": d, "Mostrar detalhe": d, "Mostrar seta": ch, "Mostrar fim": e}

    add(
        "Linha de painel",
        "Painel/Linha",
        panel_row,
        "Linha do cartão de lista: título, detalhe, situação ou ação no fim e a seta quando a linha abre algo.",
        ("Título", "Detalhe"),
        {"Mostrar detalhe": True, "Mostrar seta": False, "Mostrar fim": True},
        **comp_props(
            stroke="base/line", gap=12, pad=[12, 24, 12, 24], sizing=("fixed", "hug"), width=880, minHeight=56, **TOP
        ),
    )

    def panel_row_actions(main):
        row = box(s, main, "Linha", gap=12, sizing=("fill", "hug"))
        texts = box(s, row, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
        t = s.text(texts, "Título da linha", "Texto/Corpo médio", "base/heading", name="Título", **FILLTXT)
        d = s.text(texts, "Detalhe em uma frase", "Texto/Apoio", "base/secondary", name="Detalhe", **FILLTXT)
        e = slot(s, row, "Fim", gap=8)
        slot(s, main, "Ações", gap=8, sizing=("fill", "hug"))
        return {"Título": t, "Detalhe": d, "Mostrar detalhe": d, "Mostrar fim": e}

    add(
        "Linha com ações",
        "Painel/Linha com ações",
        panel_row_actions,
        "No celular a ação da linha desce e ganha altura de toque; no computador ela fica no fim da linha.",
        ("Título", "Detalhe"),
        {"Mostrar detalhe": True, "Mostrar fim": True},
        **comp_props(
            layout="vertical",
            align="min",
            stroke="base/line",
            gap=10,
            pad=[12, 24, 12, 24],
            sizing=("fixed", "hug"),
            width=343,
            **TOP,
        ),
    )

    def panel_foot(main):
        t = s.text(main, "Ver todas", "Texto/Corpo médio", "tema/link", name="Rótulo")
        icon(s, icons, main, "chevron-right", 16, "Secundário")
        return {"Rótulo": t}

    add(
        "Pé do painel",
        "Painel/Pé",
        panel_foot,
        "O link que leva à lista inteira, no fim do cartão que mostra só as primeiras linhas.",
        ("Rótulo",),
        **comp_props(
            stroke="base/line", gap=6, pad=[0, 24, 0, 24], height=44, sizing=("fixed", "fixed"), width=880, **TOP
        ),
    )

    def highlight(phone):
        def build(main):
            texts = box(s, main, "Textos", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
            r = s.text(texts, "Agora", "Texto/Legenda", "tema/marca-tinta", name="Rótulo", **FILLTXT)
            t = s.text(texts, "O que vem primeiro", "Título/Bloco", "base/heading", name="Título", **FILLTXT)
            d = s.text(texts, "O que ajuda a decidir.", "Texto/Corpo", "base/body", name="Detalhe", **FILLTXT)
            m = slot(s, texts, "Marcadores", gap=8, crossGap=6, wrap=True, sizing=("fill", "hug"))
            how = {"layout": "vertical", "align": "min", "sizing": ("fill", "hug")} if phone else {}
            a = slot(s, main, "Ações", gap=8 if phone else 12, **how)
            return {
                "Rótulo": r,
                "Título": t,
                "Detalhe": d,
                "Mostrar detalhe": d,
                "Mostrar marcadores": m,
                "Mostrar ações": a,
            }

        return build

    for key, phone, width in (("Destaque", False, W), ("Destaque móvel", True, 343)):
        add(
            key,
            "Painel/Destaque" + (" no celular" if phone else ""),
            highlight(phone),
            "O próximo passo da pessoa, no topo da tela: quem ou o quê, o que ajuda a decidir e os botões. Um por tela; "
            "a ação principal dele é a da tela.",
            ("Rótulo", "Título", "Detalhe"),
            {"Mostrar detalhe": True, "Mostrar marcadores": True, "Mostrar ações": True},
            elevation=True,
            **card(
                fill="tema/marca-névoa",
                stroke="tema/marca-névoa-linha",
                layout="vertical" if phone else "horizontal",
                align="min" if phone else "center",
                gap=16 if phone else 24,
                pad=16 if phone else [20, 24, 20, 24],
                sizing=("fixed", "hug"),
                width=width,
            ),
        )

    def date_nav(main):
        def step(name, ic):
            s.instance(
                lib["Botão de ícone"],
                main,
                name=name,
                props={"Tipo": "Secundário", "Tamanho": "36", "Ícone": icons[ic, 20]},
                size=(40, 40),
            )

        step("Dia anterior", "chevron-left")
        slot(s, main, "Atalhos", gap=8)
        step("Próximo dia", "chevron-right")
        return {}

    add(
        "Navegação de data",
        "Página/Navegação de data",
        date_nav,
        "Dia anterior, atalhos (Hoje, Amanhã) e próximo dia, logo abaixo do título, também no celular.",
        **comp_props(gap=8, sizing=("hug", "hug")),
    )

    def open_menu(main):
        t = s.text(main, "Menu aberto", "Texto/Legenda", "base/secondary", name="Título")
        p = slot(
            s,
            main,
            "Itens",
            layout="vertical",
            align="min",
            fill="base/card",
            stroke="base/line",
            radius=8,
            pad=4,
            sizing=("hug", "hug"),
        )
        shadow(s, p, "Sombra/Flutuante")
        return {"Título": t}

    add(
        "Menu aberto",
        "Menu/Aberto",
        open_menu,
        "O conteúdo de um menu de três pontos da tela, desenhado aberto para que as ações dele não se percam.",
        ("Título",),
        **comp_props(layout="vertical", gap=6, align="min", sizing=("hug", "hug")),
    )

    add(
        "Frase forte",
        "Painel/Frase forte",
        lambda m: {
            "Texto": s.text(m, "O dado que decide.", "Texto/Corpo forte", "base/heading", name="Texto", **FILLTXT)
        },
        "Uma frase que não pode passar despercebida: para quem é o convite, quanto se paga, quando é.",
        ("Texto",),
        **comp_props(sizing=("fixed", "hug"), width=720),
    )

    add(
        "Parágrafo",
        "Painel/Parágrafo",
        lambda m: {"Texto": s.text(m, "Texto corrido curto.", "Texto/Corpo", "base/body", name="Texto", **FILLTXT)},
        "Texto corrido dentro de um painel, até 80 caracteres por linha.",
        ("Texto",),
        **comp_props(sizing=("fixed", "hug"), width=720),
    )

    # -- table ------------------------------------------------------------------------
    def table(main):
        slot(s, main, "Linhas", layout="vertical", align="min", sizing=("fill", "hug"))
        return {}

    add(
        "Tabela livre",
        "Tabela/Livre",
        table,
        "table-scroll: a tabela é o cartão. Recebe uma Linha livre de cabeçalho e as de dados, com qualquer número "
        "de colunas.",
        elevation=True,
        **card(clip=True, sizing=("fixed", "hug"), width=W),
    )
    for key, name, fill in (
        ("Linha livre", "Tabela/Linha livre", "base/card"),
        ("Linha livre de cabeçalho", "Tabela/Linha livre de cabeçalho", "base/table-head"),
    ):
        add(
            key,
            name,
            lambda m: slot(s, m, "Células", sizing=("fill", "hug")) and {},
            "tr com qualquer número de células; a linha inteira abre o registro.",
            **comp_props(fill=fill, stroke="base/line", sizing=("fixed", "hug"), width=W, **BOTTOM),
        )

    def main_cell(second):
        def build(main):
            texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
            t = s.text(texts, "Ana Exemplo", "Texto/Corpo médio", "base/heading", name="Texto", **FILLTXT)
            if not second:
                return {"Texto": t}
            d = s.text(texts, "Detalhe", "Texto/Legenda", "base/secondary", name="Detalhe", **FILLTXT)
            return {"Texto": t, "Detalhe": d}

        return build

    cell_box = comp_props(pad=[0, 16, 0, 16], height=56, sizing=("fixed", "fixed"), width=240)
    add(
        "Célula principal",
        "Tabela/Célula principal",
        main_cell(True),
        "td principal: nome e, na segunda linha, o identificador ou contexto.",
        ("Texto", "Detalhe"),
        **cell_box,
    )
    add("Célula forte", "Tabela/Célula forte", main_cell(False), "td principal de uma linha.", ("Texto",), **cell_box)
    add(
        "Célula com situação",
        "Tabela/Célula com situação",
        lambda m: slot(s, m, "Situação", gap=8) and {},
        "td com a Pílula de estado.",
        **cell_box,
    )

    def cell_actions(main):
        slot(s, main, "Ação", gap=8)
        return {"Mostrar seta": icon(s, icons, main, "chevron-right", 16, "Secundário")}

    add(
        "Célula de ações",
        "Tabela/Célula de ações",
        cell_actions,
        "Fim da linha: no máximo um botão suave, só para a ação que faz avançar, e a seta de abrir.",
        (),
        {"Mostrar seta": True},
        **comp_props(pad=[0, 16, 0, 8], gap=12, main="max", height=56, sizing=("fixed", "fixed"), width=160),
    )

    def input_cell(main):
        control = box(
            s,
            main,
            "Controle",
            fill="base/card",
            stroke="base/edge",
            radius=8,
            gap=6,
            pad=[0, 10, 0, 10],
            sizing=("fixed", "fixed"),
            width=112,
            height=36,
        )
        v = s.text(control, "12,4", "Texto/Número", "base/body", name="Valor", **FILLTXT)
        u = s.text(control, "g", "Texto/Legenda", "base/secondary", name="Unidade")
        return {"Valor": v, "Unidade": u}

    add(
        "Célula com campo",
        "Tabela/Célula com campo",
        input_cell,
        "td com campo numérico e unidade: contagem, resultados, gramas, duração.",
        ("Valor", "Unidade"),
        **comp_props(pad=[0, 16, 0, 16], height=56, sizing=("fixed", "fixed"), width=160, main="max"),
    )
    for state in ("Marcada", "Desmarcada"):
        add(
            f"Célula com caixa {state}",
            f"Tabela/Célula com caixa {state.lower()}",
            lambda m, state=state: s.instance(lib["Caixa de seleção"], m, props={"Valor": state, "Rótulo": " "}) and {},
            "td com caixa de seleção: matriz de permissões, canais, tipos.",
            **comp_props(pad=[0, 16, 0, 16], height=56, sizing=("fixed", "fixed"), width=120),
        )

    # -- fields -----------------------------------------------------------------------
    kinds = {
        "Data": ("calendar", "12/12/2026", "Data"),
        "Hora": ("clock", "14:00", "Horário"),
        "Dinheiro": (None, "250,00", "Valor"),
        "Unidade": (None, "30", "Duração"),
        "Arquivo": ("arrow-up-tray", "Escolher arquivo", "Arquivo"),
        "Segredo": ("eye", "••••••••", "Senha"),
        "Busca": ("search", "Digite para buscar", "Pessoa"),
        "Código": (None, "A12F-90", "Código"),
    }

    def special(kind):
        ic, sample, label_text = kinds[kind]

        def build(main):
            label = s.text(main, label_text, "Texto/Rótulo", "base/body", name="Rótulo", **FILLTXT)
            c = box(
                s,
                main,
                "Controle",
                fill="base/card",
                stroke="base/edge",
                radius=8,
                gap=8,
                pad=[0, 12, 0, 12],
                sizing=("fill", "fixed"),
                height=40,
            )
            layers = {"Rótulo": label}
            if kind == "Dinheiro":
                s.text(c, "R$", "Texto/Corpo", "base/secondary", name="Moeda")
            if kind == "Busca":
                icon(s, icons, c, ic, 16, "Secundário")
            style = {
                "Código": "Texto/Código",
                "Dinheiro": "Texto/Número",
                "Data": "Texto/Número",
                "Hora": "Texto/Número",
                "Unidade": "Texto/Número",
            }.get(kind, "Texto/Corpo")
            ink = "base/secondary" if kind in ("Busca", "Arquivo") else "base/body"
            layers["Valor"] = s.text(c, sample, style, ink, name="Valor", **FILLTXT)
            if kind == "Unidade":
                layers["Unidade"] = s.text(c, "min", "Texto/Corpo", "base/secondary", name="Unidade")
            elif ic and kind != "Busca":
                icon(s, icons, c, ic, 16, "Secundário")
            h = s.text(main, "Ajuda curta.", "Texto/Legenda", "base/secondary", name="Ajuda", **FILLTXT)
            layers.update({"Ajuda": h, "Mostrar ajuda": h})
            return layers

        return ({"Tipo": kind}, build)

    lib["Campo especial"], _ = s.variant_set(
        parent,
        "Campo especial",
        [special(k) for k in kinds],
        columns=4,
        text_props=["Rótulo", "Valor", "Unidade", "Ajuda"],
        bool_props={"Mostrar ajuda": False},
        description="Campo de texto com formato: data, hora, dinheiro, unidade, arquivo, segredo, busca e código. "
        "O formato aparece no próprio campo.",
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=240),
    )

    def toggle(on):
        def build(main):
            track = box(
                s,
                main,
                "Trilho",
                fill="tema/marca" if on else "base/edge",
                radius=999,
                pad=2,
                main="max" if on else "min",
                sizing=("fixed", "fixed"),
                width=36,
                height=20,
            )
            s.node("ellipse", track, "Botão", width=16, height=16, fill=var("base/on-primary"))
            texts = box(s, main, "Textos", layout="vertical", gap=2, align="min", sizing=("fill", "hug"))
            t = s.text(texts, "Enviar lembrete", "Texto/Corpo médio", "base/body", name="Rótulo", **FILLTXT)
            h = s.text(texts, "Vale na hora.", "Texto/Legenda", "base/secondary", name="Ajuda", **FILLTXT)
            return {"Rótulo": t, "Ajuda": h, "Mostrar ajuda": h}

        return ({"Estado": "Ligado" if on else "Desligado"}, build)

    lib["Interruptor"], _ = s.variant_set(
        parent,
        "Interruptor",
        [toggle(True), toggle(False)],
        columns=2,
        text_props=["Rótulo", "Ajuda"],
        bool_props={"Mostrar ajuda": False},
        description="switch: liga e desliga na hora, com aviso Desfazer.",
        **comp_props(gap=12, align="min", sizing=("fixed", "hug"), width=320, pad=[4, 0, 4, 0], minHeight=32),
    )

    def group(main):
        t = s.text(main, "Pergunta da escolha", "Texto/Rótulo", "base/body", name="Rótulo")
        slot(s, main, "Opções", gap=12, crossGap=12, wrap=True, align="min", sizing=("fill", "hug"))
        return {"Rótulo": t}

    add(
        "Grupo de escolha",
        "Campo/Grupo de escolha",
        group,
        "fieldset de 2 a 5 Cartões de escolha; mais de 5 opções vira Lista de escolha.",
        ("Rótulo",),
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=832),
    )

    def copy_link(main):
        t = s.text(main, "Link", "Texto/Rótulo", "base/body", name="Rótulo")
        row = box(s, main, "Linha", gap=8, sizing=("fill", "hug"))
        c = box(
            s,
            row,
            "Controle",
            fill="base/wash",
            stroke="base/line",
            radius=8,
            pad=[0, 12, 0, 12],
            sizing=("fill", "fixed"),
            height=40,
        )
        v = s.text(c, "https://clinica.example.com/l/9f2a", "Texto/Código", "base/body", name="Valor", **FILLTXT)
        s.instance(
            lib["Botão"],
            row,
            props={"Tipo": "Secundário", "Rótulo": "Copiar", "Mostrar ícone": True, "Ícone": icons["copy"]},
        )
        return {"Rótulo": t, "Valor": v}

    add(
        "Campo com copiar",
        "Campo/Com copiar",
        copy_link,
        "Link, código de recuperação ou segredo gerado: somente leitura, com Copiar ao lado.",
        ("Rótulo", "Valor"),
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=560),
    )

    def scale(main):
        t = s.text(main, "De 0 a 10, qual a nota?", "Texto/Rótulo", "base/body", name="Rótulo", **FILLTXT)
        row = box(s, main, "Notas", gap=6, crossGap=6, wrap=True, sizing=("fill", "hug"))
        for n in range(11):
            s.instance(
                lib["Horário"],
                row,
                name=str(n),
                props={"Hora": str(n), "Estado": "Escolhido" if n == 9 else "Livre"},
                size=(44, 44),
            )
        ends = box(s, main, "Extremos", sizing=("fill", "hug"), main="spaceBetween")
        a = s.text(ends, "Nada provável", "Texto/Legenda", "base/secondary", name="Mínimo", **FILLTXT)
        b = s.text(ends, "Muito provável", "Texto/Legenda", "base/secondary", name="Máximo")
        return {"Rótulo": t, "Mínimo": a, "Máximo": b}

    add(
        "Escala de 0 a 10",
        "Campo/Escala de 0 a 10",
        scale,
        "Nota de pesquisa: 11 alvos de 44 px, com os extremos escritos.",
        ("Rótulo", "Mínimo", "Máximo"),
        **comp_props(layout="vertical", gap=8, align="min", sizing=("fixed", "hug"), width=560),
    )

    def upload(main):
        icon(s, icons, main, "arrow-up-tray", 24, "Identidade")
        t = s.text(
            main,
            "Arraste o arquivo ou escolha no computador",
            "Texto/Corpo médio",
            "base/heading",
            name="Título",
            textAlign="center",
        )
        d = s.text(
            main,
            "PDF ou imagem, até 10 MB",
            "Texto/Apoio",
            "base/secondary",
            name="Texto",
            textAlign="center",
            **FILLTXT,
        )
        s.instance(lib["Botão"], main, props={"Tipo": "Secundário", "Tamanho": "Pequeno", "Rótulo": "Escolher arquivo"})
        return {"Título": t, "Texto": d}

    add(
        "Área de envio",
        "Campo/Área de envio",
        upload,
        "Envio de arquivo ou imagem: formatos e limite sempre à vista.",
        ("Título", "Texto"),
        **comp_props(
            fill="base/ground",
            stroke="base/edge",
            radius=8,
            layout="vertical",
            gap=8,
            pad=24,
            dashes=[4, 4],
            sizing=("fixed", "hug"),
            width=560,
        ),
    )

    # -- data -------------------------------------------------------------------------
    def bar(level):
        def build(main):
            v = s.text(main, str(level * 10), "Texto/Legenda média", "base/body", name="Valor")
            s.node("rectangle", main, "Barra", width=36, height=level * 14, fill=var("tema/marca"), cornerRadius=4)
            t = s.text(main, "jan", "Texto/Legenda", "base/secondary", name="Rótulo")
            return {"Valor": v, "Rótulo": t}

        return ({"Nível": str(level)}, build)

    lib["Barra do gráfico"], _ = s.variant_set(
        parent,
        "Gráfico/Barra",
        [bar(n) for n in range(1, 11)],
        columns=10,
        text_props=["Rótulo", "Valor"],
        description="Uma categoria do gráfico de barras: valor em cima, rótulo embaixo; uma só cor.",
        **comp_props(
            layout="vertical", gap=6, main="max", align="center", sizing=("fixed", "fixed"), width=72, height=188
        ),
    )

    def line_chart(rising, narrow=False):
        ys = (130, 112, 118, 80, 64, 36) if rising else (36, 58, 52, 90, 104, 130)
        return (
            {"Tendência": "Sobe" if rising else "Desce", "Largura": "Celular" if narrow else "Página"},
            lambda main: line_plot(main, ys, 280 if narrow else 640),
        )

    def line_plot(main, ys, wide):
        at = [(20 + round(i * (wide - 40) / 5), y) for i, y in enumerate(ys)]
        plot = s.frame(main, "Área", width=wide, height=160, fill="none")
        for i in range(4):
            r = s.node("rectangle", plot, "Grade", width=wide, height=1, fill=var("base/line"))
            s.set(r, x=0, y=i * 53)
        s.vector(
            plot,
            "M" + " L".join(f"{x} {y}" for x, y in at),
            stroke=var("tema/marca"),
            strokeWeight=2,
            fill="none",
            name="Série",
        )
        for x, y in at:
            e = s.node("ellipse", plot, "Ponto", width=8, height=8, fill=var("tema/marca"))
            s.set(e, x=x - 4, y=y - 4)
        row = box(s, main, "Rótulos", sizing=("fixed", "hug"), width=wide, main="spaceBetween")
        out = {}
        for i, t in enumerate(("jan", "fev", "mar", "abr", "mai", "jun"), 1):
            out[f"Rótulo {i}"] = s.text(row, t, "Texto/Legenda", "base/secondary", name=f"Rótulo {i}")
        return out

    lib["Gráfico de linha"], _ = s.variant_set(
        parent,
        "Gráfico/Linha",
        [line_chart(up, narrow) for narrow in (False, True) for up in (True, False)],
        columns=2,
        text_props=[f"Rótulo {i}" for i in range(1, 7)],
        description="Evolução de uma medida no tempo. A curva é ilustrativa: no produto sai dos dados.",
        **comp_props(layout="vertical", gap=8, align="min"),
    )

    def meter(level):
        def build(main):
            t = s.text(main, "Usuários", "Texto/Rótulo", "base/body", name="Rótulo", **FILLTXT)
            track = box(
                s,
                main,
                "Trilho",
                fill="base/wash",
                radius=999,
                sizing=("fixed", "fixed"),
                width=320,
                height=8,
                clip=True,
            )
            tone = "estado/falha/sólido" if level >= 10 else "estado/atenção/sólido" if level >= 9 else "tema/marca"
            s.node("rectangle", track, "Uso", width=max(level * 32, 2), height=8, fill=var(tone), cornerRadius=999)
            v = s.text(main, "7 de 10", "Texto/Legenda", "base/secondary", name="Texto", **FILLTXT)
            return {"Rótulo": t, "Texto": v}

        return ({"Nível": str(level)}, build)

    lib["Medidor"], _ = s.variant_set(
        parent,
        "Medidor",
        [meter(n) for n in range(0, 11)],
        columns=4,
        text_props=["Rótulo", "Texto"],
        description="Uso de um limite em passos de 10%: âmbar a partir de 90%, vermelho no limite; sempre com o texto.",
        **comp_props(layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=320),
    )

    # -- conversation, paper, technical --------------------------------------------------
    def bubble(kind):
        fill = {"Recebida": "base/wash", "Enviada": "tema/marca-névoa", "Sistema": None}[kind]

        def build(main):
            b = box(
                s,
                main,
                "Balão",
                fill=fill,
                radius=12,
                layout="vertical",
                gap=4,
                pad=[10, 14, 10, 14],
                align="min",
                sizing=("fill", "hug"),
                **({"maxWidth": 480} if fill else {}),
            )
            t = s.text(
                b,
                "Bom dia! Posso confirmar para amanhã?",
                "Texto/Corpo" if fill else "Texto/Apoio",
                "base/body" if fill else "base/secondary",
                name="Texto",
                **FILLTXT,
                **({} if fill else {"textAlign": "center"}),
            )
            q = s.text(
                b,
                "09:12",
                "Texto/Legenda",
                "base/secondary",
                name="Quando",
                **FILLTXT,
                **({} if fill else {"textAlign": "center"}),
            )
            s.set(main, mainAlign="max" if kind == "Enviada" else "min")
            return {"Texto": t, "Quando": q}

        return ({"Tipo": kind}, build)

    lib["Balão"], _ = s.variant_set(
        parent,
        "Conversa/Balão",
        [bubble(k) for k in ("Recebida", "Enviada", "Sistema")],
        columns=1,
        text_props=["Texto", "Quando"],
        description="Mensagem de conversa: recebida à esquerda, enviada à direita; autor, hora e canal por escrito.",
        **comp_props(sizing=("fixed", "hug"), width=720),
    )

    def sheet(main):
        t = s.text(main, "Título do documento", "Título/Bloco", "base/heading", name="Título", **FILLTXT)
        slot(s, main, "Linhas", layout="vertical", gap=10, align="min", sizing=("fill", "hug"))
        return {"Título": t}

    add(
        "Folha",
        "Documento/Folha",
        sheet,
        "Prévia da folha impressa ou do documento em PDF.",
        ("Título",),
        elevation=True,
        **card(radius=4, gap=20, pad=48, sizing=("fixed", "hug"), width=720, minHeight=640),
    )

    def print_bar(main):
        t = s.text(main, "Prévia de impressão", "Texto/Corpo forte", "base/heading", name="Título", **FILLTXT)
        slot(s, main, "Ações", gap=12)
        return {"Título": t}

    add(
        "Barra de impressão",
        "Documento/Barra de impressão",
        print_bar,
        "Cabeçalho único das prévias de impressão: Voltar e Imprimir à direita; não sai no papel.",
        ("Título",),
        **comp_props(
            fill="base/card",
            stroke="base/line",
            pad=[0, 24, 0, 24],
            gap=12,
            height=64,
            sizing=("fixed", "fixed"),
            width=1440,
            **BOTTOM,
        ),
    )

    def qr(main):
        code = box(
            s,
            main,
            "Código",
            fill="base/on-primary",
            stroke="base/line",
            radius=8,
            sizing=("fixed", "fixed"),
            width=160,
            height=160,
            pad=12,
            wrap=True,
            gap=0,
            crossGap=0,
            align="min",
        )
        pat = "1110111100010101110101101000111101110010110101010"
        for ch in pat:
            s.node("rectangle", code, "Módulo", width=19, height=19, fill="#0F172A" if ch == "1" else "#FFFFFF")
        t = s.text(main, "Aponte a câmera", "Texto/Corpo forte", "base/heading", name="Título", textAlign="center")
        d = s.text(
            main,
            "O código vale por 10 minutos.",
            "Texto/Apoio",
            "base/secondary",
            name="Texto",
            **FILLTXT,
            textAlign="center",
        )
        return {"Título": t, "Texto": d}

    add(
        "Código QR",
        "Campo/Código QR",
        qr,
        "QR sempre com o motivo e uma saída por texto (Campo com copiar).",
        ("Título", "Texto"),
        **comp_props(layout="vertical", gap=8, sizing=("fixed", "hug"), width=280),
    )

    add(
        "Registro técnico",
        "Registro técnico",
        lambda m: {
            "Texto": s.text(m, "08:12:04 etapa concluída", "Texto/Código", "base/body", name="Texto", **FILLTXT)
        },
        "Saída de comando ou log, em fonte de código, com rolagem.",
        ("Texto",),
        **comp_props(fill="base/wash", stroke="base/line", radius=8, pad=16, sizing=("fixed", "hug"), width=720),
    )

    def empty(main):
        tile = box(
            s,
            main,
            "Ladrilho",
            fill="tema/identidade-névoa",
            radius=8,
            main="center",
            sizing=("fixed", "fixed"),
            width=40,
            height=40,
        )
        ic = icon(s, icons, tile, "inbox", 20, "Identidade")
        t = s.text(
            main, "Nada aqui ainda", "Texto/Corpo forte", "base/heading", name="Mensagem", textAlign="center", **FILLTXT
        )
        d = s.text(
            main,
            "Diga o próximo passo.",
            "Texto/Apoio",
            "base/secondary",
            name="Próximo passo",
            textAlign="center",
            **FILLTXT,
        )
        a = slot(s, main, "Ação", gap=12, paddingTop=8)
        return {"Mensagem": t, "Próximo passo": d, "Ícone": ic, "Mostrar ação": a}

    add(
        "Estado",
        "Página/Estado",
        empty,
        "Estado vazio, não configurado, erro ou resultado: ícone, o que houve, o próximo passo e a ação. Substitui "
        "Estado vazio e os cartões de mensagem de cada página.",
        ("Mensagem", "Próximo passo"),
        {"Mostrar ação": True},
        ("Ícone",),
        elevation=True,
        **card(align="center", gap=8, pad=40, sizing=("fixed", "hug"), width=560),
    )

    # -- shells -----------------------------------------------------------------------
    def public_bar(main):
        s.instance(lib["Logo"], main)
        n = s.text(main, "Organização Exemplo", "Texto/Corpo forte", "base/heading", name="Nome", **FILLTXT)
        a = slot(s, main, "Ações", gap=8)
        return {"Nome": n, "Mostrar ações": a}

    add(
        "Cabeçalho público",
        "Casco/Cabeçalho público",
        public_bar,
        "Entrada, portal, instalação e páginas sem login: o mesmo cabeçalho com marca e, à direita, a conta.",
        ("Nome",),
        {"Mostrar ações": True},
        **comp_props(
            fill="base/card",
            stroke="base/line",
            gap=12,
            pad=[0, 32, 0, 32],
            height=64,
            sizing=("fixed", "fixed"),
            width=1440,
            **BOTTOM,
        ),
    )

    def entry(main):
        head = box(s, main, "Cabeçalho", layout="vertical", gap=6, align="min", sizing=("fill", "hug"))
        t = s.text(head, "Entrar", "Título/Página celular", "base/heading", name="Título", **FILLTXT)
        d = s.text(head, "Uma frase de apoio.", "Texto/Corpo", "base/secondary", name="Descrição", **FILLTXT)
        slot(s, main, "Conteúdo", layout="vertical", gap=16, align="min", sizing=("fill", "hug"))
        return {"Título": t, "Descrição": d, "Mostrar descrição": d}

    add(
        "Cartão de entrada",
        "Página/Cartão de entrada",
        entry,
        "Cartão único das telas sem trilho: login, convite, instalação, resposta pública.",
        ("Título", "Descrição"),
        {"Mostrar descrição": True},
        elevation=True,
        **card(gap=20, pad=32, sizing=("fixed", "hug"), width=440),
    )

    def compare(main):
        for name in ("Antes", "Depois"):
            c = box(s, main, name, layout="vertical", gap=8, align="min", sizing=("fill", "hug"))
            ph = box(
                s,
                c,
                "Imagem",
                fill="base/wash",
                stroke="base/line",
                radius=8,
                main="center",
                sizing=("fill", "fixed"),
                height=260,
            )
            icon(s, icons, ph, "format-image", 24, "Secundário")
            s.text(c, name, "Texto/Rótulo", "base/secondary", name="Rótulo")
        return {}

    add(
        "Comparação de imagens",
        "Dados/Comparação de imagens",
        compare,
        "Duas imagens lado a lado, com data; no celular, uma sobre a outra.",
        **comp_props(gap=16, align="min", sizing=("fixed", "hug"), width=832),
    )

    def week(main):
        head = box(
            s, main, "Dias", fill="base/table-head", sizing=("fill", "fixed"), height=40, stroke="base/line", **BOTTOM
        )
        s.text(head, " ", "Texto/Legenda", "base/secondary", name="Canto", width=64)
        for d in ("Seg 21", "Ter 22", "Qua 23", "Qui 24", "Sex 25", "Sáb 26"):
            c = box(s, head, d, pad=[0, 12, 0, 12], sizing=("fill", "fill"))
            s.text(c, d, "Texto/Cabeçalho de tabela", "base/secondary", name="Dia")
        busy = {
            (0, 1): ("blue", "Ana E."),
            (1, 2): ("green", "Bruno D."),
            (2, 0): ("amber", "Encaixe"),
            (1, 4): ("blue", "Carla M."),
            (3, 1): ("teal", "Davi D."),
            (3, 3): ("purple", "Eva E."),
            (0, 4): ("green", "Ana E."),
            (3, 0): ("blue", "Caio D."),
        }
        for h in range(6):
            row = box(s, main, f"{8 + h:02d}:00", sizing=("fill", "fixed"), height=56, stroke="base/line", **BOTTOM)
            hour = box(s, row, "Hora", pad=[0, 12, 0, 12], sizing=("fixed", "fill"), width=64)
            s.text(hour, f"{8 + h:02d}:00", "Texto/Legenda", "base/secondary", name="Hora")
            for d in range(6):
                c = box(
                    s,
                    row,
                    "Dia",
                    pad=4,
                    sizing=("fill", "fill"),
                    stroke="base/line",
                    strokeLeftWeight=1,
                    strokeTopWeight=0,
                    strokeBottomWeight=0,
                    strokeRightWeight=0,
                )
                if (d, h) in busy:
                    color, who = busy[d, h]
                    b = box(
                        s,
                        c,
                        "Compromisso",
                        fill="base/wash",
                        radius=6,
                        gap=6,
                        pad=[0, 8, 0, 8],
                        sizing=("fill", "fill"),
                    )
                    s.node("ellipse", b, "Tipo", width=8, height=8, fill=var(f"categoria/{color}"))
                    s.text(b, who, "Texto/Legenda média", "base/body", name="Pessoa")
        return {}

    add(
        "Semana",
        "Agenda/Semana",
        week,
        "Grade da semana: ponto da categoria e nome; horário livre fica em branco.",
        elevation=True,
        **card(clip=True, sizing=("fixed", "hug"), width=W),
    )
