"""Cover, foundations, icon page and screen patterns of the Skeleton library."""

from __future__ import annotations

import re

from components import box
from figcraft_script import Ref, Script, var
from theme import THEME
from tokens import COLORS, NUMBERS, TEXT_STYLES

SCREEN_W, SCREEN_H = 1440, 900
MOBILE_W, MOBILE_H = 375, 812
MAIN_W = SCREEN_W - 256


# -- cover -------------------------------------------------------------------------------------


def build_cover(s: Script, _page=None) -> None:
    root = s.frame(
        None,
        "Capa",
        x=0,
        y=0,
        width=1600,
        height=900,
        layout="vertical",
        gap=24,
        padding=96,
        crossAlign="min",
        mainAlign="center",
        sizingH="fixed",
        sizingV="fixed",
        fill=var("base/ground"),
    )
    mark = box(
        s, root, "Logo", fill="tema/marca", radius=16, main="center", sizing=("fixed", "fixed"), width=64, height=64
    )
    s.text(mark, THEME.name[0], "Título/Página", "base/on-primary", name="Inicial")
    s.text(root, f"{THEME.name} · Sistema de design", "Título/Capa", "base/heading", name="Título")
    base = (
        "Base, tema em 12 tokens e extensão de produto. Requisito do DESIGN.md: toda tela nova nasce e é validada aqui antes da implementação."
        if THEME.name == "Skeleton"
        else f"A base do Skeleton no tema {THEME.name}: só os 12 tokens do tema, o logo e o nome mudam."
    )
    s.text(
        root,
        f"{base} Gerado por {THEME.generator}; não edite à mão.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
        width=960,
        textAutoResize="height",
    )
    pages = box(s, root, "Páginas", layout="vertical", gap=8, align="min", paddingTop=24)
    for title, text in (
        ("Fundamentos", "Cores em claro e escuro, tipografia, espaços, raios, sombras e alvos."),
        ("Ícones", "94 ícones de traço 1,75 em 24 px; a cor vem do modo da coleção Ícone."),
        (
            "Componentes",
            "A biblioteca: ações, estados, campos, navegação, tabela, linha do tempo, "
            "menus, retorno, confirmação, formulários e casco.",
        ),
        (
            "Padrões de tela",
            "8 padrões canônicos: lista, vazio, detalhe, formulário, confirmação, diálogo e celular.",
        ),
        (
            "Telas · Entrada e Sistema",
            "Autenticação (login, MFA, convite), assistente de setup inicial, páginas de erro e manutenção.",
        ),
        (
            "Telas · Organização",
            "Início da organização, paleta Ctrl K, hub de configurações, membros, cobrança/limites e portal público.",
        ),
        (
            "Telas · Conta e Plataforma",
            "Perfil e aparência do usuário, visão geral da plataforma, fluxo de atualização e painel lateral.",
        ),
        ("Temas", "Comparação claro e escuro dos padrões e telas-chave do sistema."),
    ):
        row = box(s, pages, title, gap=16, align="min")
        s.text(row, title, "Texto/Corpo forte", "base/heading", name="Página", width=220, textAutoResize="height")
        s.text(row, text, "Texto/Corpo", "base/body", name="Descrição", width=740, textAutoResize="height")


# -- foundations --------------------------------------------------------------------------------

COLOR_GROUPS = (
    ("Base: neutros fixos", "base/"),
    ("Tema: os 12 tokens que o produto troca", "tema/"),
    ("Estado: cinco tons fixos", "estado/"),
    ("Categoria: ponto ao lado do nome, nunca fundo", "categoria/"),
)


def _swatches(s: Script, parent, mode: str) -> None:
    panel = box(
        s,
        parent,
        f"Cores · {mode}",
        fill="base/ground",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=24,
        pad=32,
        align="min",
    )
    s.mode(panel, "Cores", mode)
    s.text(panel, f"Modo {mode}", "Título/Bloco", "base/heading", name="Modo")
    for title, prefix in COLOR_GROUPS:
        group = box(s, panel, title, layout="vertical", gap=12, align="min")
        s.text(group, title, "Título/Seção", "base/heading", name="Título")
        grid = box(
            s, group, "Amostras", gap=12, crossGap=16, wrap=True, align="min", sizing=("fixed", "hug"), width=920
        )
        for name, (_light, _dark, web, _description) in COLORS.items():
            if not name.startswith(prefix):
                continue
            cell = box(s, grid, name, layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=140)
            s.node(
                "rectangle",
                cell,
                "Cor",
                width=140,
                height=48,
                fill=var(name),
                stroke=var("base/line"),
                strokeWeight=1,
                strokeAlign="inside",
                cornerRadius=8,
            )
            s.text(
                cell,
                name.split("/", 1)[1],
                "Texto/Legenda média",
                "base/body",
                name="Nome",
                width=140,
                textAutoResize="height",
            )
            if web:
                s.text(cell, web, "Texto/Legenda", "base/secondary", name="CSS", width=140, textAutoResize="height")


def build_foundations(s: Script) -> None:
    root = s.frame(
        None,
        "Fundamentos",
        x=0,
        y=0,
        layout="vertical",
        gap=64,
        padding=80,
        crossAlign="min",
        sizingH="hug",
        sizingV="hug",
        fill=var("base/ground"),
    )
    s.text(root, "Fundamentos", "Título/Página", "base/heading", name="Título")
    colors = box(s, root, "Cores", gap=32, align="min")
    _swatches(s, colors, "Claro")
    _swatches(s, colors, "Escuro")

    types = box(
        s,
        root,
        "Tipografia",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=1100,
    )
    s.text(types, "Tipografia: IBM Plex Sans, escala fixa", "Título/Bloco", "base/heading", name="Título")
    for name, (size, line, weight, _tracking, family) in TEXT_STYLES.items():
        row = box(s, types, name, gap=24, align="center", sizing=("fill", "hug"))
        s.text(row, name, "Texto/Legenda", "base/secondary", name="Estilo", width=200, textAutoResize="height")
        s.text(
            row,
            f"{size}/{line} · {weight}" + (" · mono" if family == "mono" else ""),
            "Texto/Código",
            "base/secondary",
            name="Medidas",
            width=160,
            textAutoResize="height",
        )
        s.text(row, "Organizações da instância", name, "base/heading", name="Amostra")

    scales = box(s, root, "Medidas", gap=32, align="min")
    spaces = box(
        s,
        scales,
        "Espaços",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=10,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=360,
    )
    s.text(spaces, "Espaço (grade de 4)", "Título/Bloco", "base/heading", name="Título")
    for name, (value, _desc) in NUMBERS.items():
        if name.startswith("espaço/"):
            row = box(s, spaces, name, gap=12)
            s.text(
                row, str(int(value)), "Texto/Código", "base/secondary", name="Valor", width=32, textAutoResize="height"
            )
            s.node(
                "rectangle",
                row,
                "Barra",
                width=value * 4,
                height=12,
                fill=var("tema/marca-névoa-linha"),
                cornerRadius=2,
            )
    radii = box(
        s,
        scales,
        "Raios",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=420,
    )
    s.text(radii, "Raios", "Título/Bloco", "base/heading", name="Título")
    row = box(s, radii, "Amostras", gap=16, align="min")
    for name, (value, _desc) in NUMBERS.items():
        if name.startswith("raio/"):
            cell = box(s, row, name, layout="vertical", gap=6, align="min", sizing=("fixed", "hug"), width=76)
            sample = s.node(
                "rectangle",
                cell,
                "Forma",
                width=64,
                height=64,
                fill=var("tema/marca-névoa"),
                stroke=var("tema/marca-névoa-linha"),
                strokeWeight=1,
                strokeAlign="inside",
                cornerRadius=min(value, 32),
            )
            s.bind(sample, "cornerRadius", name)
            s.text(cell, name.split("/")[1], "Texto/Legenda média", "base/body", name="Nome")
            s.text(
                cell, "pílula" if value > 100 else f"{int(value)} px", "Texto/Legenda", "base/secondary", name="Valor"
            )
    targets = box(
        s,
        scales,
        "Alvos",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=680,
    )
    s.text(targets, "Alvos e alturas", "Título/Bloco", "base/heading", name="Título")
    row = box(s, targets, "Amostras", gap=12, align="max")
    for name, (value, _desc) in NUMBERS.items():
        if name.startswith("alvo/"):
            cell = box(s, row, name, layout="vertical", gap=6, align="center", sizing=("fixed", "hug"), width=92)
            s.node(
                "rectangle",
                cell,
                "Altura",
                width=56,
                height=value,
                fill=var("base/wash"),
                stroke=var("base/edge"),
                strokeWeight=1,
                strokeAlign="inside",
                cornerRadius=8,
            )
            s.text(cell, f"{int(value)}", "Texto/Legenda média", "base/body", name="Valor")
            s.text(cell, name.split("/")[1], "Texto/Legenda", "base/secondary", name="Nome", textAlign="center")

    elevations = box(
        s,
        root,
        "Sombras e elevação",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=20,
        pad=32,
        align="min",
        sizing=("fixed", "hug"),
        width=1100,
    )
    s.text(elevations, "Sombras e elevação (3 níveis neutros)", "Título/Bloco", "base/heading", name="Título")
    sh_row = box(s, elevations, "Níveis", gap=32, align="min")
    for style_name, label, usage in (
        ("Sombra/Cartão", "Nível 1 · Cartão", "Cartões, tabelas, indicadores e seletores em repouso."),
        (
            "Sombra/Barra fixa",
            "Nível 2 · Barra fixa",
            "Barra de ações fixa sobre conteúdo rolável (elevação superior).",
        ),
        ("Sombra/Flutuante", "Nível 3 · Flutuante", "Diálogos, painéis laterais, gaveta móvel, menus e paleta Ctrl K."),
    ):
        col = box(s, sh_row, label, layout="vertical", gap=12, align="min", sizing=("fixed", "hug"), width=310)
        sample = box(
            s,
            col,
            style_name,
            fill="base/card",
            stroke="base/line",
            radius=12,
            main="center",
            sizing=("fill", "fixed"),
            height=80,
        )
        s.cmd("style.apply", {"ids": [sample], "style": style_name})
        s.text(sample, style_name, "Texto/Corpo médio", "base/heading", name="Nome")
        s.text(col, label, "Texto/Corpo forte", "base/heading", name="Nível")
        s.text(col, usage, "Texto/Apoio", "base/secondary", name="Uso", sizingH="fill", textAutoResize="height")


# -- icons -------------------------------------------------------------------------------------

ICON_SIZES = (16, 20, 24)
_ARGS = {"m": 2, "l": 2, "h": 1, "v": 1, "c": 6, "s": 4, "q": 4, "t": 2, "a": 7, "z": 0}
_TOKEN = re.compile(r"[A-Za-z]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?")


def scale_path(path: str, k: float) -> str:
    """Scale SVG path data about the origin (arc flags and rotation untouched)."""
    out, cmd = [], None
    tokens = _TOKEN.findall(path)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            out.append(tok)
            i += 1
            if cmd.lower() == "z":
                continue
            continue
        n = _ARGS[cmd.lower()]
        group = tokens[i : i + n]
        i += n
        if cmd.lower() == "a":
            # rx ry rotation large-arc sweep x y; flags may be glued ("01") in compact data
            vals = [
                float(group[0]) * k,
                float(group[1]) * k,
                float(group[2]),
                group[3],
                group[4],
                float(group[5]) * k,
                float(group[6]) * k,
            ]
            out.append(" ".join(f"{v:.4g}" if isinstance(v, float) else v for v in vals))
        else:
            out.append(" ".join(f"{float(v) * k:.4g}" for v in group))
    return " ".join(out)


class IconLib(dict):
    """`icons[name, size]` is the icon component at that size; `icons[name]` the 16 px one."""

    def __getitem__(self, key):
        if isinstance(key, str):
            key = (key, 16)
        return super().__getitem__(key)


def build_icon_page(s: Script, icons: dict[str, list[str]]) -> IconLib:
    root = s.frame(
        None,
        "Ícones",
        x=0,
        y=0,
        layout="vertical",
        gap=32,
        padding=80,
        crossAlign="min",
        sizingH="hug",
        sizingV="hug",
        fill=var("base/ground"),
    )
    s.text(root, "Ícones", "Título/Página", "base/heading", name="Título")
    s.text(
        root,
        "Contorno de 24 px com traço de 1,75 (no viewBox, como no código: 1,46 em 20 px e 1,17 em 16 px), "
        "pontas e junções redondas: um só conjunto, o de components/icon.html. Cada ícone tem as variantes "
        "16, 20 e 24, sem escala. A cor vem da variável ícone/traço; escolha o tom pelo modo da coleção "
        "Ícone na instância.",
        "Texto/Descrição",
        "base/secondary",
        name="Descrição",
        width=1100,
        textAutoResize="height",
    )
    grid = box(s, root, "Grade", gap=8, crossGap=8, wrap=True, align="min", sizing=("fixed", "hug"), width=1376)
    refs = IconLib()
    for name, paths in icons.items():
        cell = box(
            s,
            grid,
            name,
            fill="base/card",
            stroke="base/line",
            radius=8,
            layout="vertical",
            gap=8,
            pad=[12, 8, 12, 8],
            align="center",
            sizing=("fixed", "hug"),
            width=130,
        )
        mains = []
        for size in ICON_SIZES:
            k = size / 24
            comp = s.component(cell, f"Tamanho={size}", width=size, height=size)
            for path in paths:
                s.vector(
                    comp,
                    scale_path(path, k),
                    stroke=var("ícone/traço"),
                    strokeWeight=round(1.75 * k, 3),
                    strokeCap="round",
                    strokeJoin="round",
                    fill="none",
                    constraints={"horizontal": "scale", "vertical": "scale"},
                )
            refs[name, size] = comp
            mains.append(comp)
        group = s.cmd("component.combineVariants", {"ids": mains}, keep=True)
        s.set(
            group,
            name=f"Ícone/{name}",
            description=f'{{% icon "{name}" %}}',
            layout="horizontal",
            gap=8,
            padding=4,
            crossAlign="max",
            sizingH="hug",
            sizingV="hug",
            cornerRadius=8,
        )
        s.bind(group, "cornerRadius", "raio/controle")
        s.bind_layout(group, gap=8, padding=4)
        s.text(cell, name, "Texto/Legenda", "base/secondary", name="Nome")
    return refs


# -- screens -----------------------------------------------------------------------------------


def _desktop(s: Script, name, x, y, lib, context, mode) -> tuple[Ref, Ref]:
    screen = s.frame(
        None,
        name,
        x=x,
        y=y,
        width=SCREEN_W,
        height=SCREEN_H,
        layout="horizontal",
        gap=0,
        crossAlign="min",
        sizingH="fixed",
        sizingV="fixed",
        fill=var("base/ground"),
        clip=True,
    )
    s.mode(screen, "Cores", mode)
    rail = s.instance(lib["Trilho"], screen, props={"Contexto": context})
    s.set(rail, height=SCREEN_H)
    column = s.frame(screen, "Principal", layout="vertical", gap=0, crossAlign="min", sizingH="fill", sizingV="fill")
    s.instance(lib["Cabeçalho"], column, sizingH="fill")
    content = s.frame(
        column,
        "Conteúdo",
        layout="vertical",
        gap=24,
        padding=[32, 32, 48, 32],
        crossAlign="min",
        sizingH="fill",
        sizingV="fill",
    )
    return screen, content


def _list(s, lib, icons, x, y, mode, empty=False):
    name = "Lista vazia" if empty else "Lista com dados"
    screen, content = _desktop(s, name, x, y, lib, "Plataforma", mode)
    s.instance(lib["Cabeçalho de página"], content, sizingH="fill")
    if not empty:
        stats = s.frame(
            content,
            "Indicadores",
            layout="horizontal",
            gap=16,
            sizingH="fill",
            sizingV="hug",
            clip=False,
        )
        for label, value, hint, state, ic in (
            ("Organizações ativas", "45", "Filtrando · limpar", "Filtrando", "building"),
            ("Com fatura vencida", "1", "Há mais de 10 dias", "Padrão", "warning"),
            ("Usuários", "1.284", "Em 46 organizações", "Padrão", "users"),
        ):
            s.instance(
                lib["Indicador"],
                stats,
                sizingH="fill",
                props={
                    "Estado": state,
                    "Rótulo": label,
                    "Valor": value,
                    "Dica": hint,
                    "Ícone": icons[ic, 20],
                },
            )
        # Coherent filter bar matching the active KPI filter ("Ativas")
        bar = box(s, content, "Barra de lista", gap=8, sizing=("fill", "hug"))
        search = box(
            s,
            bar,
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
        s.instance(icons["search", 16], search, name="Ícone", modes={"Ícone": "Secundário"})
        s.text(search, "Buscar organizações", "Texto/Corpo", "base/secondary", name="Termo")
        s.frame(bar, "Espaço", sizingH="fill", height=1)
        for chip_label, chip_state in (("Todos", "Desligado"), ("Ativas", "Ligado"), ("Suspensas", "Desligado")):
            s.instance(lib["Chip de filtro"], bar, props={"Estado": chip_state, "Rótulo": chip_label})
    else:
        s.instance(lib["Barra de lista"], content)
    s.instance(lib["Tabela"], content, props={"Conteúdo": "Vazia" if empty else "Com dados"})
    if not empty:
        s.instance(lib["Paginação"], content)
    return screen


def _detail(s, lib, icons, x, y, mode):
    screen, content = _desktop(s, "Detalhe com linha do tempo", x, y, lib, "Plataforma", mode)
    s.instance(
        lib["Trilha"], content, props={"Nível 1": "Gestão", "Nível 2": "Organizações", "Atual": "Organização Exemplo"}
    )
    s.instance(lib["Cabeçalho do registro"], content, sizingH="fill")
    tabs = box(
        s,
        content,
        "Barra de abas",
        gap=4,
        align="max",
        sizing=("fill", "hug"),
        stroke="base/line",
        strokeBottomWeight=1,
        strokeTopWeight=0,
        strokeLeftWeight=0,
        strokeRightWeight=0,
    )
    for label, state, ic, show_cnt in (
        ("Resumo", "Ativa", "building", False),
        ("Pessoas", "Inativa", "users", True),
        ("Pacote e limites", "Inativa", "cube", False),
        ("Cobrança", "Inativa", "credit-card", False),
        ("Auditoria", "Inativa", "document-search", False),
    ):
        props = {"Estado": state, "Rótulo": label, "Ícone": icons[ic]}
        if show_cnt:
            props["Mostrar contador"] = True
        s.instance(lib["Aba"], tabs, props=props)
    cols = s.frame(
        content, "Colunas", layout="horizontal", gap=24, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    left = s.frame(
        cols, "Dados", layout="vertical", gap=24, crossAlign="min", sizingH="fill", sizingV="hug", clip=False
    )
    card = box(
        s,
        left,
        "Dados da organização",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=16,
        pad=24,
        align="min",
        sizing=("fill", "hug"),
    )
    s.bind(card, "cornerRadius", "raio/cartão")
    s.cmd("style.apply", {"ids": [card], "style": "Sombra/Cartão"})
    s.text(card, "Dados da organização", "Título/Bloco", "base/heading", name="Título")
    values = s.frame(
        card, "Valores", layout="horizontal", gap=24, crossGap=16, wrap=True, sizingH="fill", sizingV="hug", clip=False
    )
    for label, value, is_code in (
        ("Pacote", "Pacote completo", False),
        ("Membros", "14 ativos de 25", False),
        ("Criada em", "02/03/2026", False),
        ("Identificador", "organizacao-exemplo", True),
    ):
        if is_code:
            cell = box(s, values, label, layout="vertical", gap=4, align="min", sizing=("fixed", "hug"), width=268)
            s.text(cell, label, "Texto/Rótulo", "base/secondary", name="Rótulo")
            s.text(cell, value, "Texto/Código", "base/body", name="Valor")
        else:
            s.instance(lib["Valor"], values, width=268, props={"Rótulo": label, "Valor": value})
    s.instance(lib["Zona de perigo"], left, sizingH="fill")
    right = s.frame(cols, "Histórico", layout="vertical", gap=16, crossAlign="min", sizingH="hug", sizingV="hug")
    s.instance(lib["Linha do tempo"], right, width=480)
    comments_card = box(
        s,
        right,
        "Comentários",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        gap=12,
        pad=20,
        align="min",
        sizing=("fixed", "hug"),
        width=480,
    )
    s.bind(comments_card, "cornerRadius", "raio/cartão")
    s.cmd("style.apply", {"ids": [comments_card], "style": "Sombra/Cartão"})
    s.text(comments_card, "Comentários", "Título/Bloco", "base/heading", name="Título")
    s.instance(lib["Comentário"], comments_card, sizingH="fill")
    return screen


def _form(s, lib, icons, x, y, mode):
    screen, content = _desktop(s, "Formulário", x, y, lib, "Plataforma", mode)
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Título": "Nova organização",
            "Descrição": "Quem vai usar a instância. Você poderá mudar tudo depois, menos o identificador.",
        },
    )
    s.instance(lib["Resumo de erros"], content)
    sec1 = box(
        s,
        content,
        "Identificação",
        layout="vertical",
        gap=4,
        align="min",
        sizing=("fixed", "hug"),
        width=720,
        stroke="base/line",
        paddingBottom=24,
        strokeBottomWeight=1,
        strokeTopWeight=0,
        strokeLeftWeight=0,
        strokeRightWeight=0,
    )
    s.text(sec1, "Identificação", "Título/Seção", "base/heading", name="Título")
    s.text(sec1, "Como a organização aparece para quem entra.", "Texto/Apoio", "base/secondary", name="Descrição")
    grid1 = box(s, sec1, "Campos", gap=16, crossGap=16, wrap=True, align="min", sizing=("fill", "hug"), paddingTop=12)
    s.instance(
        lib["Campo de texto"],
        grid1,
        width=352,
        props={
            "Rótulo": "Nome",
            "Valor": "Organização Exemplo",
            "Estado": "Preenchido",
            "Mostrar ajuda": False,
        },
    )
    s.instance(
        lib["Campo de texto"],
        grid1,
        width=352,
        props={
            "Rótulo": "Identificador",
            "Valor": "Org_Exemplo!",
            "Estado": "Erro",
            "Ajuda": "Use só minúsculas, dígitos e hífen.",
            "Mostrar ajuda": True,
        },
    )
    s.instance(
        lib["Campo de texto"],
        grid1,
        width=720,
        props={
            "Rótulo": "Email de contato",
            "Valor": "contato@",
            "Estado": "Erro",
            "Ajuda": "Informe um email completo, como nome@empresa.com.br.",
            "Mostrar ajuda": True,
        },
    )
    section = s.instance(
        lib["Seção de formulário"], content, props={"Título": "Pacote", "Descrição": "O que a organização assina."}
    )
    for i, (title, desc, state) in enumerate(
        (
            ("Pacote base", "Até 15 membros e aplicativos essenciais.", "Escolhido"),
            ("Pacote completo", "Membros ilimitados, fluxos e documentos.", "Padrão"),
        )
    ):
        card = s.cmd(
            "instance.slotInsert",
            {"id": section, "slot": "Campos", "component": lib["Cartão de escolha"], "index": i, "replace": i == 0},
            keep=True,
        )
        s.cmd(
            "instance.setProperties",
            {"ids": [card], "properties": {"Estado": state, "Título": title, "Descrição": desc}},
        )
    bar = s.instance(lib["Barra de ações"], screen, props={"Mostrar destrutiva": False})
    s.set(bar, absolute=True, x=256, y=SCREEN_H - 64)
    return screen


def _confirm(s, lib, icons, x, y, mode):
    screen, content = _desktop(s, "Confirmação", x, y, lib, "Plataforma", mode)
    s.instance(lib["Trilha"], content, props={"Nível 1": "Identidade", "Nível 2": "Pessoas", "Atual": "Ana Exemplo"})
    s.instance(
        lib["Cabeçalho de página"],
        content,
        sizingH="fill",
        props={
            "Ações": "Sem ações",
            "Área": "Confirmação irreversível",
            "Título": "Eliminar identidade",
            "Descrição": "Revise o impacto permanente antes de confirmar esta operação.",
        },
    )
    s.instance(lib["Cartão de confirmação"], content)
    return screen


def _dialog(s, lib, icons, x, y, mode):
    screen = _list(s, lib, icons, x, y, mode)
    s.set(screen, name="Diálogo sobre a lista")
    veil = s.node("rectangle", screen, "Véu", width=SCREEN_W, height=SCREEN_H, fill=var("base/véu"))
    s.set(veil, absolute=True, x=0, y=0)
    dialog = s.instance(lib["Diálogo"], screen)
    s.set(dialog, absolute=True, x=(SCREEN_W - 480) // 2, y=290)
    return screen


def _mobile(s, lib, icons, x, y, mode, drawer=False):
    name = "Celular · gaveta" if drawer else "Celular · lista"
    screen = s.frame(
        None,
        name,
        x=x,
        y=y,
        width=MOBILE_W,
        height=MOBILE_H,
        layout="vertical",
        gap=0,
        crossAlign="min",
        sizingH="fixed",
        sizingV="fixed",
        fill=var("base/ground"),
        clip=True,
    )
    s.mode(screen, "Cores", mode)
    s.instance(lib["Cabeçalho do celular"], screen, sizingH="fill")
    content = s.frame(
        screen, "Conteúdo", layout="vertical", gap=16, padding=16, crossAlign="min", sizingH="fill", sizingV="fill"
    )
    s.text(content, "Organizações", "Título/Página celular", "base/heading", name="Título")
    s.instance(
        lib["Botão"],
        content,
        sizingH="fill",
        height=44,
        props={"Tipo": "Primário", "Rótulo": "Nova organização", "Mostrar ícone": True},
    )
    search = box(
        s,
        content,
        "Busca móvel",
        fill="base/card",
        stroke="base/edge",
        radius=8,
        gap=8,
        pad=[0, 12, 0, 12],
        sizing=("fill", "fixed"),
        height=44,
    )
    s.instance(icons["search", 16], search, name="Ícone", modes={"Ícone": "Secundário"})
    s.text(search, "Buscar organizações", "Texto/Corpo", "base/secondary", name="Termo")
    org_list = box(
        s,
        content,
        "Organizações",
        fill="base/card",
        stroke="base/line",
        radius=12,
        layout="vertical",
        align="min",
        clip=True,
        sizing=("fill", "hug"),
    )
    s.cmd("style.apply", {"ids": [org_list], "style": "Sombra/Cartão"})
    head = box(
        s,
        org_list,
        "Cabeçalho",
        pad=[14, 16, 14, 16],
        sizing=("fill", "hug"),
        stroke="base/line",
        strokeBottomWeight=1,
        strokeTopWeight=0,
        strokeLeftWeight=0,
        strokeRightWeight=0,
    )
    s.text(head, "Ativas (45)", "Texto/Corpo forte", "base/heading", name="Título")
    for item_title, detail in (
        ("Organização Exemplo", "organizacao-exemplo · 14 membros"),
        ("Cooperativa Norte", "cooperativa-norte · 6 membros"),
        ("Instituto Sul", "instituto-sul · 28 membros"),
    ):
        s.instance(
            lib["Item de lista"],
            org_list,
            sizingH="fill",
            props={"Tipo": "Com ícone", "Título": item_title, "Detalhe": detail},
        )
    if drawer:
        veil = s.node("rectangle", screen, "Véu", width=MOBILE_W, height=MOBILE_H, fill=var("base/véu"))
        s.set(veil, absolute=True, x=0, y=0)
        panel = s.instance(lib["Gaveta"], screen)
        s.set(panel, absolute=True, x=0, y=0)
    return screen


SCREENS = (
    ("Lista com dados", lambda s, l, i, x, y, m: _list(s, l, i, x, y, m), SCREEN_W),
    ("Lista vazia", lambda s, l, i, x, y, m: _list(s, l, i, x, y, m, empty=True), SCREEN_W),
    ("Detalhe com linha do tempo", _detail, SCREEN_W),
    ("Formulário", _form, SCREEN_W),
    ("Confirmação", _confirm, SCREEN_W),
    ("Diálogo sobre a lista", _dialog, SCREEN_W),
    ("Celular · lista", lambda s, l, i, x, y, m: _mobile(s, l, i, x, y, m), MOBILE_W),
    ("Celular · gaveta", lambda s, l, i, x, y, m: _mobile(s, l, i, x, y, m, drawer=True), MOBILE_W),
)
THEME_SCREENS = ("Lista com dados", "Detalhe com linha do tempo", "Diálogo sobre a lista", "Celular · gaveta")


def build_patterns(s: Script, lib, icons, themes: bool = False, only=None) -> list[str]:
    """Screens in light mode (one per row), or, on the theme page, light and dark side by side."""
    gap = 160
    y = 0
    built = []
    for name, build, width in SCREENS:
        if themes and name not in THEME_SCREENS:
            continue
        height = MOBILE_H if width == MOBILE_W else SCREEN_H
        if themes:
            build(s, lib, icons, 0, y, "Claro")
            dark = build(s, lib, icons, width + gap, y, "Escuro")
            s.set(dark, name=f"{name} · Escuro")
        else:
            build(s, lib, icons, 0, y, "Claro")
        built.append(name)
        y += height + gap
    return built
